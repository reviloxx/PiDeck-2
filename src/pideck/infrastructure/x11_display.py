"""X11 display discovery, guarded mode changes, and confirmed-mode persistence."""

import logging
import os
from collections.abc import Callable
from pathlib import Path
import re
import select
import subprocess
import sys
import tempfile
import threading
import time

import yaml

from pideck.application.ports.display import (
    DisplayError,
    DisplayMode,
    DisplayOutput,
)
from pideck.application.refresh_rate import highest_integer_rate


_LOGGER = logging.getLogger(__name__)
_OUTPUT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")
_MODE = re.compile(r"[0-9]{2,5}x[0-9]{2,5}[ip]?\Z")
_RATE = re.compile(r"([0-9]+(?:\.[0-9]+)?)([+*]*)\Z")
_TIMEOUT = 10.0
_DEFAULT_BRIGHTNESS = 100
_MIN_BRIGHTNESS = 10
_MAX_BRIGHTNESS = 100
_BROADCAST_RGB = "Broadcast RGB"


def _validate(output: str, mode: DisplayMode) -> None:
    rate = _RATE.fullmatch(mode.rate)
    if not _OUTPUT.fullmatch(output) or not _MODE.fullmatch(mode.resolution) or rate is None or rate.group(2):
        raise DisplayError("Invalid display output or mode")


def clamp_brightness(percent: int) -> int:
    """Clamp software brightness to the supported interactive range."""
    return max(_MIN_BRIGHTNESS, min(_MAX_BRIGHTNESS, int(percent)))


def _parse_outputs(text: str, *, require_active: bool = True) -> tuple[DisplayOutput, ...]:
    """Parse XRandR outputs while preserving supported mode/rate pairs.

    When ``require_active`` is true (default), only outputs with a current CRTC
    mode (``*``) are returned. When false, connected outputs without a CRTC are
    included using the preferred (``+``) or first listed mode so recovery can
    enable them after a late TV power-on.
    """
    outputs: list[DisplayOutput] = []
    name: str | None = None
    modes: list[DisplayMode] = []
    current: DisplayMode | None = None
    preferred: DisplayMode | None = None

    def finish() -> None:
        if name is None or not modes:
            return
        unique = tuple(dict.fromkeys(modes))
        if current is not None:
            outputs.append(DisplayOutput(name, current, unique))
        elif not require_active:
            outputs.append(DisplayOutput(name, preferred or unique[0], unique))

    for line in text.splitlines():
        if line and not line[0].isspace():
            finish()
            fields = line.split()
            name = fields[0] if len(fields) >= 2 and fields[1] == "connected" and _OUTPUT.fullmatch(fields[0]) else None
            modes = []
            current = None
            preferred = None
            continue
        if name is None:
            continue
        fields = line.split()
        if not fields or not _MODE.fullmatch(fields[0]):
            continue
        for field in fields[1:]:
            match = _RATE.fullmatch(field)
            if match is None:
                continue
            mode = DisplayMode(fields[0], match.group(1))
            modes.append(mode)
            if "+" in match.group(2):
                preferred = mode
            if "*" in match.group(2):
                current = mode
    finish()
    return tuple(outputs)


def _connected_names(text: str) -> frozenset[str]:
    """Return every XRandR output reported as connected."""
    names: set[str] = set()
    for line in text.splitlines():
        if not line or line[0].isspace():
            continue
        fields = line.split()
        if len(fields) >= 2 and fields[1] == "connected" and _OUTPUT.fullmatch(fields[0]):
            names.add(fields[0])
    return frozenset(names)


def _primary_name(text: str) -> str | None:
    """Return the XRandR output currently marked primary, if any."""
    for line in text.splitlines():
        if not line or line[0].isspace():
            continue
        fields = line.split()
        if not fields or not _OUTPUT.fullmatch(fields[0]):
            continue
        if "primary" in fields[1:]:
            return fields[0]
    return None


def _outputs_supporting_broadcast_rgb(text: str) -> frozenset[str]:
    """Return connected outputs that expose the Broadcast RGB connector property.

    vc4 (Raspberry Pi) advertises this for HDMI; many NVIDIA/Intel setups do not.
    CEA/TV modes default to limited range (16–235); Full forces PC-range 0–255.
    """
    supported: set[str] = set()
    current: str | None = None
    has_prop = False
    for line in text.splitlines():
        if line and not line[0].isspace():
            if current is not None and has_prop:
                supported.add(current)
            fields = line.split()
            current = (
                fields[0]
                if len(fields) >= 2 and fields[1] == "connected" and _OUTPUT.fullmatch(fields[0])
                else None
            )
            has_prop = False
            continue
        if current is None:
            continue
        if line.lstrip().startswith(f"{_BROADCAST_RGB}:"):
            has_prop = True
    if current is not None and has_prop:
        supported.add(current)
    return frozenset(supported)


class DisplayPreferences:
    """Persist confirmed output modes and software brightness per user."""

    def __init__(self, path: Path) -> None:
        """Create a repository for confirmed display settings."""
        self.path = path

    def _read_document(self) -> dict[str, object]:
        """Load the raw YAML document or an empty defaults-ready structure."""
        try:
            document = yaml.safe_load(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"outputs": {}}
        except (OSError, UnicodeError, yaml.YAMLError) as error:
            raise DisplayError(f"Unable to read display settings: {error}") from error
        if document is None:
            return {"outputs": {}}
        if not isinstance(document, dict):
            raise DisplayError("Invalid saved display settings")
        allowed = {"outputs", "brightness"}
        if not set(document) <= allowed or "outputs" not in document:
            raise DisplayError("Invalid saved display settings")
        if not isinstance(document["outputs"], dict):
            raise DisplayError("Invalid saved display settings")
        if "brightness" in document:
            brightness = document["brightness"]
            if not isinstance(brightness, int) or isinstance(brightness, bool):
                raise DisplayError("Invalid saved display settings")
            if not _MIN_BRIGHTNESS <= brightness <= _MAX_BRIGHTNESS:
                raise DisplayError("Invalid saved display settings")
        return document

    def _parse_outputs(self, raw_outputs: object) -> dict[str, DisplayMode]:
        """Validate the outputs mapping from a preferences document."""
        if not isinstance(raw_outputs, dict):
            raise DisplayError("Invalid saved display settings")
        result: dict[str, DisplayMode] = {}
        for output, value in raw_outputs.items():
            if not isinstance(output, str) or not isinstance(value, dict) or set(value) != {"resolution", "rate"}:
                raise DisplayError("Invalid saved display settings")
            resolution, rate = value["resolution"], value["rate"]
            if not isinstance(resolution, str) or not isinstance(rate, str):
                raise DisplayError("Invalid saved display settings")
            mode = DisplayMode(resolution, rate)
            _validate(output, mode)
            result[output] = mode
        return result

    def load(self) -> dict[str, DisplayMode]:
        """Load validated output modes; missing preferences mean no saved modes."""
        return self._parse_outputs(self._read_document()["outputs"])

    def load_brightness(self) -> int:
        """Load persisted brightness percent, defaulting to full brightness."""
        document = self._read_document()
        brightness = document.get("brightness", _DEFAULT_BRIGHTNESS)
        if not isinstance(brightness, int) or isinstance(brightness, bool):
            return _DEFAULT_BRIGHTNESS
        return clamp_brightness(brightness)

    def _write(self, outputs: dict[str, DisplayMode], brightness: int) -> None:
        """Atomically persist modes and brightness together."""
        document: dict[str, object] = {
            "outputs": {
                name: {"resolution": value.resolution, "rate": value.rate}
                for name, value in outputs.items()
            },
            "brightness": clamp_brightness(brightness),
        }
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent,
                prefix=f".{self.path.name}.", suffix=".tmp", delete=False,
            ) as file:
                temporary = Path(file.name)
                yaml.safe_dump(document, file, sort_keys=True)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except (OSError, yaml.YAMLError) as error:
            raise DisplayError(f"Unable to save display settings: {error}") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def save(self, output: str, mode: DisplayMode) -> None:
        """Atomically save a user-confirmed display mode."""
        _validate(output, mode)
        values = self.load()
        values[output] = mode
        self._write(values, self.load_brightness())

    def save_brightness(self, percent: int) -> None:
        """Atomically save software brightness without dropping saved modes."""
        self._write(self.load(), clamp_brightness(percent))


class X11DisplayGateway:
    """Apply XRandR modes using a separate watchdog for safe rollback."""

    def __init__(self, preferences: DisplayPreferences) -> None:
        """Create a display adapter with injected per-user preferences."""
        self._preferences = preferences
        self._startup_ready = threading.Event()
        self._startup_ready.set()
        self._restore_error: str | None = None
        self._change_lock = threading.Lock()
        self._starting_change = False
        self._active_change: X11DisplayChange | None = None

    def _run(self, *arguments: str) -> str:
        session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if (
            session == "wayland"
            or (session != "x11" and os.environ.get("WAYLAND_DISPLAY"))
            or not os.environ.get("DISPLAY")
        ):
            raise DisplayError("Display settings require an X11 session", code="x11_required")
        try:
            result = subprocess.run(
                ["xrandr", *arguments], stdin=subprocess.DEVNULL,
                capture_output=True, text=True, timeout=10, check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise DisplayError("XRandR is unavailable or timed out", code="xrandr_unavailable") from error
        if result.returncode:
            raise DisplayError(
                result.stderr.strip() or "XRandR rejected the request",
                code="xrandr_rejected",
            )
        return result.stdout

    def inspect(self) -> tuple[DisplayOutput, ...]:
        """List active outputs and their supported mode/rate combinations.

        A failed startup restore is cleared on first inspect. When HDMI (or
        another output) is active now, return those modes instead of surfacing
        the stale boot error. Only raise the restore failure when nothing is
        configurable yet.
        """
        if not self._startup_ready.wait(timeout=30):
            raise DisplayError(
                "Display settings are still being restored",
                code="still_restoring",
            )
        restore_error = self._restore_error
        self._restore_error = None
        try:
            return self._inspect()
        except DisplayError:
            if restore_error is not None:
                raise DisplayError(restore_error, code="restore_failed") from None
            raise

    def _inspect(self) -> tuple[DisplayOutput, ...]:
        outputs = _parse_outputs(self._run("--query"))
        if not outputs:
            raise DisplayError(
                "No configurable active X11 displays were found",
                code="no_outputs",
            )
        return outputs

    def _apply(self, output: str, mode: DisplayMode, *, primary: bool = False) -> None:
        _validate(output, mode)
        arguments = ["--output", output, "--mode", mode.resolution, "--rate", mode.rate]
        if primary:
            arguments.append("--primary")
        self._run(*arguments)

    def _change_in_progress(self) -> bool:
        """Return whether a guarded mode change owns the outputs."""
        with self._change_lock:
            active = self._active_change
            return self._starting_change or (
                active is not None and (active.resolving or active.process_running())
            )

    def connection_state(self) -> tuple[frozenset[str], frozenset[str]]:
        """Return connected output names and names that currently have a CRTC."""
        text = self._run("--query")
        connected = _connected_names(text)
        active = frozenset(output.name for output in _parse_outputs(text))
        return connected, active

    def connected_names(self) -> frozenset[str]:
        """Return connected XRandR output names (including inactive CRTCs)."""
        return self.connection_state()[0]

    def primary_name(self) -> str | None:
        """Return the current RandR primary output name, if XRandR reports one."""
        return _primary_name(self._run("--query"))

    def _apply_brightness(self, percent: int, output_names: tuple[str, ...] | None = None) -> None:
        """Apply clamped software brightness to one or every connected output."""
        value = clamp_brightness(percent) / 100.0
        names = output_names if output_names is not None else tuple(output.name for output in self._inspect())
        for name in names:
            if not _OUTPUT.fullmatch(name):
                raise DisplayError("Invalid display output or mode")
            self._run("--output", name, "--brightness", f"{value:.2f}")

    def _apply_full_range_rgb(self, output_names: tuple[str, ...] | None = None) -> None:
        """Force full-range RGB on connectors that expose Broadcast RGB (Pi vc4 HDMI).

        No-op when the property is absent so NVIDIA/x86 and other drivers are unchanged.
        Failures are logged and ignored so a stubborn panel cannot block restore.
        """
        try:
            supported = _outputs_supporting_broadcast_rgb(self._run("--prop"))
        except DisplayError:
            _LOGGER.debug("Unable to query XRandR properties for Broadcast RGB", exc_info=True)
            return
        names = output_names if output_names is not None else tuple(sorted(supported))
        for name in names:
            if name not in supported or not _OUTPUT.fullmatch(name):
                continue
            try:
                self._run("--output", name, "--set", _BROADCAST_RGB, "Full")
            except DisplayError:
                _LOGGER.debug("Unable to set Broadcast RGB Full on %s", name, exc_info=True)

    def get_brightness(self) -> int:
        """Return the persisted software brightness percent."""
        return self._preferences.load_brightness()

    def set_brightness(self, percent: int) -> None:
        """Apply software brightness to connected outputs and persist it."""
        if not self._startup_ready.wait(timeout=30):
            raise DisplayError("Display settings are still being restored")
        clamped = clamp_brightness(percent)
        self._apply_brightness(clamped)
        self._preferences.save_brightness(clamped)

    def set_refresh_rate(self, rate: str) -> DisplayMode:
        """Apply *rate* at the current resolution, persist it, and return the mode.

        No-ops (returning the current mode) when a Settings change is active, the
        rate is missing/unsupported, or the mode is already active.
        """
        target_rate = rate.strip()
        if self._change_in_progress():
            _LOGGER.info("Skipping refresh-rate change; a Settings display change is active")
            outputs = self._inspect_best_effort()
            output = self._session_target(outputs) if outputs else None
            if output is None:
                raise DisplayError("No configurable active X11 displays were found", code="no_outputs")
            return output.current
        try:
            outputs = self._inspect()
        except DisplayError:
            _LOGGER.warning("Unable to inspect outputs for refresh-rate change", exc_info=True)
            raise
        output = self._session_target(outputs)
        if output is None:
            raise DisplayError("No configurable active X11 displays were found", code="no_outputs")
        if not target_rate:
            return output.current
        target = next(
            (
                mode
                for mode in output.modes
                if mode.resolution == output.current.resolution and mode.rate == target_rate
            ),
            None,
        )
        if target is None:
            _LOGGER.info(
                "Refresh rate %s Hz unavailable at %s on %s",
                target_rate,
                output.current.resolution,
                output.name,
            )
            return output.current
        if target == output.current:
            return output.current
        try:
            self._apply(output.name, target, primary=True)
        except DisplayError:
            _LOGGER.warning(
                "Unable to apply refresh rate %s Hz on %s",
                target.rate,
                output.name,
                exc_info=True,
            )
            raise
        try:
            self._preferences.save(output.name, target)
        except DisplayError:
            _LOGGER.warning("Unable to persist refresh rate for %s", output.name, exc_info=True)
            raise
        return target

    def _inspect_best_effort(self) -> tuple[DisplayOutput, ...]:
        """Return inspected outputs or an empty tuple when the backend fails."""
        try:
            return self._inspect()
        except DisplayError:
            return ()

    def _session_target(self, outputs: tuple[DisplayOutput, ...]) -> DisplayOutput | None:
        """Prefer the RandR primary output, else the first active output."""
        if not outputs:
            return None
        try:
            primary = self.primary_name()
        except DisplayError:
            primary = None
        if primary is not None:
            for output in outputs:
                if output.name == primary:
                    return output
        return outputs[0]

    def begin(self, output: str, mode: DisplayMode) -> "X11DisplayChange":
        """Apply an offered mode with an independent ten-second rollback."""
        _validate(output, mode)
        with self._change_lock:
            active = self._active_change
            if self._starting_change or (
                active is not None and (active.resolving or active.process_running())
            ):
                raise DisplayError("Another display change is still in progress")
            self._active_change = None
            self._starting_change = True
        try:
            matches = [item for item in self.inspect() if item.name == output]
            if not matches or mode not in matches[0].modes:
                raise DisplayError("The selected display mode is no longer available")
            previous = matches[0].current
            if mode == previous:
                raise DisplayError("The selected display mode is already active")
            try:
                process = subprocess.Popen(
                    [sys.executable, "-m", "pideck.infrastructure.display_watchdog",
                     "--output", output, "--mode", previous.resolution, "--rate", previous.rate,
                     "--new-mode", mode.resolution, "--new-rate", mode.rate,
                     "--timeout", str(_TIMEOUT)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    text=True, bufsize=1, start_new_session=True,
                )
            except OSError as error:
                raise DisplayError("Unable to start the display rollback watchdog") from error
            change = X11DisplayChange(self, self._preferences, process, output, previous, mode)
            with self._change_lock:
                self._active_change = change
            try:
                response = change.read_result(25)
                if not response.startswith("READY "):
                    raise DisplayError(response or "The display rollback watchdog did not start")
                try:
                    change.deadline = float(response.removeprefix("READY "))
                except ValueError as error:
                    raise DisplayError("The display rollback watchdog returned an invalid deadline") from error
                if not time.monotonic() < change.deadline <= time.monotonic() + _TIMEOUT:
                    raise DisplayError("The display confirmation period expired")
            except DisplayError:
                if process.stdin is not None:
                    process.stdin.close()
                if process.stdout is not None:
                    process.stdout.close()
                raise
            return change
        finally:
            with self._change_lock:
                self._starting_change = False

    def _release_change(self, change: "X11DisplayChange") -> None:
        with self._change_lock:
            if self._active_change is change and not change.process_running():
                self._active_change = None

    def restore_saved(self) -> None:
        """Restore saved resolutions at the highest integer rate, brightness, and full-range RGB."""
        preferences = self._preferences.load()
        brightness = self._preferences.load_brightness()
        outputs = {output.name: output for output in self._inspect()}
        unavailable: list[str] = []
        for name, mode in preferences.items():
            output = outputs.get(name)
            if output is None:
                _LOGGER.warning("Saved display mode is unavailable for output %s", name)
                unavailable.append(name)
                continue
            target = self._boot_mode(output, mode)
            if target is None:
                _LOGGER.warning("Saved display mode is unavailable for output %s", name)
                unavailable.append(name)
                continue
            if output.current != target:
                self._apply(name, target)
            # Persist the boot rate so later reassert_active cannot reinstate a
            # lower mid-session choice (e.g. 50 Hz) from display.yaml.
            if target != mode:
                self._preferences.save(name, target)
        names = tuple(outputs)
        self._apply_brightness(brightness, names)
        self._apply_full_range_rgb(names)
        if unavailable:
            raise DisplayError(f"Saved display modes are unavailable for: {', '.join(unavailable)}")

    def _boot_mode(self, output: DisplayOutput, saved: DisplayMode) -> DisplayMode | None:
        """Prefer the highest integer rate at the saved resolution for cold boot."""
        rate = highest_integer_rate(output.modes, saved.resolution)
        if rate is not None:
            candidate = DisplayMode(saved.resolution, rate)
            if candidate in output.modes:
                return candidate
        if saved in output.modes:
            return saved
        return None

    def _apply_highest_integer_rates(self) -> None:
        """Bump each active output to the highest integer rate at its current resolution."""
        for output in self._inspect():
            rate = highest_integer_rate(output.modes, output.current.resolution)
            if rate is None:
                continue
            target = DisplayMode(output.current.resolution, rate)
            if target not in output.modes or target == output.current:
                continue
            self._apply(output.name, target)
            self._preferences.save(output.name, target)

    def reassert_active(self, *, force: bool = True) -> None:
        """Re-apply modes on connected outputs and move RandR primary onto one of them.

        Forced reassert re-runs xrandr even when the mode already matches so NVIDIA
        can retrain HDMI after a late TV power-on behind an always-on AVR. Connected
        outputs without a CRTC are included so recovery can enable them. Full-range
        RGB is re-applied when Broadcast RGB is available (Pi CEA modes).
        """
        if self._change_in_progress():
            _LOGGER.info("Skipping display reassert while a mode change is in progress")
            return
        if not self._startup_ready.wait(timeout=30):
            raise DisplayError(
                "Display settings are still being restored",
                code="still_restoring",
            )
        preferences = self._preferences.load()
        brightness = self._preferences.load_brightness()
        text = self._run("--query")
        active_names = {output.name for output in _parse_outputs(text)}
        outputs = _parse_outputs(text, require_active=False)
        if not outputs:
            raise DisplayError(
                "No configurable active X11 displays were found",
                code="no_outputs",
            )
        primary_name: str | None = None
        for name in preferences:
            if any(output.name == name for output in outputs):
                primary_name = name
                break
        if primary_name is None:
            primary_name = outputs[0].name
        for output in outputs:
            saved = preferences.get(output.name)
            mode = saved if saved is not None and saved in output.modes else output.current
            is_primary = output.name == primary_name
            inactive = output.name not in active_names
            if force or inactive or output.current != mode:
                self._apply(output.name, mode, primary=is_primary)
            elif is_primary:
                self._run("--output", output.name, "--primary")
        names = tuple(output.name for output in outputs)
        self._apply_brightness(brightness, names)
        self._apply_full_range_rgb(names)
        self._restore_error = None

    def restore_saved_async(self) -> None:
        """Restore saved modes off the UI thread before allowing new changes.

        Always runs so first boot (no display.yaml) still forces full-range RGB
        on connectors that expose Broadcast RGB.
        """
        self._startup_ready.clear()

        def restore() -> None:
            try:
                if self._preferences.path.exists():
                    self.restore_saved()
                else:
                    self._apply_full_range_rgb()
                    self._apply_highest_integer_rates()
                self._restore_error = None
            except DisplayError as error:
                _LOGGER.warning("Unable to restore display settings: %s", error)
                self._restore_error = str(error)
            finally:
                self._startup_ready.set()

        threading.Thread(target=restore, name="pideck-display-restore", daemon=True).start()


class DisplayHotplugMonitor:
    """Debounced recovery when outputs appear or the TV powers on over CEC."""

    def __init__(
        self,
        gateway: X11DisplayGateway,
        *,
        after: Callable[[], None] | None = None,
        on_link_changed: Callable[[bool], None] | None = None,
        interval: float = 2.5,
        debounce: float = 1.5,
    ) -> None:
        """Watch connected outputs and invoke forced reassert after quiet periods."""
        self._gateway = gateway
        self._after = after
        self._on_link_changed = on_link_changed
        self._interval = interval
        self._debounce = debounce
        self._condition = threading.Condition()
        self._closed = False
        self._pending = False
        self._deadline = 0.0
        self._known: frozenset[str] | None = None
        self._active: frozenset[str] | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        """Begin polling connected outputs in a background thread."""
        with self._condition:
            if self._thread is not None or self._closed:
                return
            self._thread = threading.Thread(
                target=self._run, name="pideck-display-hotplug", daemon=True,
            )
            self._thread.start()

    def request(self) -> None:
        """Schedule a debounced forced reassert (CEC TV power-on or external trigger)."""
        with self._condition:
            if self._closed:
                return
            self._pending = True
            self._deadline = time.monotonic() + self._debounce
            self._condition.notify_all()

    def close(self) -> None:
        """Stop the watcher thread."""
        with self._condition:
            self._closed = True
            self._condition.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def _run(self) -> None:
        while True:
            with self._condition:
                if self._closed:
                    return
                if self._pending:
                    timeout = max(0.0, min(self._interval, self._deadline - time.monotonic()))
                else:
                    timeout = self._interval
                self._condition.wait(timeout=timeout)
                if self._closed:
                    return
                due = self._pending and time.monotonic() >= self._deadline
                if due:
                    self._pending = False
            if due:
                self._recover()
            try:
                connected, active = self._gateway.connection_state()
            except DisplayError:
                _LOGGER.debug("Display hotplug poll failed", exc_info=True)
                continue
            inactive = connected - active
            primary_misplaced = self._primary_needs_reassert(active)
            with self._condition:
                previous_connected = self._known
                self._known = connected
                self._active = active
            if previous_connected is None:
                if inactive:
                    _LOGGER.info(
                        "Connected outputs without a mode at startup %s; scheduling reassert",
                        sorted(inactive),
                    )
                    self.request()
                elif primary_misplaced:
                    _LOGGER.info(
                        "RandR primary is not on an active output at startup; scheduling reassert",
                    )
                    self.request()
                continue
            if bool(connected) != bool(previous_connected):
                self._emit_link_changed(bool(connected))
            if connected != previous_connected:
                _LOGGER.info(
                    "Display outputs changed from %s to %s; scheduling reassert",
                    sorted(previous_connected), sorted(connected),
                )
                self.request()
            elif inactive:
                _LOGGER.info(
                    "Connected outputs without a mode %s; scheduling reassert",
                    sorted(inactive),
                )
                self.request()
            elif primary_misplaced:
                _LOGGER.info(
                    "RandR primary is not on an active output; scheduling reassert",
                )
                self.request()

    def _primary_needs_reassert(self, active: frozenset[str]) -> bool:
        """True when a live CRTC exists but RandR primary is missing or disconnected."""
        if not active:
            return False
        try:
            primary = self._gateway.primary_name()
        except DisplayError:
            _LOGGER.debug("Unable to read RandR primary", exc_info=True)
            return False
        return primary is None or primary not in active

    def _emit_link_changed(self, connected: bool) -> None:
        """Notify listeners when any HDMI/output link appears or disappears."""
        if self._on_link_changed is None:
            return
        try:
            self._on_link_changed(connected)
        except Exception:
            _LOGGER.warning("Display link-changed hook failed", exc_info=True)

    def _recover(self) -> None:
        try:
            self._gateway.reassert_active(force=True)
        except DisplayError as error:
            _LOGGER.warning("Unable to reassert display after hotplug: %s", error)
            return
        if self._after is not None:
            try:
                self._after()
            except Exception:
                _LOGGER.warning("Display reassert after-hook failed", exc_info=True)


class X11DisplayChange:
    """Own a single watchdog-protected display transaction."""

    def __init__(
        self, gateway: X11DisplayGateway, preferences: DisplayPreferences,
        process: subprocess.Popen[str], output: str, previous: DisplayMode,
        selected: DisplayMode,
    ) -> None:
        """Capture the original mode and running rollback process."""
        self._gateway = gateway
        self._preferences = preferences
        self._process = process
        self._output = output
        self._previous = previous
        self._selected = selected
        self.deadline = 0.0
        self._finished = False
        self.resolving = False

    def process_running(self) -> bool:
        """Return whether the rollback watchdog is still running."""
        return self._process.poll() is None

    def read_result(self, timeout: float) -> str:
        """Read a bounded response from the watchdog."""
        stream = self._process.stdout
        if stream is None or not select.select([stream], [], [], timeout)[0]:
            raise DisplayError("Display rollback watchdog did not respond")
        return stream.readline().strip()

    def _finish(self, command: str) -> str:
        if self._finished:
            raise DisplayError("Display change is already finished")
        self._finished = True
        stream = self._process.stdin
        if stream is not None:
            try:
                stream.write(command + "\n")
                stream.flush()
            except BrokenPipeError:
                pass
            finally:
                try:
                    stream.close()
                except BrokenPipeError:
                    pass
        try:
            result = self.read_result(12)
            self._process.wait(timeout=2)
        except subprocess.TimeoutExpired as error:
            raise DisplayError("Display rollback watchdog did not exit") from error
        finally:
            if self._process.stdout is not None:
                self._process.stdout.close()
        return result

    def confirm(self) -> None:
        """Confirm a timely change and persist it, restoring on save failure."""
        self.resolving = True
        try:
            result = self._finish("confirm")
            if result != "CONFIRMED":
                raise DisplayError(result or "Display confirmation expired")
            try:
                self._preferences.save(self._output, self._selected)
            except DisplayError as error:
                try:
                    self._gateway._apply(self._output, self._previous)
                except DisplayError as rollback_error:
                    raise DisplayError(f"{error}; rollback failed: {rollback_error}") from error
                raise
            try:
                self._gateway._apply_brightness(self._preferences.load_brightness(), (self._output,))
            except DisplayError:
                _LOGGER.warning("Unable to re-apply display brightness after mode confirm", exc_info=True)
        finally:
            self.resolving = False
            self._gateway._release_change(self)

    def cancel(self) -> None:
        """Ask the watchdog to revert and report any failure."""
        self.resolving = True
        try:
            result = self._finish("rollback")
            if result != "REVERTED":
                raise DisplayError(result or "Unable to restore the previous display mode")
            try:
                self._gateway._apply_brightness(self._preferences.load_brightness(), (self._output,))
            except DisplayError:
                _LOGGER.warning("Unable to re-apply display brightness after mode revert", exc_info=True)
        finally:
            self.resolving = False
            self._gateway._release_change(self)
