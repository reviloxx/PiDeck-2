"""Shared menu of focusable buttons for remote, gamepad and keyboard."""

from collections.abc import Sequence
from typing import Generic, TypeVar

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QKeyEvent, QShowEvent
from PySide6.QtWidgets import QBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from pideck.application.ports.input import InputAction, InputEvent
from pideck.domain.configuration import ApplicationProfile
from pideck.domain.theme import ThemeDefinition

from .deferred import call_soon
from .localization import tr
from .system_panel import create_system_panel, set_status
from .theme import apply_theme
from .wallpaper import WallpaperDialog


_ENTER_KEYS = frozenset({Qt.Key.Key_Return, Qt.Key.Key_Enter})
_ActionT = TypeVar("_ActionT")


class ActionsDialog(WallpaperDialog, Generic[_ActionT]):
    """List choices as buttons below a title; the last button closes the menu.

    Subclasses add detail lines in ``_build_details`` and name their choices in
    ``_action_text`` and ``_action_value``.
    """

    action_chosen = Signal(str)
    closes_on_choice = False

    def __init__(
        self, name: str, actions: Sequence[_ActionT], theme: ThemeDefinition, language: str, parent: QWidget,
    ) -> None:
        """Build a fullscreen menu focused on its first action."""
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle(name)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self._language = language
        # True until the Enter/OK that opened the menu has finished.
        self._opening = True
        layout = create_system_panel(self, max_width=620, fit_content=True)
        self.title = QLabel(name, self)
        self.title.setObjectName("settings_heading")
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self._build_details(layout)
        self.status = self._detail_label(layout, "system_status")
        self.status.hide()
        self._buttons_layout = QVBoxLayout()
        self._buttons_layout.setSpacing(10)
        layout.addLayout(self._buttons_layout)
        self.buttons: list[QPushButton] = []
        self.back = self._button(tr(language, "back"), "settings_back")
        self.back.clicked.connect(self.reject)
        layout.addWidget(self.back)
        apply_theme(self, theme)
        self.set_actions(actions)

    def _build_details(self, layout: QBoxLayout) -> None:
        """Add lines between the title and the buttons."""

    def _action_text(self, action: _ActionT) -> str:
        """Return the button text of one choice."""
        raise NotImplementedError

    def _action_value(self, action: _ActionT) -> str:
        """Return the identifier emitted by ``action_chosen``."""
        raise NotImplementedError

    def _detail_label(self, layout: QBoxLayout, name: str = "settings_hint") -> QLabel:
        label = QLabel(self)
        label.setObjectName(name)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def set_actions(self, actions: Sequence[_ActionT], focus: _ActionT | None = None) -> None:
        """Replace the offered actions, keeping focus on ``focus`` when still offered."""
        for button in self.buttons:
            self._buttons_layout.removeWidget(button)
            button.deleteLater()
        self.buttons = []
        target: QPushButton | None = None
        for action in actions:
            button = self._button(self._action_text(action), "settings_footer")
            button.setProperty("action", self._action_value(action))
            button.clicked.connect(lambda _=False, chosen=action: self.choose(chosen))
            self._buttons_layout.addWidget(button)
            # Show now; layouts otherwise show new children later, which blocks moving focus to them.
            button.show()
            self.buttons.append(button)
            if action is focus:
                target = button
        (target or (self.buttons[0] if self.buttons else self.back)).setFocus(Qt.FocusReason.OtherFocusReason)

    def actions(self) -> tuple[str, ...]:
        """Return the offered action values in display order."""
        return tuple(str(button.property("action")) for button in self.buttons)

    def choose(self, action: _ActionT) -> None:
        """Trigger an offered action as if its button was activated."""
        self.action_chosen.emit(self._action_value(action))
        if self.closes_on_choice:
            self.accept()

    def set_busy(self, busy: bool) -> None:
        """Disable action buttons while a worker runs; keep Back usable."""
        for button in self.buttons:
            button.setEnabled(not busy)

    def set_error(self, message: str) -> None:
        """Show a failure on this dialog."""
        set_status(self.status, message, error=True)

    def set_notice(self, message: str) -> None:
        """Show a non-error status (for example a display PIN)."""
        set_status(self.status, message)

    def clear_status(self) -> None:
        """Hide the dialog status line."""
        set_status(self.status, "")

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
        call_soon(self, self._finish_opening)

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
        # Avoid Qt treating the first action as the dialog default activated by Enter.
        button.setAutoDefault(False)
        button.setDefault(False)
        button.installEventFilter(self)
        return button


class ProfileDialog(ActionsDialog[ApplicationProfile]):
    """Choose one of an application's launch profiles."""

    closes_on_choice = True
    selected: ApplicationProfile | None = None

    def _action_text(self, action: ApplicationProfile) -> str:
        return action.name

    def _action_value(self, action: ApplicationProfile) -> str:
        return action.identifier

    def choose(self, action: ApplicationProfile) -> None:
        """Remember the chosen profile and close."""
        self.selected = action
        super().choose(action)
