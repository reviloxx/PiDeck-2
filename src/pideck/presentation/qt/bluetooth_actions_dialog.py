"""Controller-friendly action menu for one Bluetooth device."""

from PySide6.QtCore import QEvent, QObject, QTimer, Qt, Signal
from PySide6.QtGui import QKeyEvent, QShowEvent
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from pideck.application.bluetooth_items import BluetoothAction
from pideck.application.ports.bluetooth import BluetoothDevice
from pideck.application.ports.input import InputAction, InputEvent
from pideck.domain.theme import ThemeDefinition

from .localization import tr
from .system_panel import create_system_panel, set_status
from .theme import apply_theme
from .wallpaper import WallpaperDialog


_ENTER_KEYS = frozenset({Qt.Key.Key_Return, Qt.Key.Key_Enter})

_ACTION_KEYS = {
    BluetoothAction.PAIR: "bluetooth_pair",
    BluetoothAction.CONNECT: "bluetooth_connect",
    BluetoothAction.DISCONNECT: "bluetooth_disconnect",
}


def device_state_label(device: BluetoothDevice, language: str) -> str:
    """Return the localized Connected / Paired / Available label for a device."""
    if device.connected:
        return tr(language, "bluetooth_connected")
    if device.paired:
        return tr(language, "bluetooth_paired")
    return tr(language, "bluetooth_available")


class BluetoothActionsDialog(WallpaperDialog):
    """List the actions available for one Bluetooth device as focusable buttons."""

    action_chosen = Signal(str)

    def __init__(
        self,
        device: BluetoothDevice,
        actions: tuple[BluetoothAction, ...],
        theme: ThemeDefinition,
        language: str,
        parent: QWidget,
    ) -> None:
        """Build a fullscreen menu whose last entry closes it."""
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle(device.name)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self._language = language
        # True until the Enter/OK that opened the menu has finished.
        self._opening = True
        layout = create_system_panel(self, max_width=620, max_height=640)
        self.title = QLabel(device.name, self)
        self.title.setObjectName("settings_heading")
        layout.addWidget(self.title)
        self.state = QLabel(self)
        self.state.setObjectName("settings_hint")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        self.status = QLabel(self)
        self.status.setObjectName("system_status")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        self._buttons_layout = QVBoxLayout()
        self._buttons_layout.setSpacing(10)
        layout.addLayout(self._buttons_layout)
        layout.addStretch()
        self.buttons: list[QPushButton] = []
        self.back = self._button(tr(language, "back"), "settings_back")
        self.back.clicked.connect(self.reject)
        layout.addWidget(self.back)
        apply_theme(self, theme)
        self.set_details(device)
        self.set_actions(actions)

    def set_details(self, device: BluetoothDevice) -> None:
        """Refresh the device identity and connection state line."""
        self.clear_status()
        self.setWindowTitle(device.name)
        self.title.setText(device.name)
        self.state.setText(device_state_label(device, self._language))

    def set_actions(
        self, actions: tuple[BluetoothAction, ...], focus: BluetoothAction | None = None,
    ) -> None:
        """Replace the offered actions, keeping focus on ``focus`` when still offered."""
        for button in self.buttons:
            self._buttons_layout.removeWidget(button)
            button.deleteLater()
        self.buttons = []
        target: QPushButton | None = None
        for action in actions:
            button = self._button(tr(self._language, _ACTION_KEYS[action]), "settings_footer")
            button.setProperty("action", action.value)
            button.clicked.connect(lambda _=False, chosen=action: self._choose(chosen))
            self._buttons_layout.addWidget(button)
            button.show()
            self.buttons.append(button)
            if action is focus:
                target = button
        (target or (self.buttons[0] if self.buttons else self.back)).setFocus(Qt.FocusReason.OtherFocusReason)

    def set_busy(self, busy: bool) -> None:
        """Disable action buttons while a worker runs; keep Back usable."""
        for button in self.buttons:
            button.setEnabled(not busy)

    def set_error(self, message: str) -> None:
        """Show a Bluetooth failure on this dialog."""
        set_status(self.status, message, error=True)

    def set_notice(self, message: str) -> None:
        """Show a non-error status (for example a display PIN)."""
        set_status(self.status, message)

    def clear_status(self) -> None:
        """Hide the dialog status line."""
        set_status(self.status, "")

    def actions(self) -> tuple[str, ...]:
        """Return the offered action values in display order."""
        return tuple(str(button.property("action")) for button in self.buttons)

    def choose(self, action: BluetoothAction) -> None:
        """Trigger an offered action as if its button was activated."""
        self._choose(action)

    def handle_input(self, event: InputEvent) -> None:
        """Route controller and remote input to the menu buttons."""
        if not event.pressed:
            return
        if self._opening and event.action is InputAction.ACTIVATE:
            return
        if event.action is InputAction.BACK:
            self.reject()
        elif event.action is InputAction.ACTIVATE:
            focus = self.focusWidget()
            if isinstance(focus, QPushButton):
                focus.click()
        elif event.action in (InputAction.UP, InputAction.DOWN):
            self._move_focus(-1 if event.action is InputAction.UP else 1)

    def showEvent(self, event: QShowEvent) -> None:
        """Clear the opening guard after the current key event has settled."""
        super().showEvent(event)
        QTimer.singleShot(0, self._finish_opening)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Move between buttons; ignore leftover Enter; activate with Enter once ready."""
        if isinstance(event, QKeyEvent) and event.key() in _ENTER_KEYS and not event.isAutoRepeat():
            if self._opening:
                return True
            if event.type() == QEvent.Type.KeyPress and isinstance(watched, QPushButton):
                watched.click()
                return True
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._move_focus(-1 if event.key() == Qt.Key.Key_Up else 1)
                return True
        return super().eventFilter(watched, event)

    def _finish_opening(self) -> None:
        self._opening = False

    def _move_focus(self, step: int) -> None:
        order = [*self.buttons, self.back]
        current = self.focusWidget()
        index = order.index(current) if current in order else 0
        order[max(0, min(len(order) - 1, index + step))].setFocus(Qt.FocusReason.OtherFocusReason)

    def _button(self, text: str, name: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Avoid Qt treating Pair as the dialog default activated by Enter.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.installEventFilter(self)
        return button

    def _choose(self, action: BluetoothAction) -> None:
        self.action_chosen.emit(action.value)
