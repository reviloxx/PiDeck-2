"""Current time with the date below it, shared by the home screen and the overlay."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from .localization import clock_text, date_text


class ClockLabel(QWidget):
    """Right-aligned time and date in the local timezone."""

    def __init__(self, language: str, parent: QWidget | None = None) -> None:
        """Show the current time; call ``refresh`` once a second."""
        super().__init__(parent)
        self._language = language
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.time = QLabel(self)
        self.time.setObjectName("launcher_clock")
        self.date = QLabel(self)
        self.date.setObjectName("launcher_date")
        for label in (self.time, self.date):
            label.setAlignment(Qt.AlignmentFlag.AlignRight)
            layout.addWidget(label)
        self.refresh()

    def set_language(self, language: str) -> None:
        """Switch the date format."""
        self._language = language
        self.refresh()

    def refresh(self) -> None:
        """Show the current time and date."""
        self.time.setText(clock_text())
        self.date.setText(date_text(self._language))
