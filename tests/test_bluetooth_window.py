"""Offscreen interaction tests for Bluetooth settings and pairing prompts."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QEventLoop, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from pideck.application.bluetooth_items import BluetoothAction, available_actions
from pideck.application.ports.bluetooth import BluetoothDevice, BluetoothError, BluetoothState, PairingRequest
from pideck.application.ports.input import InputAction, InputEvent
from pideck.infrastructure.config.defaults import DEFAULT_THEME
from pideck.infrastructure.config.parser import YamlConfigurationParser
from pideck.presentation.qt.bluetooth_window import BluetoothWindow
from pideck.presentation.qt.network_window import WirelessKeyDialog
from pideck.presentation.qt.settings_window import SettingsWindow
from tests.test_configuration import configuration_document
from tests.qt_helpers import with_qt_event_loop


@pytest.fixture(scope="module")
def application():
    """Provide an offscreen Qt application."""
    app = QApplication.instance() or QApplication([])
    previous = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    yield app
    app.setQuitOnLastWindowClosed(previous)


class Agent(QObject):
    """Simulate a user-mediated pairing agent."""

    requested = Signal(object)
    notice = Signal(object)
    cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.target = None
        self.response = None
        self.loop = None
        self.closed = False

    def set_target(self, path) -> None:
        self.target = path

    def on_request(self, callback) -> None:
        self.requested.connect(callback)

    def on_notice(self, callback) -> None:
        self.notice.connect(callback)

    def on_cancel(self, callback) -> None:
        self.cancelled.connect(callback)

    def respond(self, value) -> None:
        self.response = value
        if self.loop is not None:
            self.loop.quit()

    def close(self) -> None:
        self.closed = True


class Gateway:
    """Simulate a discovered device and pairing confirmation."""

    def __init__(self, agent: Agent) -> None:
        self.agent = agent
        self.paired = False
        self.connected = False

    def inspect(self) -> BluetoothState:
        return BluetoothState(True, (BluetoothDevice("/device", "Headphones", self.paired, self.connected),))

    def set_power(self, enabled: bool) -> BluetoothState:
        return BluetoothState(enabled, ())

    def discover(self, cancelled) -> BluetoothState:
        return self.inspect()

    def cancel_discovery(self) -> None:
        pass

    def pair(self, path: str) -> BluetoothState:
        assert self.agent.target == path
        loop = QEventLoop()
        self.agent.loop = loop
        QTimer.singleShot(0, lambda: self.agent.requested.emit(PairingRequest("confirmation", "123456")))
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
        self.agent.loop = None
        if self.agent.response is not True:
            raise BluetoothError("Pairing rejected")
        self.paired = True
        return self.inspect()

    def cancel_pairing(self, path: str) -> None:
        self.agent.respond(None)

    def connect(self, path: str) -> BluetoothState:
        self.connected = True
        return self.inspect()

    def disconnect(self, path: str) -> BluetoothState:
        self.connected = False
        return self.inspect()


def _wait(application: QApplication, condition) -> None:
    for _ in range(200):
        application.processEvents()
        if condition():
            return
        QTest.qWait(5)
    pytest.fail("Bluetooth operation did not complete")


def _ready(window: BluetoothWindow) -> bool:
    return window._state is not None and window.devices.count() == 1 and window.devices.isEnabled()


def test_available_actions_for_bluetooth_device_states() -> None:
    """Pair, connect, and disconnect are mutually exclusive by device state."""
    available = BluetoothDevice("/d", "Pad", paired=False, connected=False)
    paired = BluetoothDevice("/d", "Pad", paired=True, connected=False)
    connected = BluetoothDevice("/d", "Pad", paired=True, connected=True)
    assert available_actions(available) == (BluetoothAction.PAIR,)
    assert available_actions(paired) == (BluetoothAction.CONNECT,)
    assert available_actions(connected) == (BluetoothAction.DISCONNECT,)
    assert available_actions(available, busy=True) == ()


@pytest.mark.parametrize("confirm", [False, True])
@with_qt_event_loop
def test_pairing_requires_explicit_controller_confirmation(application: QApplication, confirm: bool) -> None:
    """Pairing is rejected by default and succeeds only after confirmation."""
    parent = QWidget()
    agent = Agent()
    gateway = Gateway(agent)
    window = BluetoothWindow(gateway, agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    window.activate_selected()
    application.processEvents()
    dialog = window.dialog
    assert dialog is not None
    assert dialog.actions() == ("pair",)

    def answer() -> None:
        assert window._pair_dialog is not None
        if confirm:
            window.handle_input(InputEvent(InputAction.RIGHT, "gamepad"))
        window.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))

    QTimer.singleShot(20, answer)
    dialog.choose(BluetoothAction.PAIR)
    _wait(application, lambda: window._busy is None)
    assert gateway.paired is confirm
    if confirm:
        assert window.dialog is dialog and dialog.actions() == ("connect",)
    else:
        assert "Pairing rejected" in dialog.status.text()
    window.close()
    assert agent.closed
    parent.close()


def test_bluetooth_window_opens_options_on_single_click(application: QApplication) -> None:
    """Clicking a device opens its options menu without pairing."""
    parent = QWidget()
    agent = Agent()
    gateway = Gateway(agent)
    window = BluetoothWindow(gateway, agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    assert window.dialog is None
    window.devices.itemClicked.emit(window.devices.item(0))
    application.processEvents()
    assert window.dialog is not None
    assert window.dialog.actions() == ("pair",)
    assert window.dialog.isVisible()
    assert not window.dialog.buttons[0].autoDefault()
    assert not gateway.paired
    window.dialog.reject()
    window.close()
    parent.close()


def test_bluetooth_window_enter_does_not_auto_pair(application: QApplication) -> None:
    """Enter that opens the menu must not also press Pair via Qt default-button handling."""
    parent = QWidget()
    agent = Agent()
    gateway = Gateway(agent)
    window = BluetoothWindow(gateway, agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    window.devices.setFocus()
    window.devices.itemActivated.emit(window.devices.item(0))
    application.processEvents()
    dialog = window.dialog
    assert dialog is not None and dialog.isVisible()
    assert not dialog.buttons[0].autoDefault() and not dialog.buttons[0].isDefault()
    QApplication.sendEvent(
        dialog.buttons[0],
        QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier),
    )
    application.processEvents()
    assert window.dialog is dialog and dialog.isVisible()
    assert not gateway.paired
    dialog.reject()
    window.close()
    parent.close()


def test_bluetooth_window_enter_does_not_toggle_power(application: QApplication) -> None:
    """Enter on a device must open options without clicking the dialog default (Power)."""
    parent = QWidget()
    agent = Agent()
    gateway = Gateway(agent)
    powers: list[bool] = []
    original = gateway.set_power

    def track_power(enabled: bool) -> BluetoothState:
        powers.append(enabled)
        return original(enabled)

    gateway.set_power = track_power  # type: ignore[method-assign]
    window = BluetoothWindow(gateway, agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    assert window.power.autoDefault() is False and window.power.isDefault() is False
    window.devices.setFocus()
    QTest.keyClick(window.devices, Qt.Key.Key_Return)
    application.processEvents()
    dialog = window.dialog
    assert dialog is not None and dialog.isVisible()
    assert powers == []
    assert window._busy is None
    assert dialog.actions() == ("pair",)
    assert dialog.buttons[0].isEnabled()
    assert dialog.focusWidget() is dialog.buttons[0]
    dialog.reject()
    window.close()
    parent.close()


def test_bluetooth_window_connects_and_disconnects_with_controller(application: QApplication) -> None:
    """Controller Activate opens the menu; connect and disconnect stay in the dialog."""
    parent = QWidget()
    agent = Agent()
    gateway = Gateway(agent)
    gateway.paired = True
    window = BluetoothWindow(gateway, agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    assert "Paired" in window.devices.item(0).text()
    window.devices.setFocus()
    window.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    application.processEvents()
    dialog = window.dialog
    assert dialog is not None
    assert dialog.actions() == ("connect",)
    assert dialog.state.text() == "Paired"
    dialog.choose(BluetoothAction.CONNECT)
    _wait(application, lambda: gateway.connected and window._busy is None)
    assert window.dialog is dialog and dialog.isVisible()
    assert dialog.actions() == ("disconnect",)
    assert dialog.state.text() == "Connected"
    assert "Connected" in window.devices.item(0).text()
    dialog.choose(BluetoothAction.DISCONNECT)
    _wait(application, lambda: not gateway.connected and window._busy is None)
    assert dialog.actions() == ("connect",)
    assert dialog.state.text() == "Paired"
    window.handle_input(InputEvent(InputAction.BACK, "gamepad"))
    application.processEvents()
    assert window.dialog is None and window.isVisible()
    window.close()
    parent.close()


def test_bluetooth_entry_supports_controller(application: QApplication) -> None:
    """The Bluetooth system row is reachable by gamepad."""
    config = YamlConfigurationParser().parse(configuration_document())
    window = SettingsWindow(config, DEFAULT_THEME, Path.cwd(), system_enabled=True)
    requests: list[bool] = []
    window.bluetooth_requested.connect(lambda: requests.append(True))
    window.show()
    window._select_page(2)
    window._bluetooth_row.setFocus()
    window.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    assert requests == [True]
    window.close()


def test_unavailable_bluetooth_keeps_back_usable(application: QApplication) -> None:
    """A missing adapter reports an error and leaves Back accessible."""
    class Unavailable(Gateway):
        def inspect(self) -> BluetoothState:
            raise BluetoothError("No adapter")

    parent = QWidget()
    agent = Agent()
    window = BluetoothWindow(Unavailable(agent), agent, DEFAULT_THEME, "en", parent)
    window.resize(1280, 720)
    window.show()
    _wait(application, lambda: "No adapter" in window.status.text())
    assert window.width() <= 1280 and window.height() <= 720
    assert window.back.isEnabled()
    assert not window.power.isEnabled()
    assert not window.scan.isEnabled()
    assert window.dialog is None
    window.close()
    parent.close()


@pytest.mark.parametrize(
    ("kind", "text", "expected"),
    [("pin", "1234", "1234"), ("pin", "🟦" * 5, None), ("passkey", "000001", 1), ("passkey", "abc", None)],
)
def test_pairing_input_is_validated_and_cleared(
    application: QApplication, kind: str, text: str, expected,
) -> None:
    """Pairing codes are validated, passed once, and removed from the editor."""
    parent = QWidget()
    agent = Agent()
    window = BluetoothWindow(Gateway(agent), agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    window._request_pairing_input(PairingRequest(kind))
    dialog = window._pair_dialog
    assert isinstance(dialog, WirelessKeyDialog)
    dialog.entry.setText(text)
    dialog.accept()
    assert agent.response == expected
    assert dialog.entry.text() == ""
    window.close()
    parent.close()


def test_pairing_pin_keyboard_accepts_gamepad_input(application: QApplication) -> None:
    """The Bluetooth PIN editor reuses the controller-operated keyboard."""
    parent = QWidget()
    parent.show()
    agent = Agent()
    window = BluetoothWindow(Gateway(agent), agent, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: _ready(window))
    window._request_pairing_input(PairingRequest("pin"))
    dialog = window._pair_dialog
    assert isinstance(dialog, WirelessKeyDialog)
    dialog._keys[0].setFocus()
    application.processEvents()
    window.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    assert dialog.entry.text() == "1"
    dialog.accept()
    assert agent.response == "1"
    window.close()
    parent.close()


def test_missing_bluetooth_service_is_reported_inside_the_window(application: QApplication) -> None:
    """Without BlueZ the window still opens, shows an error and keeps focus usable."""
    from pideck.infrastructure.bluetooth_unavailable import UnavailableBluetooth

    parent = QWidget()
    unavailable = UnavailableBluetooth("No Bluetooth adapter or Bluetooth service was found.")
    window = BluetoothWindow(unavailable, unavailable, DEFAULT_THEME, "en", parent)
    window.show()
    _wait(application, lambda: "No Bluetooth adapter" in window.status.text())

    assert window.status.property("error") is True
    assert window.focusWidget() is window.back
    assert window.back.objectName() == "settings_back"
    window.close()
    parent.close()
