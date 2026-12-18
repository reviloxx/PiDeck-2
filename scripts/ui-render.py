#!/usr/bin/env python3
"""Render every PiDeck screen offscreen to PNG files, without a display or appliance.

Example: .venv/bin/python scripts/ui-render.py --size 3840x2160 --language en --theme nordic

The hardware gateways are the fakes of the test suite. Blurred backdrops are
black because there is no desktop to capture.
"""

import argparse
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Render the requested combination of size, language and theme."""
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--size", default="1920x1080", help="screen size (default: %(default)s)")
    options.add_argument("--language", choices=("en", "de"), default="de")
    options.add_argument("--theme", default="default")
    options.add_argument("--background", default="glow")
    options.add_argument("--output", type=Path, default=Path("/tmp/pideck-ui-review"))
    options.add_argument("--only", default="", help="render only screens whose name contains this text")
    arguments = options.parse_args()
    width, height = (int(value) for value in arguments.size.split("x"))
    with tempfile.TemporaryDirectory(prefix="pideck-render-") as directory:
        home = Path(directory)
        (home / "run").mkdir(mode=0o700)
        screen = home / "screen.json"
        screen.write_text(json.dumps({"screens": [{
            "name": "TV", "x": 0, "y": 0, "width": width, "height": height,
            "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1,
        }]}), encoding="utf-8")
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "PIDECK_IMAGE"):
            os.environ.pop(name, None)
        os.environ.update(
            HOME=directory, XDG_RUNTIME_DIR=str(home / "run"), QT_QPA_PLATFORM=f"offscreen:configfile={screen}",
        )
        sys.path[:0] = [str(ROOT / "src"), str(ROOT)]
        arguments.output.mkdir(parents=True, exist_ok=True)
        return _render(arguments, home)


def _render(arguments: argparse.Namespace, home: Path) -> int:
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget

    from pideck import bootstrap
    from pideck.application.application_items import ApplicationAction
    from pideck.application.pideck_updates import PiDeckUpdateInfo, PiDeckUpdateStatus, ReleaseNote
    from pideck.application.ports.network import WirelessNetwork
    from pideck.application.ports.updates import UpdateInfo, UpdateStatus
    from pideck.domain.input_settings import CecSettings
    from pideck.domain.keyboard_layout import KeyboardLayout
    from pideck.infrastructure.audio_preferences import AudioPreferencesStore
    from pideck.presentation.qt.application_actions_dialog import ApplicationActionsDialog
    from pideck.presentation.qt.audio_window import AudioWindow
    from pideck.presentation.qt.bluetooth_window import BluetoothWindow
    from pideck.presentation.qt.connected_inputs import ConnectedInputs
    from pideck.presentation.qt.display_window import DisplayWindow
    from pideck.presentation.qt.drives_window import DrivesWindow
    from pideck.presentation.qt.network_window import NetworkWindow
    from pideck.presentation.qt.power_dialog import PowerDialog
    from pideck.presentation.qt.session_overlay import SessionOverlay
    from pideck.presentation.qt.settings_window import SettingsWindow
    from pideck.presentation.qt.system_info_window import SystemInfoWindow
    from pideck.presentation.qt.timezone_window import TimezoneWindow
    from pideck.presentation.qt.wireless_key_dialog import WirelessKeyDialog
    from tests import (
        test_audio_window, test_bluetooth_window, test_display_window, test_drives,
        test_network_window, test_system_info_window, test_timezone_window,
    )

    application = QApplication([])
    language, output = arguments.language, arguments.output
    dependencies = bootstrap.build_dependencies(ROOT / "config" / "pideck.yaml")
    configuration = dependencies.configuration
    configuration = replace(
        configuration,
        home=replace(configuration.home, theme=arguments.theme, background=arguments.background, snowflakes="off"),
        settings=replace(configuration.settings, language=language),
    )
    dependencies = replace(dependencies, configuration=configuration)
    root = ROOT / "config"
    theme = dependencies.theme_repository.get(arguments.theme)

    def wanted(name: str) -> bool:
        return arguments.only in name

    def save(window: QWidget, name: str) -> None:
        if not wanted(name):
            return
        for _ in range(8):
            application.processEvents()
            QTest.qWait(40)
        path = output / f"{name}.png"
        window.grab().save(str(path))
        print(path, flush=True)

    home_window = bootstrap.build_launcher_window(dependencies, root)
    home_window.set_connected_inputs(ConnectedInputs(cec=True, gamepad=True, keyboard=True))
    home_window.show_launcher()
    save(home_window, "01-home")
    home_window.set_loading_application(configuration.applications[0].identifier)
    save(home_window, "02-home-loading")
    home_window.set_loading_application(None)

    settings = SettingsWindow(
        configuration, theme, root, system_enabled=True, network_enabled=True,
        input_settings=CecSettings(), keyboard_layout=KeyboardLayout.GERMAN, build_date="2026-12-16",
        pideck_update_info=PiDeckUpdateInfo(
            PiDeckUpdateStatus.AVAILABLE, "0.6.69", "0.6.70",
            release_notes=(ReleaseNote("0.6.70", "- First change\n- Second change"),),
            previous_version="0.6.68",
        ),
    )
    for number, entry in enumerate(configuration.applications):
        current, newer = f"{number + 2}.4.1", f"{number + 2}.5.0"
        settings._apps._handle_update_status(UpdateInfo(
            entry.identifier, entry.name,
            UpdateStatus.AVAILABLE if number == 1 else UpdateStatus.UP_TO_DATE,
            current, newer if number == 1 else None,
        ))
    settings.showFullScreen()
    for page, name in enumerate(("appearance", "applications", "info", "system", "input")):
        settings._select_page(page)
        save(settings, f"1{page}-settings-{name}")
    settings.hide()

    agent = test_bluetooth_window.Agent()
    network = test_network_window.FakeNetwork()
    network.scan = lambda: (
        WirelessNetwork("Wohnzimmer", "wlan0", "WPA2", 92, connected=True),
        WirelessNetwork("Gäste", "wlan0", "", 61),
        WirelessNetwork("Nachbar", "wlan0", "WPA2", 18),
    )
    windows = {
        "20-audio": lambda: AudioWindow(
            test_audio_window.Audio(), AudioPreferencesStore(home / "audio.yaml"), theme, language, home_window,
        ),
        "21-display": lambda: DisplayWindow(test_display_window.Display(), theme, language, home_window),
        "22-timezone": lambda: TimezoneWindow(test_timezone_window.Timezone(), theme, language, home_window),
        "23-bluetooth": lambda: BluetoothWindow(
            test_bluetooth_window.Gateway(agent), agent, theme, language, home_window,
        ),
        "24-network": lambda: NetworkWindow(network, theme, language, home_window),
        "25-key-entry": lambda: WirelessKeyDialog(theme, language, home_window),
        "26-drives": lambda: DrivesWindow(
            test_drives.Storage(), theme, language, home_window, shares=test_drives.Shares(),
        ),
        "27-system-info": lambda: SystemInfoWindow(test_system_info_window.Gateway(), theme, language, home_window),
        "30-confirmation": lambda: PowerDialog("turn_off", theme, language, home_window),
        "31-actions": lambda: ApplicationActionsDialog(
            "Kodi", (ApplicationAction.MOVE, ApplicationAction.REMOVE), theme, language, home_window,
        ),
    }
    for name, create in windows.items():
        if not wanted(name):
            continue
        window = create()
        window.showFullScreen()
        save(window, name)
        window.close()
    overlay = SessionOverlay(theme, language, display=test_display_window.Display())
    overlay.open_overlay()
    save(overlay, "32-overlay")
    # Skip interpreter teardown: the fakes leave worker threads behind.
    sys.stdout.flush()
    os._exit(0)


if __name__ == "__main__":
    raise SystemExit(main())
