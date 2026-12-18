"""Readable secondary text on the focused row.

Muted text falls below a 4.5:1 contrast on the focus tint of most themes. Qt
style sheets do not re-evaluate children when their parent gains focus, so
rows switch a property instead.
"""

from PySide6.QtWidgets import QLabel, QWidget

_HINTS = {"settings_hint", "update_status"}


def highlight_hints(row: QWidget, highlighted: bool) -> None:
    """Use the normal text color for the hints in ``row`` while it has focus."""
    for label in row.findChildren(QLabel):
        if label.objectName() in _HINTS:
            label.setProperty("highlighted", highlighted)
            label.style().unpolish(label)
            label.style().polish(label)
