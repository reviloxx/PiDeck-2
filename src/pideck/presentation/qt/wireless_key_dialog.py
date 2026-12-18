"""Masked key entry with an on-screen keyboard, for Wi-Fi keys and Bluetooth PINs."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QStackedWidget, QWidget,
)

from pideck.domain.keyboard_layout import DEFAULT_KEYBOARD_LAYOUT, KeyboardLayout
from pideck.domain.theme import ThemeDefinition

from .backspace_back import BACKSPACE_EDITS_TEXT
from .localization import tr
from .on_screen_keyboard import LETTER_ROWS, ON_SCREEN_COLUMNS, key_label, on_screen_characters, shifted
from .system_panel import create_system_panel
from .theme import apply_theme
from .wallpaper import WallpaperDialog


class WirelessKeyDialog(WallpaperDialog):
    """Collect a key using either a physical or on-screen keyboard."""

    def __init__(
        self, theme: ThemeDefinition, language: str, parent: QWidget,
        *, title_key: str = "wifi_key", max_length: int = 64,
        keyboard_layout: KeyboardLayout = DEFAULT_KEYBOARD_LAYOUT,
    ) -> None:
        """Create a masked key editor with controller-navigable character keys."""
        super().__init__(parent)
        self.setWindowTitle(tr(language, title_key))
        self.setModal(True)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self.setProperty(BACKSPACE_EDITS_TEXT, True)
        self._language = language
        self._shifted = False
        self._symbols = False
        layout = create_system_panel(self, max_width=1200, fit_content=True)
        title = QLabel(tr(language, title_key), self)
        title.setObjectName("settings_heading")
        layout.addWidget(title)
        self.entry = QLineEdit(self)
        self.entry.setObjectName("password_input")
        self.entry.setEchoMode(QLineEdit.EchoMode.Password)
        self.entry.setMaxLength(max_length)
        self.entry.installEventFilter(self)
        layout.addWidget(self.entry)
        self._characters = on_screen_characters(keyboard_layout)
        # Both pages keep the height of the taller one, so the panel does not jump.
        self._pages = QStackedWidget(self)
        grids = [self._add_page(), self._add_page()]
        self._keys: list[QPushButton] = []
        for index, character in enumerate(self._characters):
            key = self._button(key_label(character), "network_key")
            key.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            key.clicked.connect(
                lambda checked=False, position=index: self.entry.insert(self._character(position))
            )
            self._keys.append(key)
            row, column = divmod(index, ON_SCREEN_COLUMNS)
            grids[row >= LETTER_ROWS].addWidget(key, row % LETTER_ROWS, column)
        layout.addWidget(self._pages)
        self._shift_key = self._button(tr(language, "keyboard_shift"), "network_key")
        self._shift_key.clicked.connect(self._shift)
        self._symbols_key = self._button(tr(language, "keyboard_symbols"), "network_key")
        self._symbols_key.clicked.connect(self._toggle_symbols)
        space = self._button(tr(language, "keyboard_space"), "network_key")
        space.clicked.connect(lambda: self.entry.insert(" "))
        delete = self._button(tr(language, "keyboard_delete"), "network_key")
        delete.clicked.connect(self.entry.backspace)
        self._show_key = self._button(tr(language, "keyboard_show"), "network_key")
        self._show_key.clicked.connect(self._toggle_visible_text)
        self._editing = [self._shift_key, self._symbols_key, space, delete, self._show_key]
        editing = QHBoxLayout()
        editing.setSpacing(8)
        for button in self._editing:
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            editing.addWidget(button, stretch=1)
        layout.addLayout(editing)
        cancel = self._button(tr(language, "cancel"), "settings_back")
        cancel.clicked.connect(self.reject)
        confirm = self._button(tr(language, "continue"), "settings_footer")
        confirm.clicked.connect(self.accept)
        self._actions = [cancel, confirm]
        footer = QHBoxLayout()
        footer.addStretch()
        for button in self._actions:
            footer.addWidget(button)
        layout.addLayout(footer)
        self._show_page()
        apply_theme(self, theme)
        self._keys[0].setFocus(Qt.FocusReason.OtherFocusReason)

    def _add_page(self) -> QGridLayout:
        page = QWidget(self._pages)
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        for column in range(ON_SCREEN_COLUMNS):
            grid.setColumnStretch(column, 1)
        self._pages.addWidget(page)
        return grid

    def _button(self, text: str, name: str) -> QPushButton:
        button = QPushButton(text, self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        button.installEventFilter(self)
        return button

    def _character(self, index: int) -> str:
        """Return the character typed by the key at ``index`` in the current shift state."""
        character = self._characters[index]
        return shifted(character) if self._shifted else character

    def _shift(self) -> None:
        """Toggle uppercase letters without changing punctuation."""
        self._shifted = not self._shifted
        for index, button in enumerate(self._keys):
            button.setText(key_label(self._character(index)))

    def _toggle_symbols(self) -> None:
        self._symbols = not self._symbols
        self._show_page()

    def _toggle_visible_text(self) -> None:
        hidden = self.entry.echoMode() == QLineEdit.EchoMode.Password
        self.entry.setEchoMode(QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password)
        self._show_key.setText(tr(self._language, "keyboard_hide" if hidden else "keyboard_show"))

    def _show_page(self) -> None:
        """Show either the letters or the symbols in the key grid."""
        self._pages.setCurrentIndex(int(self._symbols))
        self._symbols_key.setText(tr(self._language, "keyboard_letters" if self._symbols else "keyboard_symbols"))

    def _on_page(self, index: int) -> bool:
        return (index >= LETTER_ROWS * ON_SCREEN_COLUMNS) is self._symbols

    def _rows(self) -> list[list[QWidget]]:
        """Return the focusable controls row by row, from the entry to the actions."""
        keys = [button for index, button in enumerate(self._keys) if self._on_page(index)]
        grid = [keys[start:start + ON_SCREEN_COLUMNS] for start in range(0, len(keys), ON_SCREEN_COLUMNS)]
        return [[self.entry], *grid, self._editing, self._actions]

    def _move_focus(self, current: QWidget, key: int) -> None:
        """Move to the neighbour, choosing the closest control when changing rows."""
        rows = self._rows()
        row = next(index for index, controls in enumerate(rows) if current in controls)
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            column = rows[row].index(current) + (1 if key == Qt.Key.Key_Right else -1)
            target = rows[row][max(0, min(len(rows[row]) - 1, column))]
        else:
            row = max(0, min(len(rows) - 1, row + (1 if key == Qt.Key.Key_Down else -1)))
            center = self._center(current)
            target = min(rows[row], key=lambda control: abs(self._center(control) - center))
        target.setFocus(Qt.FocusReason.OtherFocusReason)

    def _center(self, control: QWidget) -> int:
        return control.mapTo(self, control.rect().center()).x()

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        """Move focus predictably between the on-screen keys."""
        if event.type() != QEvent.Type.KeyPress or not isinstance(event, QKeyEvent):
            return super().eventFilter(watched, event)
        key = event.key()
        if watched is self.entry:
            if key == Qt.Key.Key_Down:
                self._move_focus(self.entry, key)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.accept()
                return True
            return super().eventFilter(watched, event)
        if not isinstance(watched, QPushButton):
            return super().eventFilter(watched, event)
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            watched.click()
        elif key == Qt.Key.Key_Backspace:
            self.entry.backspace()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move_focus(watched, key)
        elif event.text().isprintable() and event.text().strip():
            # A physical keyboard types into the entry wherever the focus is.
            self.entry.insert(event.text())
        else:
            return super().eventFilter(watched, event)
        return True
