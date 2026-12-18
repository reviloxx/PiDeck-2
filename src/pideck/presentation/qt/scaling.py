"""Scale the interface from its 1920x1080 design to the actual screen.

All sizes in the presentation code and stylesheet are written for 1080p.
``apply_theme`` derives one factor from the window and applies it to the
stylesheet, layouts and fixed widget sizes, so a 4K television shows the same
picture as a 1080p one instead of everything at half size.

Widgets with painted content or pixmaps implement ``set_scale(factor)``.
"""

from collections.abc import Sequence
import re

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QBoxLayout, QGridLayout, QLayout, QWidget

DESIGN_WIDTH = 1920
DESIGN_HEIGHT = 1080
MIN_SCALE = 2 / 3
MAX_SCALE = 2.0

_SCALE = "pideck_scale"
_SIZE = "pideck_design_size"
_LAYOUT_DESIGN = "pideck_design_layout"
_LAYOUT_APPLIED = "pideck_applied_layout"
_SPACING = 4
_UNLIMITED = 16_777_215
_PIXELS = re.compile(r"(-?\d+)px")


def scale_for_size(size: QSize) -> float:
    """Return the factor for a window size, limited to a readable range."""
    factor = min(size.width() / DESIGN_WIDTH, size.height() / DESIGN_HEIGHT)
    return round(max(MIN_SCALE, min(MAX_SCALE, factor)), 3)


def window_size(widget: QWidget) -> QSize:
    """Return the size of the window of ``widget``, or of its screen before it has one."""
    window = widget.window()
    if window.isVisible() or window.testAttribute(Qt.WidgetAttribute.WA_Resized):
        return window.size()
    screen = window.screen() or QApplication.primaryScreen()
    return screen.size() if screen is not None else QSize(DESIGN_WIDTH, DESIGN_HEIGHT)


def window_scale(widget: QWidget) -> float:
    """Return the factor for the window of ``widget``."""
    return scale_for_size(window_size(widget))


def current_scale(widget: QWidget) -> float:
    """Return the factor last applied to ``widget`` or the closest styled ancestor."""
    ancestor: QWidget | None = widget
    while ancestor is not None:
        factor = ancestor.property(_SCALE)
        if factor is not None:
            return float(factor)
        ancestor = ancestor.parentWidget()
    return window_scale(widget)


def scaled(value: int, factor: float) -> int:
    """Scale a design length; borders and other 1-2 px lines only grow in whole steps."""
    if abs(value) <= 2:
        return value * max(1, int(factor))
    return round(value * factor)


def scale_stylesheet(stylesheet: str, factor: float) -> str:
    """Scale every pixel length in a stylesheet."""
    return _PIXELS.sub(lambda match: f"{scaled(int(match.group(1)), factor)}px", stylesheet)


def set_design_size(
    widget: QWidget,
    *,
    width: int | None = None,
    height: int | None = None,
    min_width: int = 0,
    min_height: int = 0,
    max_width: int = _UNLIMITED,
    max_height: int = _UNLIMITED,
    icon: int = 0,
) -> None:
    """Constrain ``widget`` in 1080p pixels; ``width`` and ``height`` fix a dimension."""
    if width is not None:
        min_width = max_width = width
    if height is not None:
        min_height = max_height = height
    widget.setProperty(_SIZE, [min_width, min_height, max_width, max_height, icon])
    _apply_design_size(widget, current_scale(widget))


def scale_tree(root: QWidget, factor: float) -> None:
    """Scale layouts, fixed sizes and painted widgets of ``root``; safe to repeat."""
    root.setProperty(_SCALE, factor)
    layouts = [layout for layout in root.findChildren(QLayout) if isinstance(layout, (QBoxLayout, QGridLayout))]
    # Read every design value before changing one: unset spacings are inherited from the parent layout.
    designs = [_layout_design(layout) for layout in layouts]
    for layout, design in zip(layouts, designs, strict=True):
        _apply_layout(layout, design, factor)
    for widget in (root, *root.findChildren(QWidget)):
        if widget.property(_SCALE) is not None:
            widget.setProperty(_SCALE, factor)
        _apply_design_size(widget, factor)
        set_scale = getattr(widget, "set_scale", None)
        if set_scale is not None:
            set_scale(factor)


def adopt_scale(widget: QWidget) -> None:
    """Scale content that was created after its window was themed."""
    scale_tree(widget, current_scale(widget))


def _layout_values(layout: QBoxLayout | QGridLayout) -> list[int]:
    margins = layout.contentsMargins()
    if isinstance(layout, QGridLayout):
        spacing = [layout.horizontalSpacing(), layout.verticalSpacing()]
    else:
        spacing = [layout.spacing(), layout.spacing()]
    return [margins.left(), margins.top(), margins.right(), margins.bottom(), *spacing]


def _layout_design(layout: QBoxLayout | QGridLayout) -> list[int]:
    """Return the 1080p values; a value changed since the last scaling is a new design value."""
    current = _layout_values(layout)
    applied, design = layout.property(_LAYOUT_APPLIED), layout.property(_LAYOUT_DESIGN)
    if applied is not None and design is not None:
        return _merge(current, applied, design)
    parent = layout.parent()
    if isinstance(parent, (QBoxLayout, QGridLayout)):
        applied, design = parent.property(_LAYOUT_APPLIED), parent.property(_LAYOUT_DESIGN)
        if applied is not None and design is not None:
            return current[:_SPACING] + _merge(current[_SPACING:], applied[_SPACING:], design[_SPACING:])
    return current


def _merge(current: Sequence[int], applied: Sequence[int], design: Sequence[int]) -> list[int]:
    return [
        original if value == last else value
        for value, last, original in zip(current, applied, design, strict=True)
    ]


def _apply_layout(layout: QBoxLayout | QGridLayout, design: list[int], factor: float) -> None:
    left, top, right, bottom, horizontal, vertical = (scaled(value, factor) for value in design)
    layout.setContentsMargins(left, top, right, bottom)
    if isinstance(layout, QGridLayout):
        layout.setHorizontalSpacing(horizontal)
        layout.setVerticalSpacing(vertical)
    else:
        layout.setSpacing(horizontal)
    layout.setProperty(_LAYOUT_DESIGN, design)
    layout.setProperty(_LAYOUT_APPLIED, _layout_values(layout))


def _apply_design_size(widget: QWidget, factor: float) -> None:
    size = widget.property(_SIZE)
    if size is None:
        return
    min_width, min_height, max_width, max_height, icon = size
    widget.setMinimumSize(scaled(min_width, factor), scaled(min_height, factor))
    widget.setMaximumSize(
        max_width if max_width >= _UNLIMITED else scaled(max_width, factor),
        max_height if max_height >= _UNLIMITED else scaled(max_height, factor),
    )
    if icon and isinstance(widget, QAbstractButton):
        widget.setIconSize(QSize(scaled(icon, factor), scaled(icon, factor)))
