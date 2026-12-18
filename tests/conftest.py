"""Keep every test away from the developer's desktop session and home directory.

This runs before any test module imports Qt or PiDeck. Tests that need a real
X server start their own isolated one (see ``test_x11_appliance.py``).
"""

import atexit
import json
import os
from pathlib import Path
import shutil
import tempfile

# Short path: AF_UNIX socket names below it must stay under 108 bytes.
_HOME = Path(tempfile.mkdtemp(prefix="pideck-test-"))
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
_RUNTIME = _HOME / "run"
_RUNTIME.mkdir(mode=0o700)

# The interface is designed at 1080p; the plugin's own default screen is 800x800.
_SCREEN = _HOME / "screen.json"
_SCREEN.write_text(json.dumps({"screens": [{
    "name": "TV", "x": 0, "y": 0, "width": 1920, "height": 1080,
    "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1,
}]}), encoding="utf-8")

for _name in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"):
    os.environ.pop(_name, None)
for _name in [name for name in os.environ if name.startswith(("PIDECK_", "XDG_"))]:
    if _name not in {"PIDECK_RUN_X11_TESTS", "PIDECK_XVFB_BIN"}:
        del os.environ[_name]
os.environ.update(
    HOME=str(_HOME),
    XDG_RUNTIME_DIR=str(_RUNTIME),
    QT_QPA_PLATFORM=f"offscreen:configfile={_SCREEN}",
)

import pytest  # noqa: E402
from PySide6.QtCore import QObject, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _shared_application():
    """Create the one widget-capable application before any test can create a lesser one."""
    application = QApplication.instance() or QApplication([])
    application.setQuitOnLastWindowClosed(False)
    yield application


@pytest.fixture(autouse=True)
def _appliance_host(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend the same host everywhere: one Bluetooth adapter and a private appliance home."""
    from pideck.infrastructure import bluez, remote_support

    adapters = _HOME / "bluetooth"
    (adapters / "hci0").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(bluez, "_BLUETOOTH_CLASS", adapters)
    monkeypatch.setattr(remote_support, "appliance_home", lambda: _HOME)


@pytest.fixture(autouse=True)
def _clean_shared_application(_shared_application):
    """Drop windows, timers and event filters a test left on the shared application."""
    application = _shared_application
    windows_before = application.topLevelWidgets()
    children_before = application.children()
    yield
    for window in application.topLevelWidgets():
        if window not in windows_before:
            window.hide()
    for child in application.children():
        if child in children_before or type(child) is QObject:
            continue
        if isinstance(child, QTimer):
            child.stop()
        application.removeEventFilter(child)
    while application.overrideCursor() is not None:
        application.restoreOverrideCursor()
