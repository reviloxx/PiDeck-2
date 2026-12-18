"""Footer strip showing which physical input sources are currently connected."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from pideck.domain.theme import ThemeDefinition

from .localization import tr
from .scaling import current_scale, scaled
from .theme import symbol_pixmap

_ICON_SIZE = 32


@dataclass(frozen=True, slots=True)
class ConnectedInputs:
    """Snapshot of live CEC / gamepad / keyboard presence."""

    cec: bool = False
    gamepad: bool = False
    keyboard: bool = False


class ConnectedInputsStrip(QWidget):
    """Non-focusable row of theme input icons; hidden sources stay invisible."""

    def __init__(
        self,
        theme: ThemeDefinition,
        language: str,
        parent: QWidget | None = None,
        *,
        color: str | None = None,
    ) -> None:
        """Build empty icon slots; call ``set_inputs`` when presence changes."""
        super().__init__(parent)
        self._theme = theme
        self._color = color
        self._language = language
        self.setObjectName("connected_inputs_strip")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self._cec = self._make_icon("input_hint_cec")
        self._gamepad = self._make_icon("input_hint_gamepad")
        self._keyboard = self._make_icon("input_hint_keyboard")
        for label in (self._cec, self._gamepad, self._keyboard):
            layout.addWidget(label)
        layout.addStretch(1)
        self.set_scale(current_scale(self))
        self.set_inputs(ConnectedInputs())

    def set_language(self, language: str) -> None:
        """Refresh tooltips when the UI language changes."""
        self._language = language if language in {"en", "de"} else "en"
        self._cec.setToolTip(tr(self._language, "input_hint_cec"))
        self._gamepad.setToolTip(tr(self._language, "input_hint_gamepad"))
        self._keyboard.setToolTip(tr(self._language, "input_hint_keyboard"))

    def set_theme(self, theme: ThemeDefinition) -> None:
        """Reload icon pixmaps after a theme change."""
        self._theme = theme
        self.set_scale(current_scale(self))

    def set_scale(self, factor: float) -> None:
        """Render the icons sharply at the scaled size."""
        theme = self._theme
        color = self._color or theme.colors["text"]
        size = scaled(_ICON_SIZE, factor)
        self._cec.setPixmap(symbol_pixmap(theme.icons.get("input_cec"), size, color))
        self._gamepad.setPixmap(symbol_pixmap(theme.icons.get("input_gamepad"), size, color))
        self._keyboard.setPixmap(symbol_pixmap(theme.icons.get("input_keyboard"), size, color))

    def set_inputs(self, inputs: ConnectedInputs) -> None:
        """Show only icons for sources that are currently connected."""
        self._cec.setVisible(inputs.cec)
        self._gamepad.setVisible(inputs.gamepad)
        self._keyboard.setVisible(inputs.keyboard)
        self.setVisible(inputs.cec or inputs.gamepad or inputs.keyboard)

    def _make_icon(self, hint_key: str) -> QLabel:
        """Create one decorative input-source icon label."""
        label = QLabel(self)
        label.setObjectName("connected_input_icon")
        label.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        label.setToolTip(tr(self._language, hint_key))
        label.hide()
        return label
