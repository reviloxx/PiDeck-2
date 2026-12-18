"""Fullscreen Qt launcher window: application tiles plus Settings and Shutdown."""

from collections.abc import Callable
import math
from pathlib import Path

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPoint,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QKeyEvent, QRegion
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QApplication,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from pideck.application.launcher import LauncherController, NavigationDirection
from pideck.application.ports.input import InputAction, InputEvent
from pideck.domain.configuration import Configuration
from pideck.domain.configuration import ApplicationDefinition, ApplicationProfile, PreferredInput
from pideck.domain.snowflakes import DEFAULT_SNOWFLAKES
from pideck.domain.theme import ThemeDefinition

from .actions_dialog import ProfileDialog
from .connected_inputs import ConnectedInputs, ConnectedInputsStrip
from .clock_label import ClockLabel
from .deferred import call_soon
from .localization import app_description, tr
from .power_dialog import ConfirmationDialog, PowerDialog
from .scaling import MAX_SCALE, current_scale, scaled, set_design_size, window_size
from .snowflakes import SnowflakeOverlay
from .spinner import BusySpinner
from .system_panel import PAGE_MARGINS
from .theme import FocusGlow, apply_theme, icon_for_path, symbol_pixmap, theme_font
from .wallpaper import WallpaperWidget

_TILE_ICON_SIZE = 88
_TILE_INPUT_ICON_SIZE = 30
_TILE_MARGIN = 22
# Clock, footer buttons and the spacing around the grid.
_HEADER_AND_FOOTER_HEIGHT = 200
_TILE_NAME_GROWTH = 4
_TILE_DESCRIPTION_SHRINK = 2
# Tiles shrink in these steps until every application fits on the screen.
_TILE_SHRINK_STEPS = (1.0, 0.9, 0.8, 0.7, 0.6)


class LauncherTile(QPushButton):
    """Focusable application tile that emits the configured app on activation."""

    activated = Signal(object)
    navigation_requested = Signal(object)
    focused = Signal()

    def __init__(
        self,
        application: ApplicationDefinition,
        theme: ThemeDefinition,
        asset_root: Path,
        input_icon: Path | None = None,
        parent: QWidget | None = None,
        language: str = "en",
        factor: float = 1.0,
    ) -> None:
        """Create one themed tile, scaled by ``factor`` from its 1080p design."""
        super().__init__(parent)
        self.application = application
        self._language = language if language in {"en", "de"} else "en"
        self._factor = factor
        self._text_color = theme.colors["text"]
        self._description_size = scaled(theme.fonts.body_size - _TILE_DESCRIPTION_SHRINK, factor)
        self._description_opacity_value = 0.0
        self.setObjectName("launcher_tile")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFixedSize(scaled(theme.tile.width, factor), scaled(theme.tile.height, factor))
        self.setText("")
        self.setAccessibleName(application.name)
        self._build_content(application, theme, asset_root, input_icon)
        self.clicked.connect(lambda: self.activated.emit(application))
        FocusGlow(self, theme, reduced_motion=True)
        self._setup_focus_animations(theme.animation.duration_ms)

    def _get_description_opacity(self) -> float:
        """Return the current description fade value for animation."""
        return self._description_opacity_value

    def _set_description_opacity(self, value: float) -> None:
        """Drive description visibility via text alpha (avoids nested graphics effects)."""
        self._description_opacity_value = max(0.0, min(1.0, float(value)))
        self._apply_description_opacity()

    description_opacity = Property(float, _get_description_opacity, _set_description_opacity)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Forward directional keys to the launcher's grid controller."""
        direction_by_key = {
            Qt.Key.Key_Left: NavigationDirection.LEFT,
            Qt.Key.Key_Right: NavigationDirection.RIGHT,
            Qt.Key.Key_Up: NavigationDirection.UP,
            Qt.Key.Key_Down: NavigationDirection.DOWN,
        }
        direction = direction_by_key.get(event.key())
        if direction is not None:
            self.navigation_requested.emit(direction)
            event.accept()
            return
        super().keyPressEvent(event)

    def _build_content(
        self,
        application: ApplicationDefinition,
        theme: ThemeDefinition,
        asset_root: Path,
        input_icon: Path | None,
    ) -> None:
        """Build the icon row with the name and description below it."""
        # Custom themes may use smaller tiles; text keeps its size and the icon gives way.
        margin = min(scaled(_TILE_MARGIN, self._factor), self.height() // 10)
        name_size = scaled(theme.fonts.body_size + _TILE_NAME_GROWTH, self._factor)
        name_font = theme_font(theme, name_size)
        name_font.setBold(True)
        name_metrics = QFontMetrics(name_font)
        # Two lines are always reserved, so names line up across tiles.
        description_height = 2 * QFontMetrics(theme_font(theme, self._description_size)).lineSpacing()
        free_height = self.height() - 2 * margin - name_metrics.height() - description_height
        content = QVBoxLayout(self)
        content.setContentsMargins(margin, margin, margin, margin)
        content.setSpacing(0)

        top = QHBoxLayout()
        application_icon = QLabel(self)
        application_icon.setObjectName("tile_icon")
        size = max(scaled(_TILE_INPUT_ICON_SIZE, self._factor), min(scaled(_TILE_ICON_SIZE, self._factor), free_height))
        application_icon.setFixedSize(size, size)
        application_icon.setPixmap(icon_for_path(_resolve_asset(application.icon, asset_root)).pixmap(size, size))
        top.addWidget(application_icon, 0, Qt.AlignmentFlag.AlignTop)
        top.addStretch(1)
        # The spinner takes the place of the input icon while the application starts.
        self._input_indicator = QLabel(self)
        self._input_indicator.setObjectName("tile_input")
        self._input_indicator.setAccessibleName(
            tr(self._language, _preferred_input_key(application.preferred_input))
        )
        size = scaled(_TILE_INPUT_ICON_SIZE, self._factor)
        if input_icon is not None:
            self._input_indicator.setPixmap(symbol_pixmap(input_icon, size, theme.colors["text"]))
        top.addWidget(self._input_indicator, 0, Qt.AlignmentFlag.AlignTop)
        # The spinner scales itself; tiles may additionally be shrunk to fit.
        self._spinner = BusySpinner(round(size / current_scale(self)), self)
        self._spinner.setObjectName("tile_spinner")
        self._spinner.set_color(theme.colors["primary"])
        self._spinner.set_running(False)
        top.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignTop)
        content.addLayout(top)
        content.addStretch(1)

        name = QLabel(
            name_metrics.elidedText(
                application.name, Qt.TextElideMode.ElideRight, self.width() - 2 * margin - 4,
            ),
            self,
        )
        name.setObjectName("tile_name")
        name.setStyleSheet(f"font-size: {name_size}px;")
        content.addWidget(name)

        description_text = app_description(self._language, application.identifier)
        self._has_description = bool(description_text)
        self._description_label = QLabel(description_text, self)
        self._description_label.setObjectName("tile_description")
        self._description_label.setWordWrap(True)
        self._description_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._description_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._description_label.setFixedHeight(description_height)
        self._apply_description_opacity()
        content.addWidget(self._description_label)

    def _apply_description_opacity(self) -> None:
        """Paint the description with the current fade alpha."""
        color = QColor(self._text_color)
        alpha = self._description_opacity_value if self._has_description else 0.0
        self._description_label.setStyleSheet(
            "QLabel#tile_description {"
            f" color: rgba({color.red()}, {color.green()}, {color.blue()}, {alpha:.3f});"
            f" font-size: {self._description_size}px;"
            "}"
        )

    def _setup_focus_animations(self, duration_ms: int) -> None:
        """Create an interruptible description fade for focus changes."""
        self._opacity_animation = QPropertyAnimation(self, b"description_opacity", self)
        self._opacity_animation.setDuration(duration_ms)
        self._opacity_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setProperty("description_fade_animation", self._opacity_animation)

    def _animate_focus(self, focused: bool) -> None:
        """Fade the short description in on focus; hide it immediately on leave."""
        self._opacity_animation.stop()
        if not focused:
            self.description_opacity = 0.0
            return
        target_opacity = 1.0 if self._has_description else 0.0
        self._opacity_animation.setStartValue(self.description_opacity)
        self._opacity_animation.setEndValue(target_opacity)
        if self.description_opacity == target_opacity:
            return
        self._opacity_animation.start()

    def set_language(self, language: str) -> None:
        """Refresh the localized description and input accessibility label."""
        self._language = language if language in {"en", "de"} else "en"
        description_text = app_description(self._language, self.application.identifier)
        self._has_description = bool(description_text)
        self._description_label.setText(description_text)
        self._input_indicator.setAccessibleName(
            tr(self._language, _preferred_input_key(self.application.preferred_input))
        )
        if not self._has_description:
            self.description_opacity = 0.0
        elif self.hasFocus():
            self.description_opacity = 1.0
        else:
            self._apply_description_opacity()

    def focusInEvent(self, event: object) -> None:
        """Report keyboard focus and fade the description in."""
        super().focusInEvent(event)
        self.focused.emit()
        self._animate_focus(True)

    def focusOutEvent(self, event: object) -> None:
        """Fade the description out after focus truly leaves."""
        super().focusOutEvent(event)
        call_soon(self, self._finish_focus_out)

    def _finish_focus_out(self) -> None:
        """Apply the unfocused fade only when this tile no longer has focus."""
        if self.hasFocus():
            return
        self._animate_focus(False)

    def set_running(self, running: bool) -> None:
        """Apply the theme's running state to this tile."""
        self.setProperty("running", running)
        self.style().unpolish(self)
        self.style().polish(self)

    def set_loading(self, loading: bool) -> None:
        """Show or hide the animated loading spinner on this tile."""
        self._input_indicator.setVisible(not loading)
        self._spinner.set_running(loading)


class LauncherAction(QPushButton):
    """Focusable footer action that participates in directional navigation."""

    navigation_requested = Signal(object)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Handle activation and forward directions to footer navigation."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
            return
        direction_by_key = {
            Qt.Key.Key_Left: NavigationDirection.LEFT,
            Qt.Key.Key_Right: NavigationDirection.RIGHT,
            Qt.Key.Key_Up: NavigationDirection.UP,
            Qt.Key.Key_Down: NavigationDirection.DOWN,
        }
        direction = direction_by_key.get(event.key())
        if direction is not None:
            self.navigation_requested.emit(direction)
            event.accept()
            return
        super().keyPressEvent(event)


class LauncherWindow(QMainWindow):
    """Present configurable application tiles with TV-friendly keyboard focus."""

    application_requested = Signal(object)
    session_started = Signal(object, object)
    session_finished = Signal(object, int)
    session_failed = Signal(object, str)
    session_visible = Signal(object)
    visibility_timed_out = Signal(object)
    settings_requested = Signal()
    shutdown_requested = Signal()

    def __init__(
        self,
        controller: LauncherController,
        theme: ThemeDefinition,
        asset_root: Path,
        language: str = "en",
        snowflakes: str = DEFAULT_SNOWFLAKES,
        parent: QWidget | None = None,
    ) -> None:
        """Build the launcher presentation around injected application state."""
        super().__init__(parent)
        self._controller = controller
        self._theme = theme
        self._asset_root = asset_root
        self._language = language if language in {"en", "de"} else "en"
        self._running_identifier: str | None = None
        self._loading_identifier: str | None = None
        self._has_been_shown = False
        self._tiles: list[LauncherTile] = []
        self._shape: tuple[int, float] = (1, 1.0)
        self._dialog: ConfirmationDialog | None = None
        self._fullscreen_timers: list[QTimer] = []
        self.setObjectName("launcher_window")
        self.setWindowTitle("PiDeck")
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._root = WallpaperWidget(self)
        self._root.setObjectName("launcher_root")
        # Let the window shrink below its current tiles; the resize then scales them.
        self._root.setMinimumSize(1, 1)
        self.setCentralWidget(self._root)
        self._root_layout = QVBoxLayout(self._root)
        self._root_layout.setContentsMargins(*PAGE_MARGINS)
        self._root_layout.setSpacing(12)
        self._snowflake_overlay = SnowflakeOverlay(self._root, covered=self._covered_area)
        self._snowflake_overlay.set_mode(snowflakes)
        self._snowflake_overlay.set_color(theme.colors["primary"])
        self._snowflake_overlay.lower()
        self._clock_timer = QTimer(self)
        self._clock_timer.timeout.connect(self._update_clock)
        self.session_started.connect(self._handle_session_started)
        self.session_finished.connect(self._handle_session_finished)
        self.session_failed.connect(self._handle_session_failed)
        self.session_visible.connect(self._handle_session_visible)
        self.visibility_timed_out.connect(self._handle_visibility_timeout)
        self._build_header()
        self._grid_container = QWidget(self._root)
        self._grid_layout = QGridLayout(self._grid_container)
        self._grid_layout.setContentsMargins(0, 12, 0, 12)
        self._grid_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._root_layout.addWidget(self._grid_container, stretch=1)
        self._build_footer()
        self._snowflake_overlay.setGeometry(self._root.rect())
        self._snowflake_overlay.lower()
        apply_theme(self, theme, asset_root=asset_root)
        self._rebuild_tiles()

    def show_launcher(self) -> None:
        """Show the launcher fullscreen and focus its first available tile."""
        if not self._has_been_shown:
            self._controller.reset_focus()
            self._has_been_shown = True
        self._apply_fullscreen_geometry()
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self._snowflake_overlay.setGeometry(self._root.rect())
        self._snowflake_overlay.set_launcher_visible(True)
        self._focus_current_tile()

    def schedule_fullscreen_reassert(self, delay_ms: int = 100) -> None:
        """Reassert fullscreen after cold-start window-manager mapping."""
        self._cancel_fullscreen_timers()
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._enforce_fullscreen)
        timer.start(delay_ms)
        self._fullscreen_timers.append(timer)

    def hideEvent(self, event: object) -> None:
        """Cancel pending restacks so a hidden launcher cannot reclaim focus."""
        self._cancel_fullscreen_timers()
        self._snowflake_overlay.set_launcher_visible(False)
        super().hideEvent(event)

    def showEvent(self, event: object) -> None:
        """Resume seasonal snow when the launcher becomes visible again."""
        super().showEvent(event)
        self._snowflake_overlay.setGeometry(self._root.rect())
        self._snowflake_overlay.set_launcher_visible(True)

    def resizeEvent(self, event: object) -> None:
        """Reflow tiles when the available screen geometry changes."""
        super().resizeEvent(event)
        self._snowflake_overlay.setGeometry(self._root.rect())
        if self._controller.state.applications and self._grid_shape() != self._shape:
            self._rebuild_tiles()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Translate arrow, activation, and escape keys into launcher intents."""
        direction_by_key = {
            Qt.Key.Key_Left: NavigationDirection.LEFT,
            Qt.Key.Key_Right: NavigationDirection.RIGHT,
            Qt.Key.Key_Up: NavigationDirection.UP,
            Qt.Key.Key_Down: NavigationDirection.DOWN,
        }
        direction = direction_by_key.get(event.key())
        if direction is not None:
            self._controller.move(direction)
            self._focus_current_tile()
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            application = self._controller.activate()
            if application is not None:
                self.application_requested.emit(application)
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape:
            # Back is a no-op on the home screen; shutting down needs confirmation.
            event.accept()
            return
        super().keyPressEvent(event)

    def handle_input(self, event: InputEvent) -> None:
        """Handle normalized gamepad and CEC actions on the launcher event loop."""
        if not event.pressed:
            return
        if self._dialog is not None:
            self._dialog.handle_input(event)
            return
        directions = {
            InputAction.LEFT: NavigationDirection.LEFT,
            InputAction.RIGHT: NavigationDirection.RIGHT,
            InputAction.UP: NavigationDirection.UP,
            InputAction.DOWN: NavigationDirection.DOWN,
        }
        direction = directions.get(event.action)
        if direction is not None:
            if self._settings_button.hasFocus():
                self._handle_action_navigation(self._settings_button, direction)
            elif self._shutdown_button.hasFocus():
                self._handle_action_navigation(self._shutdown_button, direction)
            else:
                self._handle_tile_navigation(direction)
        elif event.action is InputAction.ACTIVATE:
            if self._settings_button.hasFocus():
                self.settings_requested.emit()
            elif self._shutdown_button.hasFocus():
                self.request_shutdown()
            else:
                application = self._controller.activate()
                if application is not None:
                    self.application_requested.emit(application)

    def _covered_area(self) -> QRegion:
        """Return the area of tiles and footer buttons, including the glow around the focused one."""
        area = QRegion()
        for widget in (*self._tiles, self._settings_button, self._shutdown_button):
            if not widget.isVisible():
                continue
            rect = widget.rect()
            effect = widget.graphicsEffect()
            if effect is not None and effect.isEnabled():
                rect = effect.boundingRectFor(QRectF(rect)).toAlignedRect()
            area += rect.translated(widget.mapTo(self._root, QPoint(0, 0)))
        return area

    def _build_header(self) -> None:
        """Create the launcher title and optional clock."""
        header = QHBoxLayout()
        title = QLabel("PiDeck", self._root)
        title.setObjectName("launcher_title")
        header.addWidget(title, 0, Qt.AlignmentFlag.AlignTop)
        header.addStretch()
        self._clock = ClockLabel(self._language, self._root)
        header.addWidget(self._clock)
        self._root_layout.addLayout(header)
        self._update_clock()
        self._clock_timer.start(1000)

    def _update_clock(self) -> None:
        """Refresh the date and time using the local system timezone."""
        self._clock.refresh()
        self._snowflake_overlay.sync()

    def set_language(self, language: str) -> None:
        """Translate launcher controls and switch the clock date format."""
        self._language = language if language in {"en", "de"} else "en"
        self._settings_button.setText(tr(self._language, "settings"))
        self._shutdown_button.setText(tr(self._language, "turn_off"))
        self._connected_inputs.set_language(self._language)
        for tile in self._tiles:
            tile.set_language(self._language)
        self._clock.set_language(self._language)

    def _build_footer(self) -> None:
        """Create connected-input strip (left) and settings/shutdown (right)."""
        footer = QHBoxLayout()
        self._connected_inputs = ConnectedInputsStrip(self._theme, self._language, self._root)
        footer.addWidget(self._connected_inputs, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        footer.addStretch()
        settings = LauncherAction(tr(self._language, "settings"), self._root)
        settings.setObjectName("launcher_action")
        settings.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        FocusGlow(settings, self._theme, reduced_motion=True)
        settings.clicked.connect(self.settings_requested)
        settings.navigation_requested.connect(
            lambda direction: self._handle_action_navigation(settings, direction)
        )
        shutdown = LauncherAction(tr(self._language, "turn_off"), self._root)
        shutdown.setObjectName("launcher_action")
        shutdown.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        FocusGlow(shutdown, self._theme, reduced_motion=True)
        shutdown.clicked.connect(self.request_shutdown)
        shutdown.navigation_requested.connect(
            lambda direction: self._handle_action_navigation(shutdown, direction)
        )
        self._settings_button = settings
        self._shutdown_button = shutdown
        self._apply_footer_icons()
        footer.addWidget(settings)
        footer.addWidget(shutdown)
        self._root_layout.addLayout(footer)

    def set_connected_inputs(self, inputs: ConnectedInputs) -> None:
        """Refresh the footer strip of currently connected input sources."""
        self._connected_inputs.set_inputs(inputs)

    def _apply_footer_icons(self) -> None:
        """Draw footer icons in the text color, sized with the body text."""
        size = self._theme.fonts.body_size + 6
        for action, key in ((self._settings_button, "settings"), (self._shutdown_button, "power")):
            # Rendered at the largest scale; Qt reduces it to the icon size.
            pixmap = symbol_pixmap(self._theme.icons.get(key), round(size * MAX_SCALE), self._theme.colors["text"])
            action.setIcon(QIcon(pixmap))
            set_design_size(action, icon=size)

    def has_open_dialog(self) -> bool:
        """Return whether a launcher confirmation currently owns the input."""
        return self._dialog is not None

    def request_shutdown(self) -> None:
        """Ask for confirmation, then emit ``shutdown_requested``."""
        if self._dialog is not None:
            return
        dialog = PowerDialog("turn_off", self._theme, self._language, self)
        self._dialog = dialog

        def finish(result: int) -> None:
            self._dialog = None
            dialog.deleteLater()
            if result == QDialog.DialogCode.Accepted:
                self.shutdown_requested.emit()
            else:
                self.activateWindow()
                self._shutdown_button.setFocus(Qt.FocusReason.OtherFocusReason)

        dialog.finished.connect(finish)
        dialog.open()

    def _rebuild_tiles(self) -> None:
        """Rebuild the responsive grid while preserving the current selection."""
        # Hiding a focused tile passes focus to its neighbour; that must not change the selection.
        for tile in self._tiles:
            tile.blockSignals(True)
        while self._grid_layout.count():
            item = self._grid_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self._tiles.clear()
        applications = self._controller.state.applications
        if not applications:
            empty_state = QLabel(tr(self._language, "no_applications"), self._grid_container)
            empty_state.setObjectName("empty_state")
            empty_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._grid_layout.addWidget(empty_state, 0, 0)
            self._controller.set_columns(1)
            return
        self._shape = columns, factor = self._grid_shape()
        self._controller.set_columns(columns)
        gap = scaled(self._theme.tile.gap, factor)
        self._grid_layout.setHorizontalSpacing(gap)
        self._grid_layout.setVerticalSpacing(gap)
        for index, application in enumerate(applications):
            tile = LauncherTile(
                application,
                self._theme,
                self._asset_root,
                self._theme.icons.get(_preferred_input_icon_key(application.preferred_input)),
                self._grid_container,
                self._language,
                factor,
            )
            tile.set_running(application.identifier == self._running_identifier)
            tile.set_loading(application.identifier == self._loading_identifier)
            tile.activated.connect(self.application_requested)
            tile.navigation_requested.connect(self._handle_tile_navigation)
            tile.focused.connect(lambda tile_index=index: self._controller.select(tile_index))
            self._tiles.append(tile)
            self._grid_layout.addWidget(tile, index // columns, index % columns)
            # Show now; layouts otherwise show new children later, which blocks focusing them.
            tile.show()
        self._focus_current_tile()

    def _grid_shape(self) -> tuple[int, float]:
        """Return the columns and tile scale that show every application."""
        width, height = self._available_grid_size()
        scale = current_scale(self)
        tile, count = self._theme.tile, len(self._controller.state.applications)
        for step in _TILE_SHRINK_STEPS:
            factor = scale * step
            tile_width, tile_height, gap = (scaled(value, factor) for value in (tile.width, tile.height, tile.gap))
            columns = calculate_tile_columns(count, width, height, tile_width, tile_height, gap)
            fitting_rows = max(1, (height + gap) // (tile_height + gap))
            needed = max(columns, math.ceil(count / fitting_rows))
            if needed <= max(1, (width + gap) // (tile_width + gap)):
                return needed, factor
        return columns, factor

    def _available_grid_size(self) -> tuple[int, int]:
        """Return the grid area before or after the window is visible."""
        size = window_size(self)
        scale = current_scale(self)
        left, top, right, bottom = PAGE_MARGINS
        chrome = top + bottom + _HEADER_AND_FOOTER_HEIGHT
        return max(size.width() - scaled(left + right, scale), 1), max(size.height() - scaled(chrome, scale), 1)

    def _apply_fullscreen_geometry(self) -> None:
        """Size the launcher to the screen before asking the WM for fullscreen."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        self.setGeometry(screen.geometry())

    def _cancel_fullscreen_timers(self) -> None:
        """Stop any pending fullscreen reassert timers."""
        for timer in self._fullscreen_timers:
            timer.stop()
        self._fullscreen_timers.clear()

    def _enforce_fullscreen(self) -> None:
        """Reassert fullscreen after the window manager maps the launcher."""
        if not self.isVisible() or self._running_identifier is not None or self._dialog is not None:
            return
        self._apply_fullscreen_geometry()
        self.showFullScreen()
        self.raise_()
        self.activateWindow()
        self._focus_current_tile()

    def _focus_current_tile(self) -> None:
        """Focus the tile selected by the pure launcher controller."""
        if self._tiles:
            self._tiles[self._controller.state.focused_index].setFocus(Qt.FocusReason.OtherFocusReason)

    def _handle_tile_navigation(self, direction: NavigationDirection) -> None:
        """Move the controller and focus the resulting tile."""
        current_index = self._controller.state.focused_index
        columns = self._controller.state.columns
        if (
            direction is NavigationDirection.DOWN
            and current_index + columns >= len(self._controller.state.applications)
        ):
            self._settings_button.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self._controller.move(direction)
        self._focus_current_tile()

    def _handle_action_navigation(
        self,
        action: LauncherAction,
        direction: NavigationDirection,
    ) -> None:
        """Move between footer actions or return to the selected tile."""
        if action is self._settings_button and direction is NavigationDirection.RIGHT:
            self._shutdown_button.setFocus(Qt.FocusReason.OtherFocusReason)
        elif action is self._shutdown_button and direction is NavigationDirection.LEFT:
            self._settings_button.setFocus(Qt.FocusReason.OtherFocusReason)
        elif direction is NavigationDirection.UP:
            self._focus_current_tile()

    def apply_configuration(
        self,
        configuration: Configuration,
        theme: ThemeDefinition,
    ) -> None:
        """Apply saved settings and rebuild the launcher presentation."""
        self._controller.update_configuration(configuration)
        self._theme = theme
        self.set_language(configuration.settings.language)
        self._connected_inputs.set_theme(theme)
        self._apply_footer_icons()
        apply_theme(self, theme, asset_root=self._asset_root)
        self._snowflake_overlay.set_color(theme.colors["primary"])
        self._snowflake_overlay.set_mode(configuration.home.snowflakes)
        self._rebuild_tiles()

    def notify_session_started(
        self,
        application: ApplicationDefinition,
        profile: ApplicationProfile | None,
    ) -> None:
        """Publish a process-start event safely from any supervisor thread."""
        self.session_started.emit(application, profile)

    def notify_session_finished(self, application: ApplicationDefinition, return_code: int) -> None:
        """Publish a process-exit event safely from any supervisor thread."""
        self.session_finished.emit(application, return_code)

    def notify_session_failed(self, application: ApplicationDefinition, message: str) -> None:
        """Publish a process-error event safely from any supervisor thread."""
        self.session_failed.emit(application, message)

    def show_power_error(self, message: str) -> None:
        """Keep the launcher usable and show why hibernate/power-off failed."""
        self.show_launcher()
        self._show_message(
            tr(self._language, "turn_off"),
            tr(self._language, "turn_off_failed", message=message),
            lambda: self._shutdown_button.setFocus(Qt.FocusReason.OtherFocusReason),
        )

    def _show_message(self, title: str, message: str, restore_focus: Callable[[], None]) -> None:
        """Explain a failure in a dialog that only offers the way back."""
        if self._dialog is not None:
            return
        dialog = ConfirmationDialog(title, message, None, tr(self._language, "back"), self._theme, self)
        self._dialog = dialog

        def finish(_result: int) -> None:
            self._dialog = None
            dialog.deleteLater()
            self.activateWindow()
            restore_focus()

        dialog.finished.connect(finish)
        dialog.open()

    def notify_session_visible(self, application: ApplicationDefinition) -> None:
        """Publish external application-window readiness safely to Qt."""
        self.session_visible.emit(application)

    def notify_visibility_timeout(self, application: ApplicationDefinition) -> None:
        """Publish a readiness timeout (legacy path; prefer session visible)."""
        self.visibility_timed_out.emit(application)

    def set_running_application(self, identifier: str | None) -> None:
        """Mark one tile as running or clear the running tile state."""
        self._running_identifier = identifier
        for tile in self._tiles:
            tile.set_running(tile.application.identifier == identifier)

    def set_loading_application(self, identifier: str | None) -> None:
        """Mark one tile as waiting for its external window."""
        self._loading_identifier = identifier
        for tile in self._tiles:
            tile.set_loading(tile.application.identifier == identifier)

    def choose_profile(
        self,
        profiles: tuple[ApplicationProfile, ...],
    ) -> ApplicationProfile | None:
        """Ask the user to choose an application profile."""
        if not profiles:
            return None
        dialog = ProfileDialog(
            tr(self._language, "choose_profile"), profiles, self._theme, self._language, self,
        )
        self._dialog = dialog
        try:
            dialog.exec()
            return dialog.selected
        finally:
            self._dialog = None
            dialog.deleteLater()

    def confirm_application_replacement(self, application: ApplicationDefinition) -> bool:
        """Ask whether the running application should be stopped."""
        dialog = ConfirmationDialog(
            tr(self._language, "replacement_title"),
            tr(self._language, "replacement_message", name=application.name),
            tr(self._language, "continue"),
            tr(self._language, "cancel"),
            self._theme,
            self,
        )
        self._dialog = dialog
        try:
            return dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._dialog = None
            dialog.deleteLater()

    def _handle_session_started(
        self,
        application: ApplicationDefinition,
        profile: ApplicationProfile | None,
    ) -> None:
        """Keep the launcher raised and show a spinner until the app is visible."""
        del profile
        self.set_loading_application(application.identifier)
        self.set_running_application(None)
        self.show_launcher()

    def _handle_session_visible(self, application: ApplicationDefinition) -> None:
        """Hide the launcher only after the external application window is visible."""
        self.set_loading_application(None)
        self.set_running_application(application.identifier)
        self.hide()

    def _handle_visibility_timeout(self, application: ApplicationDefinition) -> None:
        """Get out of the way when readiness is unverified but the app may be usable."""
        self.set_loading_application(None)
        self.set_running_application(application.identifier)
        self.hide()

    def _handle_session_finished(self, application: ApplicationDefinition, return_code: int) -> None:
        """Restore the launcher after an application exits."""
        del return_code
        self.set_running_application(None)
        self.set_loading_application(None)
        self.show_launcher()

    def _handle_session_failed(self, application: ApplicationDefinition, message: str) -> None:
        """Keep the launcher visible after a launch failure and explain it."""
        self.set_running_application(None)
        self.set_loading_application(None)
        self.show_launcher()
        self._show_message(
            application.name,
            tr(self._language, "could_not_start", name=application.name, message=message),
            self._focus_current_tile,
        )


def _preferred_input_icon_key(preferred_input: PreferredInput) -> str:
    """Return the configured theme icon key for an input source."""
    return {
        PreferredInput.CEC: "input_cec",
        PreferredInput.GAMEPAD: "input_gamepad",
        PreferredInput.KEYBOARD: "input_keyboard",
        PreferredInput.MOUSE: "input_mouse",
    }[preferred_input]


def _preferred_input_key(preferred_input: PreferredInput) -> str:
    """Return the localization key describing the input indicator icon."""
    return {
        PreferredInput.CEC: "input_hint_cec",
        PreferredInput.GAMEPAD: "input_hint_gamepad",
        PreferredInput.KEYBOARD: "input_hint_keyboard",
        PreferredInput.MOUSE: "input_hint_mouse",
    }[preferred_input]


def calculate_tile_columns(
    application_count: int,
    available_width: int,
    available_height: int,
    tile_width: int,
    tile_height: int,
    gap: int,
) -> int:
    """Choose a compact grid shape that respects screen width and height."""
    if application_count <= 0:
        return 1
    max_columns = max(1, (available_width + gap) // (tile_width + gap))
    aspect_adjustment = (available_width * tile_height) / max(
        available_height * tile_width,
        1,
    )
    ideal_columns = max(1, math.ceil(math.sqrt(application_count * aspect_adjustment)))
    return min(application_count, max_columns, ideal_columns)


def _resolve_asset(path: Path | None, asset_root: Path) -> Path | None:
    """Resolve a relative application icon below the configured asset root."""
    if path is None:
        return None
    return path if path.is_absolute() else asset_root / path
