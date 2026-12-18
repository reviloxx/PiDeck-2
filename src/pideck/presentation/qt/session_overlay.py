"""Console-style overlay shown above a running application for returning to PiDeck."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QHideEvent, QKeyEvent, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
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
from .clock_label import ClockLabel
from .localization import tr
from .scaling import set_design_size
from .system_panel import CARD_MARGINS, CARD_SPACING, PAGE_MARGINS
from .theme import ON_DARK_TEXT, SettingsComboBox, apply_theme, configure_combo_box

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
        refresh_rate_editable: bool = True,
    ) -> None:
        """Build the overlay; call ``open_overlay`` to show it above an application."""
        super().__init__(parent)
        self._theme = theme
        self._language = language
        self._display = display
        self._refresh_rate_editable = refresh_rate_editable
        self._rates: tuple[str, ...] = ()
        self._popup: tuple[QComboBox, int] | None = None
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
        root.setContentsMargins(*PAGE_MARGINS)
        root.setSpacing(0)

        header = QHBoxLayout()
        title = QLabel("PiDeck", self)
        title.setObjectName("launcher_title")
        header.addWidget(title, 0, Qt.AlignmentFlag.AlignTop)
        header.addStretch()
        self._clock = ClockLabel(language, self)
        header.addWidget(self._clock)
        root.addLayout(header)

        root.addStretch(1)
        center = QHBoxLayout()
        center.addStretch(1)
        self._card = QFrame(self)
        self._card.setObjectName("session_overlay_card")
        set_design_size(self._card, min_width=760, max_width=760)
        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(*CARD_MARGINS)
        card_layout.setSpacing(CARD_SPACING)

        self._heading = QLabel(tr(language, "session_overlay_title"), self._card)
        self._heading.setObjectName("settings_heading")
        card_layout.addWidget(self._heading)
        self._message = QLabel(tr(language, "session_overlay_message"), self._card)
        self._message.setObjectName("settings_description")
        self._message.setWordWrap(True)
        card_layout.addWidget(self._message)
        card_layout.addStretch()

        # Shared full-width action column: equal buttons, then muted rate control.
        actions = QVBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(CARD_SPACING)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(12)
        self.cancel_button = QPushButton(tr(language, "cancel"), self._card)
        self.cancel_button.setObjectName("settings_back")
        self.confirm_button = QPushButton(tr(language, "session_overlay_confirm"), self._card)
        self.confirm_button.setObjectName("settings_footer")
        # Keep the old name for callers/tests that activate the return action.
        self.return_button = self.confirm_button
        for button in (self.cancel_button, self.confirm_button):
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.installEventFilter(self)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            buttons.addWidget(button, 1)
        actions.addLayout(buttons)

        self._refresh_row = QWidget(self._card)
        self._refresh_row.setObjectName("session_overlay_refresh")
        refresh_layout = QVBoxLayout(self._refresh_row)
        refresh_layout.setContentsMargins(0, 0, 0, 0)
        refresh_layout.setSpacing(6)
        self._refresh_label = QLabel(tr(language, "session_overlay_refresh"), self._refresh_row)
        self._refresh_label.setObjectName("settings_description")
        refresh_layout.addWidget(self._refresh_label)
        self.refresh_rate = SettingsComboBox(self._refresh_row)
        self.refresh_rate.setObjectName("settings_control")
        configure_combo_box(self.refresh_rate)
        self.refresh_rate.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.refresh_rate.installEventFilter(self)
        refresh_layout.addWidget(self.refresh_rate)
        actions.addWidget(self._refresh_row)
        self._refresh_row.hide()
        card_layout.addLayout(actions)

        center.addWidget(self._card, 0, Qt.AlignmentFlag.AlignCenter)
        center.addStretch(1)
        root.addLayout(center)
        root.addStretch(1)

        footer = QHBoxLayout()
        self._connected_inputs = ConnectedInputsStrip(theme, language, self, color=ON_DARK_TEXT)
        footer.addWidget(
            self._connected_inputs, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
        )
        footer.addStretch()
        root.addLayout(footer)

        self.cancel_button.clicked.connect(self.dismiss)
        self.confirm_button.clicked.connect(self._request_return)
        self.refresh_rate.activated.connect(self._apply_selected_rate)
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
        fill = QColor(self._theme.colors["background"])
        self._backdrop = compose_backdrop(capture_blurred_screen(), fill)
        self._backdrop_label.setPixmap(self._backdrop)
        self._update_clock()
        self._sync_refresh_dropdown()
        present_fullscreen(self, stays_on_top=True)
        self._backdrop_label.setGeometry(self.rect())
        self._backdrop_label.lower()
        self._backdrop_label.show()
        self.cancel_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self._clock_timer.start()

    def hideEvent(self, event: QHideEvent) -> None:
        """Cancel pending fullscreen reasserts when the overlay hides."""
        self._close_popup(restore=False)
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
        if self._popup is not None:
            combo, initial = self._popup
            if event.action in (InputAction.UP, InputAction.DOWN):
                step = -1 if event.action is InputAction.UP else 1
                combo.setCurrentIndex(max(0, min(combo.count() - 1, combo.currentIndex() + step)))
            elif event.action is InputAction.ACTIVATE:
                self._close_popup(restore=False)
                self._apply_selected_rate()
            elif event.action in (InputAction.BACK, InputAction.MENU, InputAction.HOME):
                combo.setCurrentIndex(initial)
                self._close_popup(restore=False)
            return
        if event.action in (InputAction.MENU, InputAction.HOME, InputAction.BACK):
            self.dismiss()
            return
        focus = self.focusWidget()
        if event.action is InputAction.ACTIVATE:
            if (
                isinstance(focus, QComboBox)
                and focus is self.refresh_rate
                and self.refresh_rate.isVisible()
                and self._refresh_rate_editable
            ):
                self._popup = (focus, focus.currentIndex())
                focus.showPopup()
                return
            if isinstance(focus, QPushButton):
                focus.click()
            return
        if event.action is InputAction.DOWN and isinstance(focus, QPushButton):
            if self._refresh_row.isVisible() and self._refresh_rate_editable:
                self.refresh_rate.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if event.action is InputAction.UP and focus is self.refresh_rate:
            self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        if event.action in (InputAction.LEFT, InputAction.RIGHT):
            if focus is self.refresh_rate:
                return
            target = self.confirm_button if event.action is InputAction.RIGHT else self.cancel_button
            target.setFocus(Qt.FocusReason.OtherFocusReason)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Enter activates the focused control; Escape stays in the application."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            focus = self.focusWidget()
            if (
                isinstance(focus, QComboBox)
                and focus is self.refresh_rate
                and self.refresh_rate.isVisible()
                and self._refresh_rate_editable
            ):
                self._popup = (focus, focus.currentIndex())
                focus.showPopup()
                event.accept()
                return
            if isinstance(focus, QPushButton):
                focus.click()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            return
        if self.focusWidget() is self.refresh_rate and self._refresh_row.isVisible():
            if event.key() == Qt.Key.Key_Up:
                self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
                event.accept()
                return
        if event.key() == Qt.Key.Key_Down and isinstance(self.focusWidget(), QPushButton):
            if self._refresh_row.isVisible() and self._refresh_rate_editable:
                self.refresh_rate.setFocus(Qt.FocusReason.OtherFocusReason)
                event.accept()
                return
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            if self.focusWidget() is self.refresh_rate:
                event.accept()
                return
            target = self.confirm_button if event.key() == Qt.Key.Key_Right else self.cancel_button
            target.setFocus(Qt.FocusReason.OtherFocusReason)
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Move between cancel, confirm, and the refresh-rate dropdown."""
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            if watched in (self.cancel_button, self.confirm_button):
                if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    target = self.confirm_button if event.key() == Qt.Key.Key_Right else self.cancel_button
                    target.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if (
                    event.key() == Qt.Key.Key_Down
                    and self._refresh_row.isVisible()
                    and self._refresh_rate_editable
                ):
                    self.refresh_rate.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                    watched.click()
                    return True
            if (
                watched is self.refresh_rate
                and self._refresh_row.isVisible()
                and self._refresh_rate_editable
            ):
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
                    self._popup = (self.refresh_rate, self.refresh_rate.currentIndex())
                    self.refresh_rate.showPopup()
                    return True
                if event.key() == Qt.Key.Key_Up:
                    self.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
        return super().eventFilter(watched, event)

    def _update_clock(self) -> None:
        """Refresh the date and time using the local system timezone."""
        self._clock.refresh()

    def _request_return(self) -> None:
        """Hide first so the launcher can restore without the overlay on top."""
        self._clock_timer.stop()
        self.hide()
        self._backdrop = QPixmap()
        self._backdrop_label.clear()
        self.return_requested.emit()

    def _close_popup(self, *, restore: bool) -> None:
        """Hide an open refresh-rate popup, optionally restoring the prior index."""
        if self._popup is None:
            return
        combo, initial = self._popup
        self._popup = None
        if restore:
            combo.setCurrentIndex(initial)
        combo.hidePopup()

    def _sync_refresh_dropdown(self) -> None:
        """Show supported rates for the active resolution when more than one exists."""
        self._rates = ()
        self._close_popup(restore=False)
        if self._display is None:
            self._refresh_row.hide()
            return
        try:
            outputs = self._display.inspect()
        except DisplayError:
            _LOGGER.debug("Unable to inspect display for overlay refresh dropdown", exc_info=True)
            self._refresh_row.hide()
            return
        if not outputs:
            self._refresh_row.hide()
            return
        output = outputs[0]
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
        if len(rates) < 2:
            self._refresh_row.hide()
            return
        with QSignalBlocker(self.refresh_rate):
            self.refresh_rate.clear()
            selected = 0
            for index, rate in enumerate(rates):
                self.refresh_rate.addItem(
                    tr(self._language, "session_overlay_refresh_value", rate=rate),
                    rate,
                )
                if rate == output.current.rate:
                    selected = index
            self.refresh_rate.setCurrentIndex(selected)
        self.refresh_rate.setEnabled(self._refresh_rate_editable)
        self._refresh_label.setEnabled(self._refresh_rate_editable)
        self.refresh_rate.setFocusPolicy(
            Qt.FocusPolicy.StrongFocus
            if self._refresh_rate_editable
            else Qt.FocusPolicy.NoFocus
        )
        self._refresh_row.show()

    def _apply_selected_rate(self, _index: int | None = None) -> None:
        """Apply the dropdown selection at the current resolution."""
        if (
            self._display is None
            or not self._refresh_row.isVisible()
            or not self._refresh_rate_editable
        ):
            return
        rate = self.refresh_rate.currentData()
        if not isinstance(rate, str) or not rate:
            return
        try:
            mode = self._display.set_refresh_rate(rate)
        except DisplayError:
            _LOGGER.warning("Unable to set overlay refresh rate to %s", rate, exc_info=True)
            return
        applied = mode.rate if isinstance(mode, DisplayMode) else rate
        index = self.refresh_rate.findData(applied)
        if index >= 0 and index != self.refresh_rate.currentIndex():
            with QSignalBlocker(self.refresh_rate):
                self.refresh_rate.setCurrentIndex(index)
