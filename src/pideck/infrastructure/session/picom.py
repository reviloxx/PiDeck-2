"""Apply the release picom configuration so composited video stays tear-free."""

from __future__ import annotations

import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)
_SESSION_DIR = Path(__file__).resolve().parent
_NVIDIA_VERSION = Path("/proc/driver/nvidia/version")

# Absolute delays from launcher map for forced post-boot picom recovery.
POST_MAP_REFRESH_DELAYS_MS = (500, 2000, 5000, 15000)


def post_map_refresh_followup_delay_ms(attempt: int) -> int | None:
    """Return ms until the next post-map refresh after *attempt*, if any remain."""
    if attempt < 0 or attempt + 1 >= len(POST_MAP_REFRESH_DELAYS_MS):
        return None
    return POST_MAP_REFRESH_DELAYS_MS[attempt + 1] - POST_MAP_REFRESH_DELAYS_MS[attempt]


def select_picom_config(
    *,
    directory: Path | None = None,
    nvidia_present: Callable[[], bool] | None = None,
    virtual_machine: Callable[[], bool] | None = None,
    raspberry_pi: Callable[[], bool] | None = None,
) -> Path:
    """Return the release picom config for this GPU / virtualization environment."""
    base = directory or _SESSION_DIR
    if (nvidia_present or _nvidia_driver_loaded)():
        return base / "picom-nvidia.conf"
    if (virtual_machine or _running_in_vm)():
        return base / "picom-vm.conf"
    if (raspberry_pi or _running_on_raspberry_pi)():
        return base / "picom-pi.conf"
    return base / "picom.conf"


def picom_launch_environment(config: Path) -> dict[str, str]:
    """Return env vars required to start picom with *config*."""
    env = os.environ.copy()
    if config.name == "picom-pi.conf":
        # V3D exposes GLES only; picom's EGL shaders request desktop GLSL 330.
        env["MESA_GL_VERSION_OVERRIDE"] = "3.1"
        env["MESA_GLSL_VERSION_OVERRIDE"] = "330"
    return env


def apply_release_picom(
    *,
    config: Path | None = None,
    nvidia_present: Callable[[], bool] | None = None,
    virtual_machine: Callable[[], bool] | None = None,
    force: bool = False,
) -> None:
    """Restart picom with the selected release config when a display is available.

    Failures are logged and never raised so an old image or missing compositor
    cannot block the launcher. No-op when picom is absent, DISPLAY is unset, or
    (unless *force*) picom is already running with the chosen config. Use
    ``force=True`` after the launcher has mapped: xsession may start picom
    before NVIDIA GLX is ready, leaving a black redirected pixmap for the
    whole session even though the config path already matches. Never SIGKILL
    picom: killing a stuck GLX client can wedge the X server.
    """
    conf = config or select_picom_config(
        nvidia_present=nvidia_present,
        virtual_machine=virtual_machine,
    )
    if not conf.is_file():
        _LOGGER.warning("PiDeck picom config missing at %s", conf)
        return
    if not os.environ.get("DISPLAY"):
        return
    binary = shutil.which("picom")
    if binary is None:
        return
    _reap_child_zombies()
    if not force and _picom_already_uses(conf):
        _LOGGER.info("picom already using %s", conf)
        return
    if not _start_picom(binary, conf, restarted=force):
        _LOGGER.warning("Retrying picom start after reap")
        _reap_child_zombies()
        time.sleep(0.1)
        if _start_picom(binary, conf, restarted=True):
            return
        # After a DRM/GBM VT session, Pi EGL often cannot rebind DRI3 until X
        # restarts. Fall back to xrender so the home screen is composited again.
        if conf.name == "picom-pi.conf":
            fallback = conf.with_name("picom-vm.conf")
            if fallback.is_file() and _start_picom(binary, fallback, restarted=True):
                _LOGGER.warning("Started picom with xrender fallback at %s", fallback)


def live_picom_running() -> bool:
    """Return whether a non-zombie picom process exists for this user."""
    return bool(_live_picom_pids())


def pauses_picom(
    application_id: str,
    *,
    raspberry_pi: Callable[[], bool] | None = None,
) -> bool:
    """Return whether picom must be stopped while the application runs.

    Steam Link drops frames under a redirected compositor. Kodi on x86
    NVIDIA (VDPAU under X11) and on Pi (DRM/GBM VT or X11 fallback) has the
    same problem while picom keeps the window redirected. YouTube shows frames
    late on the Pi because compositing takes most of the V3D GPU time; other
    hardware keeps picom there for tear-free video.
    """
    if application_id == "youtube":
        return (raspberry_pi or _running_on_raspberry_pi)()
    return application_id in {"steam-link", "kodi"}


def pause_picom_for_client() -> None:
    """Stop picom so fullscreen video clients are not GLX/EGL-composited.

    Those clients drop frames or tear when picom keeps the window redirected
    with ``unredir-if-possible = false``. Failures are logged and never raised.
    """
    if not live_picom_running():
        return
    if _stop_picom():
        _LOGGER.info("Paused picom for fullscreen video client")
    else:
        _LOGGER.warning("Unable to pause picom for fullscreen video client")


def resume_picom_after_client() -> None:
    """Restart release picom after Steam Link / Kodi exits."""
    apply_release_picom(force=True)


def _start_picom(binary: str, conf: Path, *, restarted: bool) -> bool:
    """Stop any live picom, start a new one, and confirm it stayed alive briefly."""
    try:
        if not _stop_picom():
            _LOGGER.warning("Leaving existing picom running; new config not applied")
            return live_picom_running()
        subprocess.Popen(  # noqa: S603 — fixed binary from PATH, fixed config path
            [binary, "--config", str(conf)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=picom_launch_environment(conf),
        )
    except OSError as error:
        _LOGGER.warning("Unable to start picom with %s: %s", conf, error)
        return False
    deadline = time.monotonic() + 0.4
    while time.monotonic() < deadline:
        _reap_child_zombies()
        if live_picom_running():
            _LOGGER.info("%s picom with %s", "Restarted" if restarted else "Started", conf)
            return True
        time.sleep(0.05)
    _LOGGER.warning("picom exited immediately after start with %s", conf)
    return False


def _live_picom_pids() -> list[int]:
    """Return live (non-zombie) picom PIDs for this user."""
    try:
        result = subprocess.run(  # noqa: S603
            ["pgrep", "-u", str(os.getuid()), "-x", "picom"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0:
        return []
    return [
        int(line)
        for line in result.stdout.splitlines()
        if line.strip().isdigit() and _pid_is_alive(int(line))
    ]


def _reap_child_zombies() -> None:
    """Collect exited child processes so SIGTERM'd session helpers are not zombies."""
    while True:
        try:
            pid, _status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid == 0:
            return


def _pid_is_alive(pid: int) -> bool:
    """Return whether *pid* is a live (non-zombie) process.

    See ``openbox._pid_is_alive``: xsession helpers become zombies under bootstrap
    after SIGTERM, and ``kill(pid, 0)`` still succeeds for them.
    """
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except OSError:
        return False
    rparen = raw.rfind(")")
    if rparen < 0:
        return False
    parts = raw[rparen + 2 :].split()
    if not parts:
        return False
    if parts[0] == "Z":
        try:
            os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            pass
        except OSError:
            pass
        return False
    return True


def _nvidia_driver_loaded() -> bool:
    """Return whether the proprietary NVIDIA kernel driver is present."""
    return _NVIDIA_VERSION.is_file()


def _running_in_vm() -> bool:
    """Return whether this host reports a virtual machine to systemd."""
    binary = shutil.which("systemd-detect-virt")
    if binary is None:
        return False
    try:
        result = subprocess.run(  # noqa: S603
            [binary],
            capture_output=True,
            text=True,
            check=False,
            timeout=2,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    virt = (result.stdout or "").strip()
    return result.returncode == 0 and virt not in ("", "none")


def _running_on_raspberry_pi() -> bool:
    """Return whether the firmware device-tree model names a Raspberry Pi."""
    for path in (
        Path("/proc/device-tree/model"),
        Path("/sys/firmware/devicetree/base/model"),
    ):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        text = raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
        if "Raspberry Pi" in text:
            return True
    return False


def _picom_already_uses(config: Path) -> bool:
    """Return whether a user picom process was started with ``config``."""
    try:
        result = subprocess.run(  # noqa: S603
            ["pgrep", "-u", str(os.getuid()), "-ax", "picom"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    needle = str(config)
    for line in result.stdout.splitlines():
        if "<defunct>" in line or needle not in line:
            continue
        tokens = line.split()
        if tokens and tokens[0].isdigit() and _pid_is_alive(int(tokens[0])):
            return True
    return False


def _stop_picom() -> bool:
    """Terminate existing picom processes with SIGTERM only.

    Returns True when no live picom remains (or none was running), False when a
    process is still alive after the wait so a second compositor is not started.
    Zombie leftovers from the xsession ``exec`` hand-off count as stopped.
    """
    pids = _live_picom_pids()
    if not pids:
        _reap_child_zombies()
        return True
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        except PermissionError as error:
            _LOGGER.warning("Unable to stop picom pid %s: %s", pid, error)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and pids:
        _reap_child_zombies()
        surviving = [pid for pid in pids if _pid_is_alive(pid)]
        if not surviving:
            return True
        pids = surviving
        time.sleep(0.05)
    _reap_child_zombies()
    surviving = [pid for pid in pids if _pid_is_alive(pid)]
    if surviving:
        _LOGGER.warning("picom still running after SIGTERM: %s", surviving)
        return False
    return True
