"""Controller-friendly Bluetooth discovery, pairing, and connection controls."""

from collections.abc import Callable
import logging
from threading import Event
from typing import Protocol

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QTimer, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QWidget,
)

from pideck.application.bluetooth_items import BluetoothAction, available_actions
from pideck.application.ports.bluetooth import (
    BluetoothDevice, BluetoothError, BluetoothGateway, BluetoothState, PairingRequest,
)
from pideck.application.ports.input import InputAction, InputEvent
from pideck.domain.keyboard_layout import DEFAULT_KEYBOARD_LAYOUT, KeyboardLayout
from pideck.domain.theme import ThemeDefinition

from .bluetooth_actions_dialog import BluetoothActionsDialog, device_state_label
from .localization import tr
from .network_window import WirelessKeyDialog
from .power_dialog import ConfirmationDialog
from .system_panel import add_action_button, build_system_window, set_status
from .theme import apply_theme
from .wallpaper import WallpaperDialog


_LOGGER = logging.getLogger(__name__)


class PairingAgent(Protocol):
    """Provide user-mediated responses to pairing requests."""

    def on_request(self, callback: Callable[[PairingRequest], None]) -> None:
        """Subscribe to pairing requests."""
        ...

    def on_notice(self, callback: Callable[[PairingRequest], None]) -> None:
        """Subscribe to codes that must be displayed on screen."""
        ...

    def on_cancel(self, callback: Callable[[], None]) -> None:
        """Subscribe to cancellation by the Bluetooth service."""
        ...

    def set_target(self, path: str | None) -> None:
        """Restrict prompts to the selected device."""
        ...

    def respond(self, value: bool | str | int | None) -> None:
        """Answer or cancel a pending request."""
        ...

    def close(self) -> None:
        """Release the pairing agent."""
        ...


class BluetoothWindow(WallpaperDialog):
    """Manage Bluetooth devices without automatically authorizing pairing."""

    def __init__(
        self, gateway: BluetoothGateway, agent: PairingAgent,
        theme: ThemeDefinition, language: str, parent: QWidget,
        *, keyboard_layout: KeyboardLayout = DEFAULT_KEYBOARD_LAYOUT,
    ) -> None:
        """Create a Bluetooth settings view using injected system operations."""
        super().__init__(parent)
        self._keyboard_layout = keyboard_layout
        self._gateway = gateway
        self._agent = agent
        self._theme = theme
        self._language = language
        self._state: BluetoothState | None = None
        self._closed = False
        self._busy: str | None = None
        self._pairing_path: str | None = None
        self._pair_dialog: QDialog | None = None
        self.dialog: BluetoothActionsDialog | None = None
        self._dialog_path: str | None = None
        self._cancel_discovery = Event()
        self.setWindowTitle(tr(language, "bluetooth"))
        self.setModal(True)
        frame = build_system_window(self, tr(language, "bluetooth"), tr(language, "bluetooth_description"))
        self.status = frame.status
        layout = frame.content
        self.devices = QListWidget(self)
        self.devices.setObjectName("settings_applications")
        self.devices.installEventFilter(self)
        layout.addWidget(self.devices, stretch=1)
        top = QHBoxLayout()
        top.addStretch()
        self.power = self._button(top, "bluetooth_enable")
        self.scan = self._button(top, "bluetooth_scan")
        layout.addLayout(top)
        self.refresh = self._button(frame.footer, "bluetooth_refresh")
        self.back = self._button(frame.footer, "back", back=True)
        self.devices.currentItemChanged.connect(self._selection_changed)
        self.devices.itemClicked.connect(lambda _item: self.activate_selected())
        self.devices.itemActivated.connect(lambda _item: self.activate_selected())
        self.power.clicked.connect(self._toggle_power)
        self.scan.clicked.connect(self._discover)
        self.refresh.clicked.connect(lambda: self._run("inspect", self._gateway.inspect))
        self.back.clicked.connect(self.reject)
        self._agent.on_request(self._request_pairing_input)
        self._agent.on_notice(self._show_pairing_notice)
        self._agent.on_cancel(self._cancel_prompt)
        self.finished.connect(self._finish)
        apply_theme(self, theme)
        self._run("inspect", self._gateway.inspect)

    def _button(self, layout: QHBoxLayout, key: str, *, back: bool = False) -> QPushButton:
        button = add_action_button(self, layout, tr(self._language, key), back=back)
        # Enter on the device list must open the menu, not click a dialog default.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.installEventFilter(self)
        return button

    def selected(self) -> BluetoothDevice | None:
        """Return the highlighted device, if any."""
        item = self.devices.currentItem()
        value = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        return value if isinstance(value, BluetoothDevice) else None

    def activate_selected(self) -> None:
        """Open the options menu for the highlighted device."""
        device = self.selected()
        if device is None or self._busy is not None or self.dialog is not None:
            return
        if self._state is None or not self._state.powered:
            return
        actions = available_actions(device)
        if not actions:
            return
        dialog = BluetoothActionsDialog(device, actions, self._theme, self._language, self)
        self.dialog, self._dialog_path = dialog, device.path
        dialog.action_chosen.connect(self._handle_action)
        dialog.finished.connect(lambda _result: self._close_dialog(dialog))
        dialog.showFullScreen()
        dialog.raise_()
        dialog.activateWindow()

    def _handle_action(self, action: str) -> None:
        device = self._dialog_device()
        if device is None:
            return
        if action == BluetoothAction.PAIR:
            self._pair(device)
        elif action == BluetoothAction.CONNECT:
            self._device_action("connect", device)
        elif action == BluetoothAction.DISCONNECT:
            self._device_action("disconnect", device)

    def _dialog_device(self) -> BluetoothDevice | None:
        if self._dialog_path is None:
            return None
        selected = self.selected()
        if selected is not None and selected.path == self._dialog_path:
            return selected
        if self._state is None:
            return None
        return next((item for item in self._state.devices if item.path == self._dialog_path), None)

    def _close_dialog(self, dialog: BluetoothActionsDialog) -> None:
        if self.dialog is dialog:
            self.dialog = None
            self._dialog_path = None
        self.activateWindow()
        if self.devices.isEnabled() and self.devices.count():
            self.devices.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self._ensure_visible_focus()

    def _run(self, kind: str, operation: Callable[[], BluetoothState]) -> None:
        if self._busy is not None or self._closed:
            return
        self._busy = kind
        set_status(self.status, tr(self._language, "wifi_working"))
        self._set_controls()
        self._refresh_dialog()

        def execute() -> None:
            if self._closed:
                self._busy = None
                self._agent.close()
                return
            error_message: str | None = None
            try:
                result = operation()
            except BluetoothError as error:
                error_message = str(error)
            except Exception:
                _LOGGER.exception("Unexpected Bluetooth operation failure")
                error_message = tr(self._language, "bluetooth_unavailable")
            else:
                if not self._closed:
                    self._show_state(result)
            finally:
                self._busy = None
                if kind == "pair":
                    self._pairing_path = None
                    self._agent.set_target(None)
                if self._closed:
                    self._agent.close()
                else:
                    self._set_controls()
                    self._refresh_dialog()
                    if error_message is not None:
                        self._show_error(error_message)
                    self._ensure_visible_focus()

        QTimer.singleShot(0, execute)

    def _show_state(self, state: BluetoothState) -> None:
        self._state = state
        selected = self.selected()
        with QSignalBlocker(self.devices):
            self.devices.clear()
            for device in state.devices:
                status = device_state_label(device, self._language)
                item = QListWidgetItem(f"{device.name} - {status}", self.devices)
                item.setData(Qt.ItemDataRole.UserRole, device)
                if selected is not None and device.path == selected.path:
                    self.devices.setCurrentItem(item)
                elif self._dialog_path is not None and device.path == self._dialog_path:
                    self.devices.setCurrentItem(item)
            if self.devices.currentRow() < 0 and state.devices:
                self.devices.setCurrentRow(0)
        set_status(self.status, tr(self._language, "bluetooth_select" if state.powered else "bluetooth_off"))
        self.power.setText(tr(self._language, "bluetooth_disable" if state.powered else "bluetooth_enable"))
        if self.dialog is None:
            if state.devices and state.powered:
                self.devices.setFocus(Qt.FocusReason.OtherFocusReason)
            else:
                self.power.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_error(self, message: str) -> None:
        text = tr(self._language, "bluetooth_error", message=message)
        if self.dialog is not None:
            self.dialog.set_error(text)
            set_status(self.status, "")
        else:
            set_status(self.status, text, error=True)

    def _ensure_visible_focus(self) -> None:
        """Keep focus on an enabled control after operations disable the focused one."""
        if self.dialog is not None:
            return
        focus = self.focusWidget()
        if focus is not None and focus.isEnabled() and focus.isVisible():
            return
        if self.devices.isEnabled() and self.devices.count():
            self.devices.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        for button in (self.power, self.scan, self.refresh, self.back):
            if button.isEnabled():
                button.setFocus(Qt.FocusReason.OtherFocusReason)
                return

    def _selection_changed(self, *_: object) -> None:
        self._set_controls()

    def _set_controls(self) -> None:
        ready = self._busy is None and self._state is not None
        powered = ready and self._state is not None and self._state.powered
        self.devices.setEnabled(powered)
        self.power.setEnabled(ready)
        self.scan.setEnabled(powered)
        self.refresh.setEnabled(self._busy is None)

    def _refresh_dialog(self) -> None:
        dialog = self.dialog
        if dialog is None or self._dialog_path is None:
            return
        device = self._dialog_device()
        if device is None:
            dialog.reject()
            return
        actions = available_actions(device, busy=False)
        if not actions:
            dialog.reject()
            return
        focus: BluetoothAction | None = None
        focused = dialog.focusWidget()
        if isinstance(focused, QPushButton):
            value = focused.property("action")
            if value in {action.value for action in BluetoothAction}:
                focus = BluetoothAction(str(value))
        dialog.set_details(device)
        dialog.set_actions(actions, focus=focus)
        dialog.set_busy(self._busy is not None)

    def _toggle_power(self) -> None:
        if self._state is not None:
            enabled = not self._state.powered
            self._run("power", lambda: self._gateway.set_power(enabled))

    def _discover(self) -> None:
        self._cancel_discovery.clear()
        self._run("discover", lambda: self._gateway.discover(self._cancel_discovery))

    def _pair(self, device: BluetoothDevice) -> None:
        if device.paired:
            return
        self._pairing_path = device.path
        self._agent.set_target(device.path)
        self._run("pair", lambda: self._gateway.pair(device.path))

    def _device_action(self, action: str, device: BluetoothDevice) -> None:
        operation = self._gateway.connect if action == "connect" else self._gateway.disconnect
        self._run(action, lambda: operation(device.path))

    def _request_pairing_input(self, request: PairingRequest) -> None:
        if self._closed or self._pair_dialog is not None:
            self._agent.respond(None)
            return
        if request.kind in {"pin", "passkey"}:
            dialog = WirelessKeyDialog(
                self._theme, self._language, self,
                title_key="bluetooth_enter_pin" if request.kind == "pin" else "bluetooth_enter_passkey",
                max_length=16 if request.kind == "pin" else 6,
                keyboard_layout=self._keyboard_layout,
            )
            self._pair_dialog = dialog

            def finish(result: int) -> None:
                text = dialog.entry.text()
                dialog.entry.clear()
                self._pair_dialog = None
                value: str | int | None = None
                if result == QDialog.DialogCode.Accepted:
                    if request.kind == "pin" and text.isprintable() and 1 <= len(text.encode("utf-8")) <= 16:
                        value = text
                    elif request.kind == "passkey" and text.isascii() and text.isdigit() and len(text) <= 6:
                        value = int(text)
                self._agent.respond(value)
                dialog.deleteLater()

            dialog.finished.connect(finish)
            dialog.open()
            return
        if request.kind not in {"confirmation", "authorization"}:
            self._agent.respond(None)
            return
        message = tr(
            self._language,
            "bluetooth_confirm_code" if request.kind == "confirmation" else "bluetooth_authorize",
            code=request.value,
        )
        dialog = ConfirmationDialog(
            tr(self._language, "bluetooth_pair"), message, tr(self._language, "continue"),
            tr(self._language, "cancel"), self._theme, self,
        )
        self._pair_dialog = dialog

        def finish_confirmation(result: int) -> None:
            self._pair_dialog = None
            self._agent.respond(result == QDialog.DialogCode.Accepted)
            dialog.deleteLater()

        dialog.finished.connect(finish_confirmation)
        dialog.open()

    def _show_pairing_notice(self, request: PairingRequest) -> None:
        if request.kind not in {"display_pin", "display_passkey"}:
            return
        message = tr(self._language, "bluetooth_enter_on_device", code=request.value)
        if self.dialog is not None:
            self.dialog.set_notice(message)
        else:
            set_status(self.status, message)

    def _cancel_prompt(self) -> None:
        if self._pair_dialog is not None:
            self._pair_dialog.reject()

    def handle_input(self, event: InputEvent) -> None:
        """Route gamepad input to pairing prompts, the device menu, or list controls."""
        if not event.pressed:
            return
        if isinstance(self._pair_dialog, ConfirmationDialog):
            self._pair_dialog.handle_input(event)
            return
        if self._pair_dialog is not None:
            focus = QApplication.focusWidget()
            if event.action is InputAction.BACK:
                self._pair_dialog.reject()
                return
            if event.action is InputAction.ACTIVATE and isinstance(focus, QPushButton):
                focus.click()
                return
            keys = {
                InputAction.LEFT: Qt.Key.Key_Left, InputAction.RIGHT: Qt.Key.Key_Right,
                InputAction.UP: Qt.Key.Key_Up, InputAction.DOWN: Qt.Key.Key_Down,
                InputAction.ACTIVATE: Qt.Key.Key_Return,
            }
            key = keys.get(event.action)
            if focus is not None and key is not None:
                QApplication.sendEvent(focus, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
            return
        if self.dialog is not None:
            self.dialog.handle_input(event)
            return
        if event.action is InputAction.BACK:
            self.reject()
            return
        focus = self.focusWidget()
        if event.action is InputAction.ACTIVATE:
            if isinstance(focus, QPushButton):
                focus.click()
            elif focus is self.devices:
                self.activate_selected()
            return
        keys = {
            InputAction.LEFT: Qt.Key.Key_Left, InputAction.RIGHT: Qt.Key.Key_Right,
            InputAction.UP: Qt.Key.Key_Up, InputAction.DOWN: Qt.Key.Key_Down,
        }
        key = keys.get(event.action)
        if focus is not None and key is not None:
            QApplication.sendEvent(focus, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Navigate between the device list, power/scan row, and footer."""
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            key = event.key()
            if watched is self.devices and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.isAutoRepeat():
                self.activate_selected()
                return True
            rows = [
                [widget for widget in row if widget.isEnabled()]
                for row in ((self.devices,), (self.power, self.scan), (self.refresh, self.back))
            ]
            rows = [row for row in rows if row]
            if watched is self.devices and key == Qt.Key.Key_Down and self.devices.currentRow() < self.devices.count() - 1:
                return super().eventFilter(watched, event)
            if watched is self.devices and key == Qt.Key.Key_Up:
                return super().eventFilter(watched, event)
            for row_index, row in enumerate(rows):
                if watched not in row:
                    continue
                index = row.index(watched)
                if key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and isinstance(watched, QPushButton):
                    step = -1 if key == Qt.Key.Key_Left else 1
                    row[max(0, min(len(row) - 1, index + step))].setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                    target_index = max(0, min(len(rows) - 1, row_index + (-1 if key == Qt.Key.Key_Up else 1)))
                    target = rows[target_index]
                    target[min(index, len(target) - 1)].setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
        return super().eventFilter(watched, event)

    def _finish(self, _result: int) -> None:
        self._closed = True
        self._cancel_discovery.set()
        self._gateway.cancel_discovery()
        if self.dialog is not None:
            self.dialog.reject()
        self._cancel_prompt()
        self._agent.respond(None)
        if self._pairing_path is None:
            self._agent.close()
            return
        path = self._pairing_path
        self._agent.set_target(None)

        def cancel_pairing() -> None:
            try:
                self._gateway.cancel_pairing(path)
            except BluetoothError as error:
                _LOGGER.warning("Unable to cancel Bluetooth pairing: %s", error)

        QTimer.singleShot(0, cancel_pairing)
