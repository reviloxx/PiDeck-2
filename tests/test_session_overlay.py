"""Qt tests for the in-app session overlay."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from pideck.application.ports.display import DisplayMode, DisplayOutput
from pideck.application.ports.input import InputAction, InputEvent
from pideck.infrastructure.config.defaults import DEFAULT_THEME
from pideck.presentation.qt.session_overlay import (
    SessionOverlay,
    blur_pixmap,
    compose_backdrop,
    grab_is_useful,
)


class _FakeDisplay:
    """Deterministic display gateway for overlay refresh-rate tests."""

    def __init__(self, modes: tuple[DisplayMode, ...], current: DisplayMode | None = None) -> None:
        self.modes = modes
        self.current = current or modes[0]
        self.applied: list[str] = []

    def inspect(self) -> tuple[DisplayOutput, ...]:
        return (DisplayOutput("HDMI-1", self.current, self.modes),)

    def primary_name(self) -> str:
        return "HDMI-1"

    def set_refresh_rate(self, rate: str) -> DisplayMode:
        self.applied.append(rate)
        match = next(mode for mode in self.modes if mode.rate == rate)
        self.current = match
        return match


@pytest.fixture(scope="module")
def application() -> QApplication:
    """Create one offscreen Qt application for the module."""
    return QApplication.instance() or QApplication([])


def test_confirm_requests_return_to_pideck(application: QApplication) -> None:
    """Confirming the dialog stops the application via return_requested."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    returns: list[str] = []
    overlay.return_requested.connect(lambda: returns.append("return"))
    overlay.open_overlay()
    overlay.confirm_button.setFocus()
    overlay.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    assert returns == ["return"]
    assert not overlay.isVisible()


def test_cancel_button_dismisses(application: QApplication) -> None:
    """Cancel closes the overlay without return_requested."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    returns: list[str] = []
    dismissals: list[str] = []
    overlay.return_requested.connect(lambda: returns.append("return"))
    overlay.dismissed.connect(lambda: dismissals.append("dismissed"))
    overlay.open_overlay()
    overlay.cancel_button.click()
    assert returns == []
    assert dismissals == ["dismissed"]
    assert not overlay.isVisible()


def test_menu_dismisses_without_stopping_the_application(application: QApplication) -> None:
    """Exit / Guide toggles dismiss the overlay without return_requested."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    returns: list[str] = []
    dismissals: list[str] = []
    overlay.return_requested.connect(lambda: returns.append("return"))
    overlay.dismissed.connect(lambda: dismissals.append("dismissed"))
    overlay.open_overlay()
    overlay.handle_input(InputEvent(InputAction.MENU, "cec"))
    assert returns == []
    assert dismissals == ["dismissed"]
    assert not overlay.isVisible()


def test_back_dismisses_without_stopping_the_application(application: QApplication) -> None:
    """Return/Back dismisses the overlay without quitting the application."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    returns: list[str] = []
    dismissals: list[str] = []
    overlay.return_requested.connect(lambda: returns.append("return"))
    overlay.dismissed.connect(lambda: dismissals.append("dismissed"))
    overlay.open_overlay()
    overlay.handle_input(InputEvent(InputAction.BACK, "cec"))
    assert returns == []
    assert dismissals == ["dismissed"]
    assert not overlay.isVisible()


def test_confirm_button_requests_return(application: QApplication) -> None:
    """Clicking Return home stops the application via return_requested."""
    overlay = SessionOverlay(DEFAULT_THEME, "de")
    returns: list[str] = []
    overlay.return_requested.connect(lambda: returns.append("return"))
    overlay.open_overlay()
    overlay.confirm_button.click()
    assert returns == ["return"]
    assert not overlay.isVisible()


def test_overlay_shows_home_chrome_and_confirmation(application: QApplication) -> None:
    """The overlay mirrors the home header and asks to return home."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    overlay.open_overlay()
    assert overlay._heading.text() == "Return home?"
    assert overlay._message.objectName() == "settings_description"
    assert "home screen" in overlay._message.text()
    assert "?" not in overlay._message.text()
    assert overlay.confirm_button.text() == "Return home"
    assert overlay.cancel_button.text() == "Cancel"
    assert overlay._clock_label.text()
    overlay.hide()


def test_open_overlay_enters_fullscreen(application: QApplication) -> None:
    """The session overlay fills the screen like the launcher."""
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    overlay.open_overlay()
    application.processEvents()
    assert overlay.isFullScreen()
    assert overlay.geometry() == overlay.screen().geometry()
    assert overlay.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    overlay.dismiss()


def test_open_overlay_tolerates_empty_screen_grab(
    application: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unusable grabs fall back to a solid themed backdrop instead of crashing."""
    monkeypatch.setattr(
        "pideck.presentation.qt.session_overlay.capture_blurred_screen",
        lambda: QPixmap(),
    )
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    overlay.open_overlay()
    assert overlay.isVisible()
    assert not overlay._backdrop.isNull()
    assert not overlay._backdrop_label.pixmap().isNull()
    overlay.dismiss()


def test_blur_pixmap_returns_same_size(application: QApplication) -> None:
    """Blur preserves the source size for full-bleed painting."""
    source = _varied_pixmap()
    blurred = blur_pixmap(source, scale=2, radius=8)
    assert not blurred.isNull()
    assert blurred.size() == source.size()


def test_blur_pixmap_rejects_empty_source(application: QApplication) -> None:
    """An empty grab produces an empty blur result."""
    assert blur_pixmap(QPixmap()).isNull()


def test_grab_is_useful_rejects_flat_black(application: QApplication) -> None:
    """Solid black captures from uncomposited GL windows are rejected."""
    black = QPixmap(64, 48)
    black.fill(QColor("#000000"))
    assert grab_is_useful(black) is False
    assert grab_is_useful(_varied_pixmap()) is True


def test_compose_backdrop_always_opaque(application: QApplication) -> None:
    """The shown frame is always an opaque pixmap with the scrim applied."""
    frame = compose_backdrop(_varied_pixmap(), QColor("#112233"))
    assert not frame.isNull()
    empty = compose_backdrop(QPixmap(), QColor("#112233"))
    assert not empty.isNull()


def test_open_overlay_refreshes_backdrop_each_time(
    application: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each open captures a new backdrop instead of reusing the previous blur."""
    frames = [_varied_pixmap(QColor("#112233")), _varied_pixmap(QColor("#aabbcc"))]

    def capture() -> QPixmap:
        return frames.pop(0)

    monkeypatch.setattr(
        "pideck.presentation.qt.session_overlay.capture_blurred_screen", capture,
    )
    overlay = SessionOverlay(DEFAULT_THEME, "en")
    overlay.open_overlay()
    first = overlay._backdrop.cacheKey()
    overlay.dismiss()
    overlay.open_overlay()
    second = overlay._backdrop.cacheKey()
    assert first != second
    overlay.dismiss()


def test_refresh_dropdown_hidden_with_one_rate(application: QApplication) -> None:
    """A single rate at the current resolution keeps the dropdown hidden."""
    display = _FakeDisplay((DisplayMode("1920x1080", "60.00"),))
    overlay = SessionOverlay(DEFAULT_THEME, "en", display=display)
    overlay.open_overlay()
    assert overlay._refresh_row.isHidden()
    overlay.dismiss()


def test_refresh_dropdown_visible_with_multiple_rates(application: QApplication) -> None:
    """Multiple rates show the dropdown with the current value selected."""
    display = _FakeDisplay(
        (
            DisplayMode("1920x1080", "60.00"),
            DisplayMode("1920x1080", "50.00"),
            DisplayMode("1280x720", "60.00"),
        ),
    )
    overlay = SessionOverlay(DEFAULT_THEME, "en", display=display)
    overlay.open_overlay()
    assert overlay._refresh_row.isVisible()
    assert overlay.refresh_rate.currentData() == "60.00"
    assert overlay.refresh_rate.currentText() == "60.00 Hz"
    assert overlay.refresh_rate.count() == 2
    overlay.dismiss()


def test_refresh_dropdown_selection_applies_rate(application: QApplication) -> None:
    """Activate opens the popup; Down then Activate applies the next rate."""
    display = _FakeDisplay(
        (
            DisplayMode("1920x1080", "60.00"),
            DisplayMode("1920x1080", "50.00"),
            DisplayMode("1920x1080", "24.00"),
        ),
    )
    overlay = SessionOverlay(DEFAULT_THEME, "en", display=display)
    overlay.open_overlay()
    overlay.refresh_rate.setFocus(Qt.FocusReason.OtherFocusReason)
    overlay.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    assert overlay._popup is not None
    overlay.handle_input(InputEvent(InputAction.DOWN, "gamepad"))
    overlay.handle_input(InputEvent(InputAction.ACTIVATE, "gamepad"))
    assert display.applied[-1] == "50.00"
    assert overlay.refresh_rate.currentData() == "50.00"
    assert overlay._popup is None
    overlay.dismiss()


def test_down_from_confirm_focuses_refresh_dropdown(application: QApplication) -> None:
    """Down from Cancel/Confirm reaches the refresh dropdown when it is shown."""
    display = _FakeDisplay(
        (DisplayMode("1920x1080", "60.00"), DisplayMode("1920x1080", "50.00")),
    )
    overlay = SessionOverlay(DEFAULT_THEME, "en", display=display)
    overlay.open_overlay()
    overlay.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
    overlay.handle_input(InputEvent(InputAction.DOWN, "gamepad"))
    assert overlay.focusWidget() is overlay.refresh_rate
    overlay.handle_input(InputEvent(InputAction.UP, "gamepad"))
    assert overlay.focusWidget() is overlay.confirm_button
    overlay.dismiss()


def test_refresh_dropdown_disabled_when_not_editable(application: QApplication) -> None:
    """Kodi sessions show the rate control but block focus and apply."""
    display = _FakeDisplay(
        (DisplayMode("1920x1080", "60.00"), DisplayMode("1920x1080", "50.00")),
    )
    overlay = SessionOverlay(
        DEFAULT_THEME, "en", display=display, refresh_rate_editable=False,
    )
    overlay.open_overlay()
    assert overlay._refresh_row.isVisible()
    assert not overlay.refresh_rate.isEnabled()
    assert not overlay._refresh_label.isEnabled()
    overlay.confirm_button.setFocus(Qt.FocusReason.OtherFocusReason)
    overlay.handle_input(InputEvent(InputAction.DOWN, "gamepad"))
    assert overlay.focusWidget() is overlay.confirm_button
    overlay.refresh_rate.setCurrentIndex(1)
    overlay._apply_selected_rate()
    assert display.applied == []
    overlay.dismiss()


def _varied_pixmap(base: QColor | None = None) -> QPixmap:
    """Build a non-flat pixmap that passes the useful-grab check."""
    pixmap = QPixmap(64, 48)
    color = base or QColor("#336699")
    pixmap.fill(color)
    painter = __import__("PySide6.QtGui", fromlist=["QPainter"]).QPainter(pixmap)
    painter.fillRect(0, 0, 32, 48, QColor("#99ccff"))
    painter.end()
    return pixmap
