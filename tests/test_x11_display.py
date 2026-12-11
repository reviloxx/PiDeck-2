"""Tests for X11 mode selection, persistent settings, and rollback watchdog."""

import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from pideck.application.ports.display import DisplayError, DisplayMode
from pideck.infrastructure import x11_display
from pideck.infrastructure.x11_display import DisplayPreferences, X11DisplayGateway


QUERY = """\
Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192
HDMI-1 connected primary 1920x1080+0+0
   1920x1080     60.00*+  59.94
   1280x720      60.00
DP-1 disconnected
"""

PROP_WITH_BROADCAST_RGB = """\
Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192
HDMI-1 connected primary 1920x1080+0+0
	Broadcast RGB: Automatic
		supported: Automatic, Full, Limited 16:235
   1920x1080     60.00*+  59.94
   1280x720      60.00
DP-1 disconnected
"""


def test_display_confirmation_timeout_is_ten_seconds() -> None:
    """Keep the watchdog confirmation interval at the requested threshold."""
    assert x11_display._TIMEOUT == 10.0


@pytest.fixture
def display(tmp_path: Path, monkeypatch):
    """Provide an isolated fake XRandR command and settings repository."""
    executable = tmp_path / "xrandr"
    executable.write_text(
        '#!/bin/sh\n'
        'echo "$*" >> "$XRANDR_LOG"\n'
        'if [ "$1" = "--query" ]; then printf "%s" "$XRANDR_QUERY"; exit 0; fi\n'
        'if [ "$1" = "--prop" ] || [ "$1" = "--properties" ]; then\n'
        '  printf "%s" "${XRANDR_PROP:-}"; exit 0\n'
        'fi\n'
        'if [ "$XRANDR_DELAY" = "1" ] && [ "$4" = "1280x720" ]; then sleep 0.3; fi\n'
        'if [ "$XRANDR_FAIL" = "1" ] && [ "$4" = "1280x720" ]; then exit 1; fi\n'
        'exit 0\n'
    )
    executable.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("DISPLAY", ":test")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.setenv("XRANDR_LOG", str(tmp_path / "commands"))
    monkeypatch.setenv("XRANDR_QUERY", QUERY)
    monkeypatch.setenv("XRANDR_PROP", "")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).resolve().parents[1] / "src"))
    monkeypatch.setattr(x11_display, "_TIMEOUT", 1.0)
    preferences = DisplayPreferences(tmp_path / "display.yaml")
    return X11DisplayGateway(preferences), preferences, tmp_path / "commands"


def test_list_modes_and_confirmed_persistence(display) -> None:
    """Only offered modes can be confirmed and later restored."""
    gateway, preferences, log = display
    output = gateway.inspect()[0]
    assert output.name == "HDMI-1"
    assert output.current == DisplayMode("1920x1080", "60.00")
    mode = DisplayMode("1280x720", "60.00")
    assert mode in output.modes
    change = gateway.begin(output.name, mode)
    change.confirm()
    assert preferences.load() == {"HDMI-1": mode}
    assert "--output HDMI-1 --mode 1280x720 --rate 60.00" in log.read_text()
    gateway.restore_saved()
    assert log.read_text().count("--output HDMI-1 --mode 1280x720 --rate 60.00") == 2


def test_restore_saved_prefers_highest_integer_rate(display, monkeypatch) -> None:
    """Cold boot keeps the saved resolution but upgrades to the highest integer rate."""
    gateway, preferences, log = display
    monkeypatch.setenv(
        "XRANDR_QUERY",
        "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192\n"
        "HDMI-1 connected primary 1920x1080+0+0\n"
        "   1920x1080     50.00*  60.00  59.94\n"
        "DP-1 disconnected\n",
    )
    preferences.save("HDMI-1", DisplayMode("1920x1080", "50.00"))
    log.write_text("")
    gateway.restore_saved()
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text()
    assert preferences.load() == {"HDMI-1": DisplayMode("1920x1080", "60.00")}


def test_reassert_after_boot_restore_keeps_highest_rate(display, monkeypatch) -> None:
    """Persisted boot upgrade must survive a later forced reassert."""
    gateway, preferences, log = display
    monkeypatch.setenv(
        "XRANDR_QUERY",
        "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192\n"
        "HDMI-1 connected primary 1920x1080+0+0\n"
        "   1920x1080     50.00*  60.00  59.94\n"
        "DP-1 disconnected\n",
    )
    preferences.save("HDMI-1", DisplayMode("1920x1080", "50.00"))
    gateway.restore_saved()
    log.write_text("")
    gateway.reassert_active(force=True)
    text = log.read_text()
    assert "--mode 1920x1080 --rate 60.00" in text
    assert "--rate 50.00" not in text


def test_restore_saved_async_bumps_fractional_rate_without_preferences(
    display, monkeypatch,
) -> None:
    """First boot without display.yaml still leaves fractional preferred rates for 60 Hz."""
    gateway, preferences, log = display
    assert not preferences.path.exists()
    monkeypatch.setenv(
        "XRANDR_QUERY",
        "Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192\n"
        "HDMI-1 connected primary 1920x1080+0+0\n"
        "   1920x1080     59.94*+  60.00\n"
        "DP-1 disconnected\n",
    )
    log.write_text("")
    gateway.restore_saved_async()
    assert gateway._startup_ready.wait(3)
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text()


def test_cancel_and_timeout_restore_the_previous_mode(display) -> None:
    """Cancellation and expiration both roll back without persisting."""
    gateway, preferences, log = display
    mode = DisplayMode("1280x720", "60.00")
    gateway.begin("HDMI-1", mode).cancel()
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text()
    change = gateway.begin("HDMI-1", mode)
    time.sleep(1.2)
    with pytest.raises(DisplayError):
        change.confirm()
    assert log.read_text().count("--output HDMI-1 --mode 1920x1080 --rate 60.00") == 2
    assert preferences.load() == {}


def test_overlapping_display_changes_are_rejected(display) -> None:
    """A second transaction cannot race the first watchdog's rollback."""
    gateway, _, _ = display
    mode = DisplayMode("1280x720", "60.00")
    first = gateway.begin("HDMI-1", mode)
    with pytest.raises(DisplayError, match="still in progress"):
        gateway.begin("HDMI-1", mode)
    first.cancel()
    gateway.begin("HDMI-1", mode).cancel()


def test_save_failure_restores_previous_display(display, monkeypatch) -> None:
    """A confirmed mode is reverted if persisting it fails."""
    gateway, preferences, log = display
    change = gateway.begin("HDMI-1", DisplayMode("1280x720", "60.00"))

    def fail(*args):
        raise DisplayError("Cannot save")

    monkeypatch.setattr(preferences, "save", fail)
    with pytest.raises(DisplayError, match="Cannot save"):
        change.confirm()
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text()


def test_watchdog_reverts_after_parent_exits(display) -> None:
    """The independent watchdog restores the mode if the launcher dies."""
    _, preferences, log = display
    script = (
        "import os; from pathlib import Path; "
        "from pideck.application.ports.display import DisplayMode; "
        "from pideck.infrastructure.x11_display import X11DisplayGateway, DisplayPreferences; "
        f"g = X11DisplayGateway(DisplayPreferences(Path({str(preferences.path)!r}))); "
        "g.begin('HDMI-1', DisplayMode('1280x720', '60.00')); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", script], check=True, timeout=5)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text():
            break
        time.sleep(0.01)
    else:
        pytest.fail("The watchdog did not restore the display after its parent exited")
    assert preferences.load() == {}


def test_watchdog_reverts_when_parent_dies_during_mode_change(display, monkeypatch) -> None:
    """A parent crash before the watchdog's ready response still reverts."""
    _, preferences, log = display
    monkeypatch.setenv("XRANDR_DELAY", "1")
    script = (
        "from pathlib import Path; "
        "from pideck.application.ports.display import DisplayMode; "
        "from pideck.infrastructure.x11_display import X11DisplayGateway, DisplayPreferences; "
        f"g = X11DisplayGateway(DisplayPreferences(Path({str(preferences.path)!r}))); "
        "g.begin('HDMI-1', DisplayMode('1280x720', '60.00'))"
    )
    process = subprocess.Popen([sys.executable, "-c", script])
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if log.exists() and "--output HDMI-1 --mode 1280x720 --rate 60.00" in log.read_text():
            break
        time.sleep(0.01)
    else:
        process.kill()
        process.wait(timeout=2)
        pytest.fail("The temporary mode change did not start")
    process.kill()
    process.wait(timeout=2)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        if "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text():
            break
        time.sleep(0.01)
    else:
        pytest.fail("The watchdog did not restore the display after a crash")


def test_invalid_mode_and_wayland_do_not_apply_changes(display, monkeypatch) -> None:
    """Unsupported modes and Wayland never invoke a mode change."""
    gateway, preferences, log = display
    with pytest.raises(DisplayError, match="no longer available"):
        gateway.begin("HDMI-1", DisplayMode("1024x768", "60.00"))
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    with pytest.raises(DisplayError, match="X11"):
        gateway.inspect()
    monkeypatch.delenv("XDG_SESSION_TYPE")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    with pytest.raises(DisplayError, match="X11"):
        gateway.inspect()
    assert "--output" not in log.read_text()
    assert preferences.load() == {}


def test_unavailable_saved_mode_is_reported_without_applying(display) -> None:
    """A disconnected saved output is skipped and reported explicitly."""
    gateway, preferences, log = display
    preferences.save("DP-1", DisplayMode("1920x1080", "60.00"))
    with pytest.raises(DisplayError, match="DP-1"):
        gateway.restore_saved()
    text = log.read_text()
    assert "--mode" not in text
    assert "--output HDMI-1 --brightness 1.00" in text


def test_brightness_is_clamped_persisted_and_restored(display) -> None:
    """Software brightness is clamped, saved, applied to outputs, and restored."""
    gateway, preferences, log = display
    assert gateway.get_brightness() == 100
    gateway.set_brightness(5)
    assert gateway.get_brightness() == 10
    assert preferences.load_brightness() == 10
    assert "--output HDMI-1 --brightness 0.10" in log.read_text()
    gateway.set_brightness(70)
    assert gateway.get_brightness() == 70
    log.write_text("")
    gateway.restore_saved()
    assert "--output HDMI-1 --brightness 0.70" in log.read_text()


def test_legacy_display_preferences_without_brightness_default_to_full(tmp_path: Path) -> None:
    """Older display.yaml files that only store outputs remain valid."""
    path = tmp_path / "display.yaml"
    path.write_text(
        "outputs:\n  HDMI-1:\n    resolution: '1920x1080'\n    rate: '60.00'\n",
        encoding="utf-8",
    )
    preferences = DisplayPreferences(path)
    assert preferences.load() == {"HDMI-1": DisplayMode("1920x1080", "60.00")}
    assert preferences.load_brightness() == 100


def test_restore_failure_clears_when_outputs_are_active(display) -> None:
    """After a failed boot restore, inspect returns live outputs instead of the sticky error."""
    gateway, preferences, _ = display
    preferences.save("DP-1", DisplayMode("1920x1080", "60.00"))
    gateway.restore_saved_async()
    assert gateway._startup_ready.wait(3)
    assert gateway._restore_error is not None
    assert gateway.inspect()[0].name == "HDMI-1"
    assert gateway._restore_error is None


def test_restore_failure_surfaces_when_still_no_outputs(display, monkeypatch) -> None:
    """If nothing is active yet, inspect reports the restore failure with a stable code."""
    gateway, preferences, _ = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    monkeypatch.setenv(
        "XRANDR_QUERY",
        "Screen 0: minimum 320 x 200, current 640 x 480, maximum 8192 x 8192\n"
        "HDMI-1 disconnected\n",
    )
    gateway.restore_saved_async()
    assert gateway._startup_ready.wait(3)
    with pytest.raises(DisplayError) as raised:
        gateway.inspect()
    assert raised.value.code == "restore_failed"
    assert "No configurable" in str(raised.value) or "HDMI" in str(raised.value)


def test_failed_apply_restores_previous_mode(display, monkeypatch) -> None:
    """The watchdog restores the prior mode if the requested mode fails."""
    gateway, preferences, log = display
    monkeypatch.setenv("XRANDR_FAIL", "1")
    with pytest.raises(DisplayError, match="APPLY_FAILED"):
        gateway.begin("HDMI-1", DisplayMode("1280x720", "60.00"))
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00" in log.read_text()
    assert preferences.load() == {}


def test_reassert_active_force_reapplies_matching_mode_and_primary(display) -> None:
    """Forced reassert re-runs xrandr and moves primary onto the active output."""
    gateway, preferences, log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    preferences.save_brightness(90)
    log.write_text("")
    gateway.reassert_active(force=True)
    text = log.read_text()
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00 --primary" in text
    assert "--output HDMI-1 --brightness 0.90" in text
    assert "Broadcast RGB" not in text


def test_outputs_supporting_broadcast_rgb_parses_prop_blocks() -> None:
    """Only connected outputs that advertise Broadcast RGB are selected."""
    assert x11_display._outputs_supporting_broadcast_rgb(PROP_WITH_BROADCAST_RGB) == frozenset({"HDMI-1"})
    assert x11_display._outputs_supporting_broadcast_rgb(QUERY) == frozenset()


def test_restore_and_reassert_set_broadcast_rgb_full_when_present(display, monkeypatch) -> None:
    """Pi vc4 exposes Broadcast RGB; restore and reassert force Full range."""
    gateway, preferences, log = display
    monkeypatch.setenv("XRANDR_PROP", PROP_WITH_BROADCAST_RGB)
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    log.write_text("")
    gateway.restore_saved()
    assert '--output HDMI-1 --set Broadcast RGB Full' in log.read_text()
    log.write_text("")
    gateway.reassert_active(force=True)
    assert '--output HDMI-1 --set Broadcast RGB Full' in log.read_text()


def test_restore_saved_async_forces_full_range_without_preferences(display, monkeypatch) -> None:
    """First boot has no display.yaml but must still set Broadcast RGB Full."""
    gateway, preferences, log = display
    assert not preferences.path.exists()
    monkeypatch.setenv("XRANDR_PROP", PROP_WITH_BROADCAST_RGB)
    log.write_text("")
    gateway.restore_saved_async()
    assert gateway._startup_ready.wait(3)
    assert '--output HDMI-1 --set Broadcast RGB Full' in log.read_text()


def test_reassert_active_without_force_only_sets_primary_when_mode_matches(display) -> None:
    """Non-forced reassert leaves a matching mode alone and only sets primary."""
    gateway, preferences, log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    log.write_text("")
    gateway.reassert_active(force=False)
    text = log.read_text()
    assert "--mode" not in text
    assert "--output HDMI-1 --primary" in text


def test_reassert_active_skips_while_change_in_progress(display) -> None:
    """Reassert must not fight an open confirmation watchdog."""
    gateway, _, log = display
    change = gateway.begin("HDMI-1", DisplayMode("1280x720", "60.00"))
    before = log.read_text()
    gateway.reassert_active(force=True)
    assert log.read_text() == before
    change.cancel()


def test_connected_names_lists_connected_outputs(display) -> None:
    """Hotplug polling reads connected output names from xrandr."""
    gateway, _, _ = display
    assert gateway.connected_names() == frozenset({"HDMI-1"})
    assert gateway.connection_state() == (frozenset({"HDMI-1"}), frozenset({"HDMI-1"}))


INACTIVE_QUERY = """\
Screen 0: minimum 320 x 200, current 640 x 480, maximum 8192 x 8192
HDMI-0 connected
   1920x1080     60.00 +  50.00
   1280x720      60.00
DP-0 disconnected primary
"""


def test_reassert_active_enables_connected_output_without_crtc(display, monkeypatch) -> None:
    """Late TV attach leaves HDMI connected with no *; recovery must still modeset."""
    gateway, preferences, log = display
    preferences.save("HDMI-0", DisplayMode("1920x1080", "60.00"))
    monkeypatch.setenv("XRANDR_QUERY", INACTIVE_QUERY)
    log.write_text("")
    gateway.reassert_active(force=True)
    assert "--output HDMI-0 --mode 1920x1080 --rate 60.00 --primary" in log.read_text()


def test_connection_state_reports_inactive_connected_outputs(display, monkeypatch) -> None:
    """Hotplug sees connected-without-mode as needing recovery."""
    gateway, _, _ = display
    monkeypatch.setenv("XRANDR_QUERY", INACTIVE_QUERY)
    connected, active = gateway.connection_state()
    assert connected == frozenset({"HDMI-0"})
    assert active == frozenset()


def test_display_hotplug_monitor_recovers_on_request(display) -> None:
    """CEC-style request debounces then forces reassert and runs the after hook."""
    from pideck.infrastructure.x11_display import DisplayHotplugMonitor

    gateway, preferences, log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    after: list[str] = []
    monitor = DisplayHotplugMonitor(
        gateway, after=lambda: after.append("done"), interval=0.05, debounce=0.05,
    )
    monitor.start()
    log.write_text("")
    monitor.request()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not after:
        time.sleep(0.02)
    monitor.close()
    assert after == ["done"]
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00 --primary" in log.read_text()


def test_display_hotplug_monitor_recovers_when_outputs_change(display, monkeypatch) -> None:
    """A new connected output set schedules the same forced reassert path."""
    from pideck.infrastructure.x11_display import DisplayHotplugMonitor

    gateway, preferences, log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    after: list[str] = []
    link_events: list[bool] = []
    states = iter([
        (frozenset(), frozenset()),
        (frozenset({"HDMI-1"}), frozenset({"HDMI-1"})),
        (frozenset({"HDMI-1"}), frozenset({"HDMI-1"})),
    ])

    def fake_state() -> tuple[frozenset[str], frozenset[str]]:
        try:
            return next(states)
        except StopIteration:
            return frozenset({"HDMI-1"}), frozenset({"HDMI-1"})

    monkeypatch.setattr(gateway, "connection_state", fake_state)
    monitor = DisplayHotplugMonitor(
        gateway,
        after=lambda: after.append("done"),
        on_link_changed=link_events.append,
        interval=0.05,
        debounce=0.05,
    )
    monitor.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not after:
        time.sleep(0.02)
    monitor.close()
    assert after == ["done"]
    assert link_events == [True]
    assert "--primary" in log.read_text()


def test_display_hotplug_monitor_reports_link_down(display, monkeypatch) -> None:
    """Losing all connected outputs notifies the HDMI-down listener."""
    from pideck.infrastructure.x11_display import DisplayHotplugMonitor

    gateway, preferences, _log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    link_events: list[bool] = []
    states = iter([
        (frozenset({"HDMI-1"}), frozenset({"HDMI-1"})),
        (frozenset(), frozenset()),
        (frozenset(), frozenset()),
    ])

    def fake_state() -> tuple[frozenset[str], frozenset[str]]:
        try:
            return next(states)
        except StopIteration:
            return frozenset(), frozenset()

    monkeypatch.setattr(gateway, "connection_state", fake_state)
    monitor = DisplayHotplugMonitor(
        gateway, on_link_changed=link_events.append, interval=0.05, debounce=0.05,
    )
    monitor.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and link_events != [False]:
        time.sleep(0.02)
    monitor.close()
    assert link_events == [False]


def test_display_hotplug_monitor_recovers_inactive_connected(display, monkeypatch) -> None:
    """Connected HDMI without a CRTC must trigger recovery even if the name set is stable."""
    from pideck.infrastructure.x11_display import DisplayHotplugMonitor

    gateway, preferences, log = display
    preferences.save("HDMI-0", DisplayMode("1920x1080", "60.00"))
    after: list[str] = []
    states = iter([
        (frozenset({"HDMI-0"}), frozenset()),
        (frozenset({"HDMI-0"}), frozenset()),
        (frozenset({"HDMI-0"}), frozenset({"HDMI-0"})),
    ])

    def fake_state() -> tuple[frozenset[str], frozenset[str]]:
        try:
            return next(states)
        except StopIteration:
            return frozenset({"HDMI-0"}), frozenset({"HDMI-0"})

    monkeypatch.setattr(gateway, "connection_state", fake_state)
    monkeypatch.setenv("XRANDR_QUERY", INACTIVE_QUERY)
    monitor = DisplayHotplugMonitor(
        gateway, after=lambda: after.append("done"), interval=0.05, debounce=0.05,
    )
    monitor.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not after:
        time.sleep(0.02)
    monitor.close()
    assert after == ["done"]
    assert "--output HDMI-0 --mode 1920x1080 --rate 60.00 --primary" in log.read_text()


PRIMARY_MISPLACED_QUERY = """\
Screen 0: minimum 320 x 200, current 1920 x 1080, maximum 8192 x 8192
DP-0 disconnected primary
HDMI-1 connected 1920x1080+0+0
   1920x1080     60.00*+  59.94
   1280x720      60.00
"""


def test_primary_name_reads_disconnected_primary(display, monkeypatch) -> None:
    """primary_name reports whichever output carries the RandR primary flag."""
    gateway, _, _ = display
    monkeypatch.setenv("XRANDR_QUERY", PRIMARY_MISPLACED_QUERY)
    assert gateway.primary_name() == "DP-0"


def test_display_hotplug_monitor_recovers_misplaced_primary(display, monkeypatch) -> None:
    """Primary stuck on a disconnected DP must reassert onto the active HDMI."""
    from pideck.infrastructure.x11_display import DisplayHotplugMonitor

    gateway, preferences, log = display
    preferences.save("HDMI-1", DisplayMode("1920x1080", "60.00"))
    after: list[str] = []
    monkeypatch.setenv("XRANDR_QUERY", PRIMARY_MISPLACED_QUERY)
    monkeypatch.setattr(
        gateway,
        "connection_state",
        lambda: (frozenset({"HDMI-1"}), frozenset({"HDMI-1"})),
    )
    monitor = DisplayHotplugMonitor(
        gateway, after=lambda: after.append("done"), interval=0.05, debounce=0.05,
    )
    monitor.start()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not after:
        time.sleep(0.02)
    monitor.close()
    assert after == ["done"]
    assert "--output HDMI-1 --mode 1920x1080 --rate 60.00 --primary" in log.read_text()
