"""Shared frame for fullscreen system-settings windows and confirmations.

Display, Audio, Network and Bluetooth use ``build_system_window`` so every
window has the same panel size, heading, description, status line and footer
(secondary actions followed by Back on the right).
"""

from dataclasses import dataclass

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from .scaling import adopt_scale, current_scale, scaled, set_design_size

SYSTEM_PANEL_MAX_HEIGHT = 800
# Insets shared by every fullscreen page and the cards on it.
PAGE_MARGINS = (56, 44, 56, 44)
CARD_MARGINS = (40, 36, 40, 36)
CARD_SPACING = 16
# Padding plus border of ``QListWidget::item`` in the stylesheet.
_LIST_ITEM_INSET = 14


def create_system_panel(
    parent: QWidget, *, max_width: int = 1056, max_height: int | None = None, fit_content: bool = False,
) -> QVBoxLayout:
    """Create a centered panel constrained to the available space.

    With ``fit_content`` the panel is only as tall as its content, for menus and confirmations.
    """
    root = QHBoxLayout(parent)
    root.setContentsMargins(*PAGE_MARGINS)
    panel = QFrame(parent)
    panel.setObjectName("system_settings_panel")
    if max_height is None:
        set_design_size(panel, max_width=max_width)
    else:
        set_design_size(panel, max_width=max_width, max_height=max_height)
    panel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    if fit_content:
        root.addWidget(panel, 0, Qt.AlignmentFlag.AlignVCenter)
    else:
        root.addWidget(panel)
    layout = QVBoxLayout(panel)
    layout.setContentsMargins(*CARD_MARGINS)
    layout.setSpacing(CARD_SPACING)
    return layout


@dataclass(frozen=True)
class SystemWindowLayout:
    """Widgets and layouts shared by every system-settings window."""

    content: QVBoxLayout
    status: QLabel
    footer: QHBoxLayout


def build_system_window(parent: QWidget, title: str, description: str) -> SystemWindowLayout:
    """Build the common heading, description, status, content and footer areas."""
    layout = create_system_panel(parent, max_height=SYSTEM_PANEL_MAX_HEIGHT)
    heading = QLabel(title, parent)
    heading.setObjectName("settings_heading")
    layout.addWidget(heading)
    description_label = QLabel(description, parent)
    description_label.setObjectName("settings_description")
    description_label.setWordWrap(True)
    description_label.setVisible(bool(description))
    layout.addWidget(description_label)
    status = QLabel("", parent)
    status.setObjectName("system_status")
    status.setWordWrap(True)
    status.hide()
    layout.addWidget(status)
    content = QVBoxLayout()
    content.setSpacing(CARD_SPACING)
    layout.addLayout(content, stretch=1)
    footer = QHBoxLayout()
    footer.addStretch()
    layout.addLayout(footer)
    return SystemWindowLayout(content, status, footer)


def add_action_button(parent: QWidget, layout: QHBoxLayout, text: str, *, back: bool = False) -> QPushButton:
    """Add a focusable themed action; Back uses the distinct Back style."""
    button = QPushButton(text, parent)
    button.setObjectName("settings_back" if back else "settings_footer")
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    layout.addWidget(button)
    return button


def set_row_widget(rows: QListWidget, item: QListWidgetItem, row: QWidget) -> None:
    """Show ``row`` in a list item that leaves room for the styled item insets."""
    adopt_scale(row)
    size = row.sizeHint()
    inset = scaled(_LIST_ITEM_INSET, current_scale(rows))
    item.setSizeHint(QSize(size.width(), size.height() + 2 * inset))
    rows.setItemWidget(item, row)


def set_status(label: QLabel, text: str, *, error: bool = False) -> None:
    """Show a status line, colored as an error when ``error`` is set, or hide it."""
    label.setText(text)
    label.setProperty("error", error)
    label.style().unpolish(label)
    label.style().polish(label)
    label.setVisible(bool(text))
