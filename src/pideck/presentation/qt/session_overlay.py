"""Console-style overlay shown above a running application for returning to PiDeck."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QHideEvent, QKeyEvent, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pideck.application.ports.display import DisplayError, DisplayGateway, DisplayMode
from pideck.application.ports.input import InputAction, InputEvent
from pideck.application.refresh_rate import rates_for_resolution
from pideck.domain.theme import ThemeDefinition

from .blurred_backdrop import (
    blur_pixmap,
    capture_blurred_screen,
    compose_backdrop,
    grab_is_useful,
)
from .connected_inputs import ConnectedInputs, ConnectedInputsStrip
from .fullscreen import cancel_fullscreen_reassert, present_fullscreen
from .localization import clock_text, tr
from .theme import apply_theme

# Re-export blur helpers for existing tests and callers.
__all__ = [
    "SessionOverlay",
    "blur_pixmap",
    "capture_blurred_screen",
    "compose_backdrop",
    "grab_is_useful",
]

_LOGGER = logging.getLogger(__name__)


class SessionOverlay(QDialog):
    """Stay-on-top home confirmation with a blurred app backdrop."""

    return_requested = Signal()
    dismissed = Signal()

    def __init__(
        self,
        theme: ThemeDefinition,
        language: str,
        parent: QWidget | None = None,
        *,
        display: DisplayGateway | None = None,
    ) -> None:
        """Build the overlay; call ``open_overlay`` to show it above an application."""
        super().__init__(parent)
        self._theme = theme
        self._language = language
        self._display = display
        self._rates: tuple[str, ...] = ()
        self._current_rate: str | None = None
        self._backdrop = QPixmap()
        self.setObjectName("session_overlay")
        self.setModal(True)
        self.setWindowTitle("PiDeck")
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setAutoFillBackground(True)
        self._backdrop_label = QLabel(self)
        self._backdrop_label.setObjectName("session_overlay_backdrop")
        self._backdrop_label.setScaledContents(True)
        self._backdrop_label.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self._backdrop_label.lower()

        root = QVBoxLayout(self)
        root.setContentsMargins(56, 44, 56, 44)
        root.setSpacing(0)

        header = QHBoxLayout()
        title = QLabel("PiDeck", self)
        title.setObjectName("launcher_title")
        header.addWidget(title)
        header.addStretch()
        self._clock_label = QLabel(self)
        self._clock_label.setObjectName("launcher_clock")
        self._clock_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(self._clock_label)
        root.addLayout(header)

        root.addStretch(1)
        center = QHBoxLayout()
        center.addStretch(1)
        self._card = QFrame(self)
        self._card.setObjectName("session_overlay_card")
        self._card.setMaximumWidth(760)
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(40, 34, 40, 28)
        card_layout.setSpacing(14)

        self._heading = QLabel(tr(language, "session_overlay_title"), self._card)
        self._heading.setObjectName("settings_heading")
        card_layout.addWidget(self._heading)
        self._message = QLabel(tr(language, "session_overlay_message"), self._card)
        self._message.setObjectName("settings_description")
        self._message.setWordWrap(True)
        card_layout.addWidget(self._message)
        card_layout.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel_button = QPushButton(tr(language, "cancel"), self._card)
        self.cancel_button.setObjectName("settings_back")
        self.confirm_button = QPushButton(tr(language, "session_overlay_confirm"), self._card)
        self.confirm_button.setObjectName("settings_footer")
        # Keep the old name for callers/tests that activate the return action.
        self.return_button = self.confirm_button
        for button in (self.cancel_button, self.confirm_button):
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.installEventFilter(self)
            buttons.addWidget(button)
        card_layout.addLayout(buttons)

        self._refresh_strip = QFrame(self._card)
        self._refresh_strip.setObjectName("session_overlay_refresh")
        self._refresh_strip.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._refresh_strip.installEventFilter(self)
        refresh_row = QHBoxLayout(self._refresh_strip)
        refresh_row.setContentsMargins(0, 8, 0, 0)
        refresh_row.setSpacing(10)
        self._refresh_label = QLabel(tr(language, "session_overlay_refresh"), self._refresh_strip)
        self._refresh_label.setObjectName("settings_description")
        refresh_row.addWidget(self._refresh_label)
        refresh_row.addStretch(1)
        self._refresh_prev = QLabel("‹", self._refresh_strip)
        self._refresh_prev.setObjectName("session_overlay_refresh_affordance")
        refresh_row.addWidget(self._refresh_prev)
        self._refresh_value = QLabel(self._refresh_strip)
        self._refresh_value.setObjectName("session_overlay_refresh_value")
        self._refresh_value.setAlignment(Qt.AlignmentFlag.AlignCenter)
        refresh_row.addWidget(self._refresh_value)
        self._refresh_next = QLabel("›", self._refresh_strip)
        self._refresh_next.setObjectName("session_overlay_refresh_affordance")
        refresh_row.addWidget(self._refresh_next)
        card_layout.addWidget(self._refresh_strip)
        self._refresh_strip.hide()

        center.addWidget(self._card, 0, Qt.AlignmentFlag.AlignCenter)
        center.addStretch(1)
        root.addLayout(center)
        root.addStretch(1)

        footer = QHBoxLayout()
        self._connected_inputs = ConnectedInputsStrip(theme, language, self)
        footer.addWidget(
            self._connected_inputs, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        footer.addStretch()
        root.addLayout(footer)

        self.cancel_button.clicked.connect(self.dismiss)
        self.confirm_button.clicked.connect(self._request_return)
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._update_clock)
        apply_theme(self, theme)

    def set_connected_inputs(self, inputs: ConnectedInputs) -> None:
        """Refresh the footer strip of currently connected input sources."""
        self._connected_inputs.set_inputs(inputs)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the backdrop label matched to the dialog size."""
        super().resizeEvent(event)
        self._backdrop_label.setGeometry(self.rect())
        self._backdrop_label.lower()

    def open_overlay(self) -> None:
        """Capture the screen, raise the overlay, and focus cancel by default."""
        if self.isVisible():
            self.hide()
            QApplication.processEvents()
        fill = QColor(self._theme.colors["background"])
        self._backdrop = compose_backdrop(capture_blurred_screen(), fill)
        self._backdrop_label.setPixmap(self._backdrop)
        self._update_clock()
        self._sync_refresh_strip()
        present_fullscreen(self, stays_on_top=True)
        self._backdrop_label.setGeometry(self.rect())
        self._backdrop_label.lower()
        self._backdrop_label.show()
        self.cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._clock_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        """Cancel pending fullscreen reasserts when the overlay hides."""
        cancel_fullscreen_reassert(self)
        super().hideEvent(event)

    def dismiss(self) -> None:
        """Hide the overlay without stopping the application."""
        if self.isVisible():
            self._clock_timer.stop()
            self.hide()
            self._backdrop = QPixmap()
            self._backdrop_label.clear()
            self.dismissed.emit()

    def handle_input(self, event: InputEvent) -> None:
        """Route remote/gamepad input; MENU/BACK abort, ACTIVATE clicks focus."""
        if not event.pressed:
            return
        if event.action in (InputAction.MENU, InputAction.HOME, InputAction.BACK):
            self.dismiss()
            return
        focus = self.focusWidget()
        if focus is self._refresh_strip and self._refresh_strip.isVisible():
            if event.action is InputAction.LEFT:
                self._cycle_refresh(-1)
                return
            if event.action is InputAction.RIGHT:
                self._cycle_refresh(1)
                return
            if event.action is InputAction.UP:
                self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            if event.action is InputAction.ACTIVATE:
                return
        if event.action is InputAction.ACTIVATE:
            if isinstance(focus, QPushButton):
                focus.click()
            return
        if event.action is InputAction.DOWN and isinstance(focus, QPushButton):
            if self._refresh_strip.isVisible():
                self._refresh_strip.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if event.action in (InputAction.LEFT, InputAction.RIGHT):
            target = self.confirm_button if event.action is InputAction.RIGHT else self.cancel_button
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Enter activates the focused button; Escape stays in the application."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            focus = self.focusWidget()
            if focus is self._refresh_strip:
                event.accept()
                return
            if isinstance(focus, QPushButton):
                focus.click()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            return
        if self.focusWidget() is self._refresh_strip and self._refresh_strip.isVisible():
            if event.key() == Qt.Key.Key_Left:
                self._cycle_refresh(-1)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Right:
                self._cycle_refresh(1)
                event.accept()
                return
            if event.key() == Qt.Key.Key_Up:
                self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
                event.accept()
                return
        if event.key() == Qt.Key.Key_Down and isinstance(self.focusWidget(), QPushButton):
            if self._refresh_strip.isVisible():
                self._refresh_strip.setFocus(Qt.FocusReason.OtherFocusReason)
                event.accept()
                return
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            target = self.confirm_button if event.key() == Qt.Key.Key_Right else self.cancel_button
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Move between cancel, confirm, and the refresh strip."""
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if watched in (self.cancel_button, self.confirm_button):
                if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    target = self.confirm_button if event.key() == Qt.Key.Key_Right else self.cancel_button
                    target.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if event.key() == Qt.Key.Key_Down and self._refresh_strip.isVisible():
                    self._refresh_strip.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                    watched.click()
                    return True
            if watched is self._refresh_strip and self._refresh_strip.isVisible():
                if event.key() == Qt.Key.Key_Left:
                    self._cycle_refresh(-1)
                    return True
                if event.key() == Qt.Key.Key_Right:
                    self._cycle_refresh(1)
                    return True
                if event.key() == Qt.Key.Key_Up:
                    self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                    return True
        return super().eventFilter(watched, event)

    def _update_clock(self) -> None:
        """Refresh the date and time using the local system timezone."""
        self._clock_label.setText(clock_text(self._language))

    def _request_return(self) -> None:
        """Hide first so the launcher can restore without the overlay on top."""
        self._clock_timer.stop()
        self.hide()
        self._backdrop = QPixmap()
        self._backdrop_label.clear()
        self.return_requested.emit()

    def _sync_refresh_strip(self) -> None:
        """Show supported rates for the active resolution when more than one exists."""
        self._rates = ()
        self._current_rate = None
        if self._display is None:
            self._refresh_strip.hide()
            return
        try:
            outputs = self._display.inspect()
        except DisplayError:
            _LOGGER.debug("Unable to inspect display for overlay refresh strip", exc_info=True)
            self._refresh_strip.hide()
            return
        if not outputs:
            self._refresh_strip.hide()
            return
        output = outputs[0]
        # Prefer primary when the gateway exposes it; otherwise first active output.
        primary = getattr(self._display, "primary_name", None)
        if callable(primary):
            try:
                name = primary()
            except DisplayError:
                name = None
            if isinstance(name, str):
                for candidate in outputs:
                    if candidate.name == name:
                        output = candidate
                        break
        rates = rates_for_resolution(output.modes, output.current.resolution)
        self._rates = rates
        self._current_rate = output.current.rate
        if len(rates) < 2:
            self._refresh_strip.hide()
            return
        self._update_refresh_value()
        self._refresh_strip.show()

    def _update_refresh_value(self) -> None:
        """Render the current rate into the muted strip."""
        rate = self._current_rate or ""
        self._refresh_value.setText(tr(self._language, "session_overlay_refresh_value", rate=rate))

    def _cycle_refresh(self, step: int) -> None:
        """Move to the next/previous supported rate and apply it immediately."""
        if self._display is None or len(self._rates) < 2:
            return
        current = self._current_rate
        if current in self._rates:
            index = self._rates.index(current)
        else:
            index = 0
        next_rate = self._rates[(index + step) % len(self._rates)]
        try:
            mode = self._display.set_refresh_rate(next_rate)
        except DisplayError:
            _LOGGER.warning("Unable to set overlay refresh rate to %s", next_rate, exc_info=True)
            return
        if isinstance(mode, DisplayMode):
            self._current_rate = mode.rate
        else:
            self._current_rate = next_rate
        self._update_refresh_value()
