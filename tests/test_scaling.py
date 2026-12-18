"""Tests for scaling the 1080p design to other screens."""

from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from pideck.application.launcher import LauncherController
from pideck.infrastructure.config.defaults import DEFAULT_THEME
from pideck.infrastructure.config.parser import YamlConfigurationParser
from pideck.presentation.qt.launcher_window import LauncherWindow
from pideck.presentation.qt.scaling import adopt_scale, scale_for_size, scale_stylesheet, scale_tree, set_design_size
from pideck.presentation.qt.wireless_key_dialog import WirelessKeyDialog
from tests.test_configuration import configuration_document


@pytest.mark.parametrize(("size", "factor"), [
    ((800, 600), 0.667), ((1280, 720), 0.667), ((1920, 1080), 1.0),
    ((2560, 1440), 1.333), ((3840, 2160), 2.0), ((7680, 4320), 2.0),
])
def test_factor_follows_the_window_within_readable_limits(size: tuple[int, int], factor: float) -> None:
    """Small windows stay readable and large ones do not grow without limit."""
    assert scale_for_size(QSize(*size)) == factor


def test_stylesheet_keeps_thin_lines_whole() -> None:
    """Borders never vanish and grow only in whole steps."""
    sheet = "border: 2px; padding: 10px; margin: -7px 0;"
    assert scale_stylesheet(sheet, 1.333) == "border: 2px; padding: 13px; margin: -9px 0;"
    assert scale_stylesheet(sheet, 2.0) == "border: 4px; padding: 20px; margin: -14px 0;"


def test_repeated_scaling_returns_to_the_design() -> None:
    """Switching the TV on and off must not accumulate rounding or factors."""
    root = QWidget()
    outer = QVBoxLayout(root)
    outer.setContentsMargins(40, 36, 40, 36)
    outer.setSpacing(16)
    inherited = QHBoxLayout()
    outer.addLayout(inherited)
    box = QLabel(root)
    set_design_size(box, width=330)
    for factor in (2.0, 0.667, 1.333, 2.0):
        scale_tree(root, factor)
    assert (outer.spacing(), inherited.spacing(), box.minimumWidth()) == (32, 32, 660)
    late = QWidget(root)
    late_layout = QVBoxLayout(late)
    late_layout.setSpacing(10)
    adopt_scale(late)
    assert late_layout.spacing() == 20
    outer.setSpacing(10)
    scale_tree(root, 1.0)
    assert (outer.spacing(), late_layout.spacing(), box.minimumWidth()) == (10, 10, 330)


def _launcher(count: int) -> LauncherWindow:
    document = configuration_document()
    document["applications"] = [
        {"id": f"app{index}", "name": f"App {index}", "executable": "true"} for index in range(count)
    ]
    document["home"]["visible_applications"] = []
    theme = replace(DEFAULT_THEME, tile=replace(DEFAULT_THEME.tile, width=400, height=225, gap=32))
    return LauncherWindow(LauncherController(YamlConfigurationParser().parse(document)), theme, Path.cwd())


@pytest.mark.parametrize("count", [1, 6, 12, 16, 24])
@pytest.mark.parametrize("size", [(1024, 768), (1280, 720), (1920, 1080), (3840, 2160)])
def test_every_tile_stays_on_screen(size: tuple[int, int], count: int) -> None:
    """Tiles shrink instead of leaving the screen or covering the footer."""
    window = _launcher(count)
    window.resize(*size)
    window.show()
    QApplication.processEvents()
    assert window.size() == QSize(*size)
    for tile in window._tiles:
        area = tile.rect().translated(tile.mapTo(window, tile.rect().topLeft()))
        assert window.rect().contains(area)
        assert area.bottom() < window._settings_button.geometry().top()
    window.close()


def test_resize_keeps_the_selected_tile() -> None:
    """The Pi starts at a fallback size and grows when the TV is switched on."""
    window = _launcher(6)
    window.resize(1024, 768)
    window.show()
    window._controller.select(4)
    window._focus_current_tile()
    window.resize(1920, 1080)
    assert window._controller.state.focused_index == 4
    assert window._tiles[4].width() == 400
    window.close()


def test_key_entry_pages_and_visibility() -> None:
    """Symbols, shift and the clear-text toggle work from the on-screen keys."""
    parent = QWidget()
    dialog = WirelessKeyDialog(DEFAULT_THEME, "en", parent)
    dialog.show()
    ampersand = dialog._characters.index("&")
    assert not dialog._keys[ampersand].isVisible()
    dialog._symbols_key.click()
    assert dialog._keys[ampersand].isVisible() and not dialog._keys[0].isVisible()
    dialog._keys[ampersand].click()
    assert dialog.entry.text() == "&"
    dialog._show_key.click()
    assert dialog.entry.displayText() == "&"
    dialog.close()


@pytest.mark.parametrize("size", [(1280, 720), (1920, 1080), (3840, 2160)])
def test_loading_spinner_matches_the_icon_it_replaces(size: tuple[int, int]) -> None:
    """The spinner is scaled once, like the input icon in the same corner."""
    QApplication.instance() or QApplication([])
    window = _launcher(6)
    window.resize(*size)
    window.show()
    tile = window._tiles[0]
    icon = round(tile.width() * 30 / 400)
    assert abs(tile._spinner.width() - icon) <= 2
    window.close()
