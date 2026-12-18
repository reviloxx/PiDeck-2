"""Fullscreen, controller-friendly settings surface with a category rail."""

from pathlib import Path
from typing import TypeVar

from PySide6.QtCore import QEvent, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QFocusEvent, QHideEvent, QKeyEvent, QMouseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QComboBox,
    QDialog,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from pideck.application.settings import SettingsUpdate
from pideck.application.app_management import CatalogItemStatus
from pideck.application.pideck_updates import PiDeckUpdateInfo, PiDeckUpdateStatus
from pideck.application.ports.input import InputAction, InputEvent
from pideck.application.ports.installation import InstallProgress
from pideck.application.updates import ApplicationUpdateService
from pideck.domain.backgrounds import BACKGROUND_STYLE_IDS
from pideck.domain.configuration import Configuration
from pideck.domain.snowflakes import SNOWFLAKES_MODES
from pideck.domain.input_settings import CecSettings
from pideck.domain.keyboard_layout import KeyboardLayout
from pideck.domain.theme import ThemeDefinition

from .deferred import call_soon
from .fullscreen import cancel_fullscreen_reassert, present_fullscreen
from .theme import SettingsComboBox, apply_theme, configure_combo_box
from .wallpaper import WallpaperWidget
from .hint_highlight import highlight_hints
from .localization import tr
from .scaling import current_scale, scaled, set_design_size
from .applications_page import ApplicationsPage
from .release_notes_view import ReleaseNotesView
from .update_rows import PasswordPrompt, PiDeckUpdateRow, UpdateRow

__all__ = ["PasswordPrompt", "PiDeckUpdateRow", "SettingsWindow", "UpdateRow"]
from .power_dialog import ConfirmationDialog, PowerDialog
from .system_panel import CARD_MARGINS, PAGE_MARGINS
from .toggle_switch import ToggleSwitch

_ControlT = TypeVar("_ControlT", bound=QWidget)

# Below this design width the controls move under their description.
_COMPACT_WIDTH = 1500
# Keep focused settings rows fully inside the scroll viewport on a TV.
_SETTINGS_SCROLL_Y_MARGIN = 90


class SettingsRow(QFrame):
    """Focusable settings row that exposes console-style directional input."""

    navigation_requested = Signal(object)
    activation_requested = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Route directional keys without moving focus into child controls."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activation_requested.emit()
            event.accept()
            return
        direction_by_key = {
            Qt.Key.Key_Left: Qt.Key.Key_Left,
            Qt.Key.Key_Right: Qt.Key.Key_Right,
            Qt.Key.Key_Up: Qt.Key.Key_Up,
            Qt.Key.Key_Down: Qt.Key.Key_Down,
        }
        key = direction_by_key.get(event.key())
        if key in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        ):
            self.navigation_requested.emit(key)
            event.accept()
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:
        """Raise the contrast of the description on the highlighted row."""
        super().focusInEvent(event)
        highlight_hints(self, True)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        """Return the description to its muted color."""
        super().focusOutEvent(event)
        highlight_hints(self, False)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Focus the complete row when it is clicked."""
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(event)


class ActionSettingsRow(SettingsRow):
    """Activate a complete settings row when clicked with the primary mouse button."""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Focus the row and capture a primary-button press."""
        if event.button() == Qt.MouseButton.LeftButton:
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Activate only when the primary button is released inside the row."""
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activation_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class SettingsWindow(QDialog):
    """Edit launcher settings in a fullscreen, controller-friendly menu."""

    settings_submitted = Signal(object)
    settings_changed = Signal(object)
    pideck_update_requested = Signal()
    pideck_check_requested = Signal()
    pideck_rollback_requested = Signal()
    network_requested = Signal()
    audio_requested = Signal()
    drives_requested = Signal()
    display_requested = Signal()
    timezone_requested = Signal()
    bluetooth_requested = Signal()
    system_info_requested = Signal()
    remote_support_requested = Signal()
    power_requested = Signal(str)
    application_install_requested = Signal(str)
    application_remove_requested = Signal(str)
    application_order_requested = Signal(tuple)
    input_settings_changed = Signal(object)
    keyboard_layout_changed = Signal(object)
    beta_updates_changed = Signal(bool)
    cec_connection_requested = Signal(bool)
    cec_debug_requested = Signal()

    def __init__(
        self,
        configuration: Configuration,
        theme: ThemeDefinition,
        asset_root: Path,
        parent: QWidget | None = None,
        update_service: ApplicationUpdateService | None = None,
        pideck_update_info: PiDeckUpdateInfo | None = None,
        network_enabled: bool = False,
        system_enabled: bool = False,
        build_date: str | None = None,
        catalog_statuses: tuple[CatalogItemStatus, ...] | None = None,
        input_settings: CecSettings | None = None,
        keyboard_layout: KeyboardLayout | None = None,
        beta_updates: bool = False,
    ) -> None:
        """Build the settings menu from the current validated configuration."""
        super().__init__(parent)
        self._keyboard_layout = keyboard_layout
        self._beta_updates = bool(beta_updates)
        self._configuration = configuration
        self._catalog_statuses = catalog_statuses
        self._theme = theme
        self._language = configuration.settings.language
        self._asset_root = asset_root
        self._update_service = update_service
        self._pideck_info = pideck_update_info
        self._build_date = build_date
        self._network_enabled = network_enabled
        self._pideck_page = 2 if pideck_update_info is not None else None
        self._network_page = (
            2 + int(self._pideck_page is not None)
            if network_enabled and not system_enabled else None
        )
        self._system_page = (
            2 + int(self._pideck_page is not None) + int(self._network_page is not None) if system_enabled else None
        )
        self._input_settings = input_settings
        self._input_page = (
            2 + int(self._pideck_page is not None) + int(self._network_page is not None)
            + int(self._system_page is not None)
            if input_settings is not None else None
        )
        self._pideck_row: PiDeckUpdateRow | None = None
        self._power_dialog: ConfirmationDialog | None = None
        self._nav_buttons: list[QPushButton] = []
        self._page_controls: dict[int, list[QWidget]] = {}
        self._appearance_row_layouts: list[QBoxLayout] = []
        self._prior_focus: QWidget | None = None
        self._current_page = 0
        self.setWindowTitle(tr(self._language, "settings"))
        self.setObjectName("settings_window")
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self._build_ui()
        apply_theme(self, theme, asset_root=asset_root)
        self._theme_combo.currentIndexChanged.connect(self._emit_current_settings)
        self._background_combo.currentIndexChanged.connect(self._emit_current_settings)
        self._snowflakes_combo.currentIndexChanged.connect(self._emit_current_settings)
        self._language_combo.currentIndexChanged.connect(self._handle_language_changed)
        self._select_page(0, focus_first=False)
        self.apply_language(self._language)
        self._nav_buttons[0].setFocus(Qt.FocusReason.OtherFocusReason)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Stack appearance controls when the available content width is narrow."""
        super().resizeEvent(event)
        direction = (
            QBoxLayout.Direction.TopToBottom
            if event.size().width() / current_scale(self) < _COMPACT_WIDTH
            else QBoxLayout.Direction.LeftToRight
        )
        for layout in self._appearance_row_layouts:
            layout.setDirection(direction)
        self._apps.set_compact(direction == QBoxLayout.Direction.TopToBottom)
        if self._pideck_row is not None:
            self._pideck_row.set_compact(direction == QBoxLayout.Direction.TopToBottom)

    def _build_ui(self) -> None:
        """Create the settings rail and content pages."""
        root = WallpaperWidget(self)
        root.setObjectName("settings_root")
        self.setLayout(QHBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        self.layout().setSpacing(32)
        self.layout().addWidget(root)

        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(*PAGE_MARGINS)
        root_layout.setSpacing(24)
        sidebar = self._build_sidebar(root)
        root_layout.addWidget(sidebar)

        content = QFrame(root)
        content.setObjectName("settings_content")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(*CARD_MARGINS)
        content_layout.setSpacing(12)
        self._page_title = QLabel(content)
        self._page_title.setObjectName("settings_heading")
        self._page_description = QLabel(content)
        self._page_description.setObjectName("settings_description")
        self._page_description.setWordWrap(True)
        content_layout.addWidget(self._page_title)
        content_layout.addWidget(self._page_description)

        self._pages = QStackedWidget(content)
        self._pages.setObjectName("settings_pages")
        self._pages.addWidget(self._build_appearance_page())
        self._pages.addWidget(self._build_applications_page())
        if self._pideck_page is not None:
            self._pages.addWidget(self._build_pideck_update_page())
        if self._network_page is not None:
            self._pages.addWidget(self._build_network_page())
        if self._system_page is not None:
            self._pages.addWidget(self._build_system_page())
        if self._input_page is not None:
            self._pages.addWidget(self._build_input_page())
        content_layout.addWidget(self._pages, stretch=1)

        self._error_label = QLabel("", content)
        self._error_label.setObjectName("settings_error")
        self._error_label.setWordWrap(True)
        self._error_label.hide()
        content_layout.addWidget(self._error_label)
        root_layout.addWidget(content, stretch=1)

    def _build_sidebar(self, parent: QWidget) -> QFrame:
        """Create the vertical settings category rail."""
        sidebar = QFrame(parent)
        sidebar.setObjectName("settings_sidebar")
        set_design_size(sidebar, width=330)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(20, 36, 20, 24)
        layout.setSpacing(8)
        brand = QLabel("PiDeck", sidebar)
        brand.setObjectName("settings_brand")
        subtitle = QLabel(tr(self._language, "launcher_settings"), sidebar)
        subtitle.setObjectName("settings_sidebar_hint")
        subtitle.setWordWrap(True)
        # Align the title with the labels inside the category buttons.
        titles = QVBoxLayout()
        titles.setContentsMargins(18, 0, 0, 0)
        titles.addWidget(brand)
        titles.addWidget(subtitle)
        layout.addLayout(titles)
        layout.addSpacing(12)
        self._add_nav_button(layout, tr(self._language, "appearance"), 0)
        self._add_nav_button(layout, tr(self._language, "applications"), 1)
        if self._pideck_page is not None:
            self._add_nav_button(layout, tr(self._language, "pideck_updates"), self._pideck_page)
        if self._network_page is not None:
            self._add_nav_button(layout, tr(self._language, "network"), self._network_page)
        if self._system_page is not None:
            self._add_nav_button(layout, tr(self._language, "system"), self._system_page)
        if self._input_page is not None:
            self._add_nav_button(layout, tr(self._language, "input"), self._input_page)
        layout.addStretch()
        self._back_button = QPushButton(tr(self._language, "back"), sidebar)
        self._back_button.setObjectName("settings_back")
        self._back_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._back_button.clicked.connect(self.reject)
        self._back_button.installEventFilter(self)
        layout.addWidget(self._back_button)
        self._sidebar_subtitle = subtitle
        return sidebar

    def _add_nav_button(self, layout: QVBoxLayout, label: str, index: int) -> None:
        """Add one focusable category button to the rail."""
        button = QPushButton(label, self)
        button.setObjectName("settings_nav")
        button.setProperty("active", False)
        button.setProperty("nav_index", index)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.clicked.connect(lambda checked=False, page=index: self._focus_nav(page))
        button.installEventFilter(self)
        self._nav_buttons.append(button)
        layout.addWidget(button)

    def _scroll_page(self) -> tuple[QScrollArea, QWidget]:
        """Create a themed page that can reveal focused rows on small screens."""
        scroll = QScrollArea(self)
        scroll.setObjectName("settings_scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        page = QWidget(scroll)
        scroll.setWidget(page)
        return scroll, page

    @staticmethod
    def _page_layout(page: QWidget) -> QVBoxLayout:
        """Use identical insets on every page; the right inset leaves room for the scrollbar."""
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 12, 14, 0)
        layout.setSpacing(12)
        return layout

    @staticmethod
    def _add_heading(layout: QVBoxLayout, heading: QLabel) -> None:
        """Add a section heading, set apart from the section above it."""
        holder = QVBoxLayout()
        holder.setContentsMargins(0, 18 if layout.count() else 0, 0, 0)
        holder.addWidget(heading)
        layout.addLayout(holder)

    def _build_appearance_page(self) -> QWidget:
        """Create theme, background, snowflakes, and language controls."""
        self._appearance_scroll, page = self._scroll_page()
        layout = self._page_layout(page)
        theme_row, self._theme_combo = self._control_row(
            page,
            "Theme",
            "Choose the visual style used throughout PiDeck.",
            SettingsComboBox(page),
        )
        self._theme_combo.setObjectName("settings_control")
        configure_combo_box(self._theme_combo)
        self._theme_row = theme_row
        self._theme_labels = theme_row.findChildren(QLabel)
        for theme in self._configuration.themes:
            self._theme_combo.addItem(theme.name, theme.identifier)
        current_index = self._theme_combo.findData(self._configuration.home.theme)
        if current_index >= 0:
            self._theme_combo.setCurrentIndex(current_index)
        background_row, self._background_combo = self._control_row(
            page,
            "Background",
            "Choose a wallpaper motif matched to the theme colors.",
            SettingsComboBox(page),
        )
        self._background_combo.setObjectName("settings_control")
        configure_combo_box(self._background_combo)
        self._background_row = background_row
        self._background_labels = background_row.findChildren(QLabel)
        for style_id in BACKGROUND_STYLE_IDS:
            self._background_combo.addItem(tr(self._language, f"background_{style_id}"), style_id)
        background_index = self._background_combo.findData(self._configuration.home.background)
        if background_index >= 0:
            self._background_combo.setCurrentIndex(background_index)
        snowflakes_row, self._snowflakes_combo = self._control_row(
            page,
            "Snowflakes",
            "Falling snow on the home screen. Automatic is on from 1 December through 6 January.",
            SettingsComboBox(page),
        )
        self._snowflakes_combo.setObjectName("settings_control")
        configure_combo_box(self._snowflakes_combo)
        self._snowflakes_row = snowflakes_row
        self._snowflakes_labels = snowflakes_row.findChildren(QLabel)
        for mode in SNOWFLAKES_MODES:
            self._snowflakes_combo.addItem(tr(self._language, f"snowflakes_{mode}"), mode)
        snowflakes_index = self._snowflakes_combo.findData(self._configuration.home.snowflakes)
        if snowflakes_index >= 0:
            self._snowflakes_combo.setCurrentIndex(snowflakes_index)
        language_row, self._language_combo = self._control_row(
            page,
            "Language",
            "Choose the language used by PiDeck.",
            SettingsComboBox(page),
        )
        self._language_combo.setObjectName("settings_control")
        configure_combo_box(self._language_combo)
        self._language_row = language_row
        self._language_labels = language_row.findChildren(QLabel)
        self._language_combo.addItem("English", "en")
        self._language_combo.addItem("German", "de")
        language_index = self._language_combo.findData(self._language)
        if language_index >= 0:
            self._language_combo.setCurrentIndex(language_index)
        layout.addWidget(theme_row)
        layout.addWidget(background_row)
        layout.addWidget(snowflakes_row)
        layout.addWidget(language_row)
        layout.addStretch()
        self._page_controls[0] = [theme_row, background_row, snowflakes_row, language_row]
        return self._appearance_scroll

    def _build_applications_page(self) -> QWidget:
        """Create the single page that manages every application."""
        page = ApplicationsPage(
            self._configuration, self._catalog_statuses or (), self._theme, self._language,
            self._update_service, self,
        )
        page.install_requested.connect(self.application_install_requested.emit)
        page.remove_requested.connect(self.application_remove_requested.emit)
        page.order_requested.connect(self.application_order_requested.emit)
        page.navigation_requested.connect(self._handle_update_navigation)
        page.rows_changed.connect(self._refresh_application_controls)
        for row in page.rows():
            row.installEventFilter(self)
        self._apps = page
        self._page_controls[1] = list(page.rows())
        return page

    def _refresh_application_controls(self) -> None:
        """Track rebuilt application rows for keyboard and controller navigation."""
        if not hasattr(self, "_apps"):
            return
        self._page_controls[1] = list(self._apps.rows())
        for row in self._page_controls[1]:
            row.installEventFilter(self)

    def _build_pideck_update_page(self) -> QWidget:
        """Create the PiDeck release page independently of application updates."""
        assert self._pideck_info is not None
        assert self._pideck_page is not None
        self._pideck_scroll, page = self._scroll_page()
        layout = self._page_layout(page)
        self._pideck_row = PiDeckUpdateRow(self._pideck_info, page)
        self._pideck_row.activation_requested.connect(self._activate_pideck_update)
        self._pideck_row.navigation_requested.connect(self._handle_update_navigation)
        self._pideck_row.installEventFilter(self)
        self._pideck_row.set_image_build_date(self._build_date)
        layout.addWidget(self._pideck_row)
        self._pideck_check_button = self._pideck_row.check_button
        self._pideck_check_button.installEventFilter(self)
        self._pideck_check_button.clicked.connect(self._request_pideck_check)
        check_row = QHBoxLayout()
        check_row.setContentsMargins(0, 4, 0, 0)
        check_row.addWidget(self._pideck_check_button, alignment=Qt.AlignmentFlag.AlignLeft)
        check_row.addStretch(1)
        layout.addLayout(check_row)
        self._pideck_action_button = self._pideck_row.action
        self._pideck_action_button.installEventFilter(self)
        self._beta_updates_switch = ToggleSwitch(page)
        self._beta_updates_switch.setObjectName("settings_control")
        self._beta_updates_switch.setChecked(self._beta_updates)
        self._beta_updates_switch.set_state_texts(tr(self._language, "on"), tr(self._language, "off"))
        self._beta_updates_row, _ = self._control_row(
            page,
            tr(self._language, "beta_updates"),
            tr(self._language, "beta_updates_hint"),
            self._beta_updates_switch,
        )
        self._beta_updates_labels = self._beta_updates_row.findChildren(QLabel)
        self._beta_updates_switch.toggled.connect(self._emit_beta_updates)
        layout.addWidget(self._beta_updates_row)
        self._rollback_row = self._action_row(page, "", tr(self._language, "rollback_hint"))
        self._rollback_labels = self._rollback_row.findChildren(QLabel)
        layout.addWidget(self._rollback_row)
        self._release_notes_title = QLabel(page)
        self._release_notes_title.setObjectName("settings_label")
        layout.addWidget(self._release_notes_title)
        self._release_notes = ReleaseNotesView(page)
        self._release_notes.installEventFilter(self)
        self._release_notes.navigation_requested.connect(self._handle_update_navigation)
        layout.addWidget(self._release_notes, stretch=1)
        layout.addStretch()
        self._page_controls[self._pideck_page] = [
            self._pideck_check_button, self._pideck_action_button,
            self._beta_updates_row, self._rollback_row, self._release_notes,
        ]
        self._show_rollback(self._pideck_info)
        self._set_pideck_check_enabled(self._pideck_info)
        self._show_release_notes(self._pideck_info)
        return self._pideck_scroll

    def _build_network_page(self) -> QWidget:
        """Create the entry point to appliance wireless setup."""
        page = QWidget(self)
        layout = self._page_layout(page)
        row = self._action_row(
            page, tr(self._language, "wifi_open"), tr(self._language, "network_description"),
        )
        self._network_row = row
        self._network_labels = row.findChildren(QLabel)
        layout.addWidget(row)
        layout.addStretch()
        assert self._network_page is not None
        self._page_controls[self._network_page] = [row]
        return page

    def _build_system_page(self) -> QWidget:
        """Create entry points for host system settings."""
        assert self._system_page is not None
        self._system_scroll, page = self._scroll_page()
        layout = self._page_layout(page)
        self._system_section_headers: dict[str, QLabel] = {}
        controls: list[QWidget] = []

        def add_section(key: str) -> None:
            heading = QLabel(tr(self._language, key), page)
            heading.setObjectName("settings_kicker")
            self._system_section_headers[key] = heading
            self._add_heading(layout, heading)

        def add_row(title: str, description: str) -> tuple[SettingsRow, list[QLabel]]:
            row = self._action_row(page, tr(self._language, title), tr(self._language, description))
            layout.addWidget(row)
            controls.append(row)
            return row, row.findChildren(QLabel)

        add_section("system_section_devices")
        self._display_row, self._display_labels = add_row("display", "display_description")
        self._audio_row, self._audio_labels = add_row("audio", "audio_system_description")
        self._bluetooth_row, self._bluetooth_labels = add_row("bluetooth", "bluetooth_description")
        self._drives_row, self._drives_labels = add_row("drives", "drives_system_description")
        if self._network_enabled:
            add_section("system_section_network")
            self._network_row, self._network_labels = add_row("network", "network_description")
        add_section("system_section_maintenance")
        self._timezone_row, self._timezone_labels = add_row("timezone", "timezone_description")
        self._system_info_row, self._system_info_labels = add_row("system_info", "system_info_description")
        self._remote_support_row, self._remote_support_labels = add_row(
            "remote_support", "remote_support_description",
        )
        add_section("system_section_power")
        self._power_rows: dict[str, SettingsRow] = {}
        self._power_labels: dict[str, list[QLabel]] = {}
        for action in ("restart", "shutdown"):
            self._power_rows[action], self._power_labels[action] = add_row(action, f"power_{action}_description")
        layout.addStretch()
        self._page_controls[self._system_page] = controls
        return self._system_scroll

    def _build_input_page(self) -> QWidget:
        """Create immediately applied HDMI-CEC controls."""
        assert self._input_settings is not None
        assert self._input_page is not None
        self._input_scroll, page = self._scroll_page()
        layout = self._page_layout(page)
        self._input_rows: dict[str, SettingsRow] = {}
        self._input_labels: dict[str, list[QLabel]] = {}
        self._input_section_headers: dict[str, QLabel] = {}
        self._input_enabled = ToggleSwitch(page)
        self._input_auto = ToggleSwitch(page)
        self._input_switch = ToggleSwitch(page)
        self._input_wake = ToggleSwitch(page)
        self._input_port = SettingsComboBox(page)
        configure_combo_box(self._input_port)
        self._input_port.addItem("", None)
        for port in range(1, 16):
            self._input_port.addItem(f"HDMI {port}", port)
        self._input_enabled.setChecked(self._input_settings.enabled)
        self._input_auto.setChecked(self._input_settings.auto_connect)
        self._input_switch.setChecked(self._input_settings.switch_input)
        self._input_wake.setChecked(self._input_settings.wake_tv)
        self._input_port.setCurrentIndex(self._input_port.findData(self._input_settings.hdmi_port))
        self._keyboard_combo: SettingsComboBox | None = None
        if self._keyboard_layout is not None:
            keyboard_heading = QLabel(tr(self._language, "input_section_keyboard"), page)
            keyboard_heading.setObjectName("settings_kicker")
            self._input_section_headers["input_section_keyboard"] = keyboard_heading
            self._add_heading(layout, keyboard_heading)
            self._keyboard_combo = SettingsComboBox(page)
            configure_combo_box(self._keyboard_combo)
            for layout_option in KeyboardLayout:
                self._keyboard_combo.addItem(
                    tr(self._language, f"keyboard_layout_{layout_option.value}"), layout_option.value,
                )
            self._keyboard_combo.setCurrentIndex(self._keyboard_combo.findData(self._keyboard_layout.value))
            self._keyboard_combo.setObjectName("settings_control")
            row, _ = self._control_row(
                page, tr(self._language, "keyboard_layout"),
                tr(self._language, "keyboard_layout_hint"), self._keyboard_combo,
            )
            self._input_rows["keyboard_layout"] = row
            self._input_labels["keyboard_layout"] = row.findChildren(QLabel)
            layout.addWidget(row)
            self._keyboard_combo.currentIndexChanged.connect(self._emit_keyboard_layout)
        cec_heading = QLabel(tr(self._language, "input_section_cec"), page)
        cec_heading.setObjectName("settings_kicker")
        self._input_section_headers["input_section_cec"] = cec_heading
        self._add_heading(layout, cec_heading)
        for key, control in (
            ("cec_enabled", self._input_enabled), ("cec_auto", self._input_auto),
            ("cec_port", self._input_port), ("cec_switch", self._input_switch),
            ("cec_wake", self._input_wake),
        ):
            control.setObjectName("settings_control")
            row, _ = self._control_row(page, tr(self._language, key), tr(self._language, f"{key}_hint"), control)
            self._input_rows[key] = row
            self._input_labels[key] = row.findChildren(QLabel)
            layout.addWidget(row)
        for key in ("cec_connect", "cec_disconnect", "cec_debug"):
            row = self._action_row(page, tr(self._language, key), tr(self._language, f"{key}_hint"))
            self._input_rows[key] = row
            self._input_labels[key] = row.findChildren(QLabel)
            layout.addWidget(row)
        self._input_status = QLabel(page)
        self._input_status.setObjectName("settings_hint")
        self._input_status.setWordWrap(True)
        layout.addWidget(self._input_status)
        layout.addStretch()
        self._page_controls[self._input_page] = list(self._input_rows.values())
        self._input_enabled.toggled.connect(self._emit_input_settings)
        self._input_auto.toggled.connect(self._emit_input_settings)
        self._input_switch.toggled.connect(self._emit_input_settings)
        self._input_wake.toggled.connect(self._emit_input_settings)
        self._input_port.currentIndexChanged.connect(self._emit_input_settings)
        return self._input_scroll

    def _emit_input_settings(self, *_: object) -> None:
        """Emit the current CEC preferences when a control changes."""
        self.input_settings_changed.emit(CecSettings(
            enabled=self._input_enabled.isChecked(),
            auto_connect=self._input_auto.isChecked(),
            hdmi_port=self._input_port.currentData(),
            switch_input=self._input_switch.isChecked(),
            wake_tv=self._input_wake.isChecked(),
        ))

    def _emit_keyboard_layout(self, *_: object) -> None:
        """Emit the selected keyboard layout when the dropdown changes."""
        if self._keyboard_combo is None:
            return
        try:
            layout = KeyboardLayout(self._keyboard_combo.currentData())
        except ValueError:
            return
        self._keyboard_layout = layout
        self.keyboard_layout_changed.emit(layout)

    def set_input_settings(self, settings: CecSettings) -> None:
        """Restore controls after a rejected or externally applied change."""
        controls = (
            self._input_enabled, self._input_auto, self._input_switch,
            self._input_wake, self._input_port,
        )
        blockers = [QSignalBlocker(control) for control in controls]
        self._input_enabled.setChecked(settings.enabled)
        self._input_auto.setChecked(settings.auto_connect)
        self._input_switch.setChecked(settings.switch_input)
        self._input_wake.setChecked(settings.wake_tv)
        self._input_port.setCurrentIndex(self._input_port.findData(settings.hdmi_port))
        del blockers

    def set_remote_support_status(self, status: str) -> None:
        """Update the Remote support row description with enablement details."""
        self._remote_support_status = status
        if self._system_page is None:
            return
        self._refresh_remote_support_labels()

    def _refresh_remote_support_labels(self) -> None:
        """Apply translated Remote support title and live status text."""
        if self._system_page is None:
            return
        self._remote_support_labels[0].setText(tr(self._language, "remote_support"))
        detail = getattr(self, "_remote_support_status", "")
        description = tr(self._language, "remote_support_description")
        if detail:
            description = f"{description} {detail}"
        self._remote_support_labels[1].setText(description)

    def set_cec_status(self, status: str) -> None:
        """Show the current connection state or an actionable error."""
        self._cec_status = status
        keys = {
            "Connected": "cec_status_connected",
            "Connecting": "cec_status_connecting",
            "Reconnecting": "cec_status_reconnecting",
            "Disconnected": "cec_status_disconnected",
            "Enable HDMI-CEC before connecting": "cec_status_enable_first",
        }
        self._input_status.setText(tr(self._language, keys[status]) if status in keys else status)

    def _confirm_power(self, action: str) -> None:
        """Ask for explicit confirmation before emitting a host power request."""
        if self._power_dialog is not None:
            return
        dialog = PowerDialog(action, self._theme, self._language, self)
        self._power_dialog = dialog

        def finish(result: int) -> None:
            self._power_dialog = None
            if result == QDialog.DialogCode.Accepted:
                self.power_requested.emit(action)
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.open()

    def _control_row(
        self,
        parent: QWidget,
        title: str,
        description: str,
        control: _ControlT,
        *,
        action: bool = False,
    ) -> tuple[SettingsRow, _ControlT]:
        """Create a consistent labelled settings row."""
        row = ActionSettingsRow(parent) if action else SettingsRow(parent)
        row.setObjectName("settings_row")
        row.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        row.installEventFilter(self)
        row.navigation_requested.connect(self._handle_row_navigation)
        row.activation_requested.connect(
            lambda settings_row=row: self._handle_row_activation(settings_row)
        )
        layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, row)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(20)
        text = QVBoxLayout()
        text.setSpacing(6)
        title_label = QLabel(title, row)
        title_label.setObjectName("settings_label")
        description_label = QLabel(description, row)
        description_label.setObjectName("settings_hint")
        description_label.setWordWrap(True)
        if action:
            row.setCursor(Qt.CursorShape.PointingHandCursor)
            row.setAccessibleName(title)
            row.setAccessibleDescription(description)
            for label in (title_label, description_label, control):
                label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        text.addWidget(title_label)
        text.addWidget(description_label)
        layout.addLayout(text, stretch=1)
        if not action:
            if isinstance(control, QComboBox):
                control.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
                set_design_size(control, min_width=320)
            self._appearance_row_layouts.append(layout)
        control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(control)
        return row, control

    def _action_row(self, parent: QWidget, title: str, description: str) -> SettingsRow:
        """Create a single clickable row with a themed navigation indicator."""
        indicator = QLabel("›", parent)
        indicator.setObjectName("settings_chevron")
        set_design_size(indicator, width=32)
        indicator.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row, _ = self._control_row(parent, title, description, indicator, action=True)
        return row

    def _select_page(self, index: int, focus_first: bool = True) -> None:
        """Select a category and update active styling and content."""
        if index != self._current_page:
            self._clear_error()
        self._current_page = index
        self._pages.setCurrentIndex(index)
        page_titles = {
            0: tr(self._language, "appearance"),
            1: tr(self._language, "applications"),
        }
        page_descriptions = {
            0: tr(self._language, "appearance_description"),
            1: tr(self._language, "applications_description"),
        }
        if self._pideck_page is not None:
            page_titles[self._pideck_page] = tr(self._language, "pideck_updates")
            page_descriptions[self._pideck_page] = tr(self._language, "pideck_updates_description")
        if self._network_page is not None:
            page_titles[self._network_page] = tr(self._language, "network")
            page_descriptions[self._network_page] = tr(self._language, "network_description")
        if self._system_page is not None:
            page_titles[self._system_page] = tr(self._language, "system")
            page_descriptions[self._system_page] = tr(self._language, "system_description")
        if self._input_page is not None:
            page_titles[self._input_page] = tr(self._language, "input")
            page_descriptions[self._input_page] = tr(self._language, "input_description")
        self._page_title.setText(page_titles[index])
        self._page_description.setText(
            page_descriptions[index]
        )
        self._set_active_nav(index)
        if focus_first:
            self._focus_first_page_control()

    def _set_active_nav(self, index: int | None) -> None:
        """Ensure exactly one category, or none, carries the active highlight."""
        for button_index, button in enumerate(self._nav_buttons):
            button.setProperty("active", index is not None and button_index == index)
            button.style().unpolish(button)
            button.style().polish(button)

    def _focus_nav(self, index: int) -> None:
        """Focus and visually select one category in the rail."""
        self._select_page(index, focus_first=False)
        self._nav_buttons[index].setFocus(Qt.FocusReason.OtherFocusReason)

    def _focus_first_page_control(self) -> None:
        """Focus the first usable control on the selected page, or the active nav."""
        if self._pideck_page is not None and self._current_page == self._pideck_page:
            self._focus_pideck_page_control()
            return
        controls = [
            control for control in self._page_controls.get(self._current_page, [])
            if control.isEnabled() and not control.isHidden()
        ]
        if controls:
            controls[0].setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self._focus_selected_nav()

    def _focus_pideck_page_control(self) -> None:
        """Focus About content after a status change; stay off the nav while busy."""
        if self._pideck_page is None:
            return
        # Checking/preparing hide the CTAs; keep focus on the version row.
        if (
            self._pideck_row is not None
            and self._pideck_info is not None
            and self._pideck_info.status in (
                PiDeckUpdateStatus.CHECKING, PiDeckUpdateStatus.PREPARING,
            )
        ):
            self._pideck_row.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._pideck_row.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        controls = [
            control for control in self._page_controls.get(self._pideck_page, [])
            if control.isEnabled() and not control.isHidden()
        ]
        if controls:
            controls[0].setFocus(Qt.FocusReason.OtherFocusReason)
            return
        self._focus_selected_nav()

    def _focus_selected_nav(self) -> None:
        """Return focus to the active category button."""
        self._focus_nav(self._current_page)

    def _handle_row_navigation(self, direction: object) -> None:
        """Move between whole settings rows and the category rail."""
        rows = [
            row for row in self._page_controls.get(self._current_page, [])
            if row.isEnabled() and not row.isHidden()
        ]
        focused_row = self.focusWidget()
        if focused_row not in rows:
            return
        row_index = rows.index(focused_row)
        if direction == Qt.Key.Key_Up:
            if row_index > 0:
                rows[row_index - 1].setFocus(Qt.FocusReason.OtherFocusReason)
        elif direction == Qt.Key.Key_Down:
            if row_index < len(rows) - 1:
                rows[row_index + 1].setFocus(Qt.FocusReason.OtherFocusReason)
        elif direction == Qt.Key.Key_Left:
            self._focus_selected_nav()

    def handle_input(self, event: InputEvent) -> None:
        """Handle normalized gamepad actions using the current focus target."""
        if not event.pressed:
            return
        modal = QApplication.activeModalWidget()
        if isinstance(modal, PasswordPrompt) and modal.parent() is self:
            keys = {
                InputAction.LEFT: Qt.Key.Key_Left, InputAction.RIGHT: Qt.Key.Key_Right,
                InputAction.UP: Qt.Key.Key_Up, InputAction.DOWN: Qt.Key.Key_Down,
                InputAction.ACTIVATE: Qt.Key.Key_Return, InputAction.BACK: Qt.Key.Key_Escape,
            }
            key = keys.get(event.action)
            if key is not None:
                focus = modal.focusWidget() or modal
                QApplication.sendEvent(focus, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
            return
        if self._power_dialog is not None:
            self._power_dialog.handle_input(event)
            return
        if self._apps.dialog is not None:
            self._apps.dialog.handle_input(event)
            return
        if self._apps.is_sorting:
            sorting_keys = {
                InputAction.UP: Qt.Key.Key_Up, InputAction.DOWN: Qt.Key.Key_Down,
                InputAction.ACTIVATE: Qt.Key.Key_Return, InputAction.BACK: Qt.Key.Key_Escape,
            }
            sorting_key = sorting_keys.get(event.action)
            if sorting_key is not None:
                self._apps.handle_sorting_key(sorting_key)
            return
        dropdown = self._open_dropdown()
        if dropdown is not None:
            keys = {
                InputAction.UP: Qt.Key.Key_Up,
                InputAction.DOWN: Qt.Key.Key_Down,
                InputAction.ACTIVATE: Qt.Key.Key_Return,
                InputAction.BACK: Qt.Key.Key_Escape,
            }
            key = keys.get(event.action)
            if key is not None:
                QApplication.sendEvent(
                    dropdown.view(), QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
                )
            return
        current = self.focusWidget()
        qt_keys = {
            InputAction.LEFT: Qt.Key.Key_Left,
            InputAction.RIGHT: Qt.Key.Key_Right,
            InputAction.UP: Qt.Key.Key_Up,
            InputAction.DOWN: Qt.Key.Key_Down,
        }
        if event.action in qt_keys:
            key = qt_keys[event.action]
            if current in self._nav_buttons:
                nav_index = self._nav_buttons.index(current)
                if key == Qt.Key.Key_Left:
                    return
                if key == Qt.Key.Key_Down:
                    if nav_index == len(self._nav_buttons) - 1:
                        self._set_active_nav(None)
                        self._back_button.setFocus(Qt.FocusReason.OtherFocusReason)
                    else:
                        self._focus_nav(nav_index + 1)
                elif key == Qt.Key.Key_Up:
                    self._focus_nav(max(nav_index - 1, 0))
                elif key == Qt.Key.Key_Right:
                    self._select_page(nav_index)
                    self._focus_first_page_control()
                return
            if current is self._back_button:
                if key == Qt.Key.Key_Up:
                    self._focus_nav(len(self._nav_buttons) - 1)
                return
            if (
                self._pideck_page is not None and current is self._release_notes
                and self._release_notes.scroll(key)
            ):
                return
            if current in self._page_controls.get(self._current_page, []):
                if self._current_page == 1 or self._current_page == self._pideck_page:
                    self._handle_update_navigation(key)
                else:
                    self._handle_row_navigation(key)
                return
        if event.action is InputAction.ACTIVATE:
            if current in self._nav_buttons:
                self._select_page(self._nav_buttons.index(current))
                self._focus_first_page_control()
            elif current is self._back_button:
                self.reject()
            elif current in self._page_controls.get(0, []):
                self._handle_row_activation(current)
            elif self._pideck_page is not None and current is self._pideck_action_button:
                self._activate_pideck_update()
            elif self._pideck_page is not None and current is self._pideck_check_button:
                self._request_pideck_check()
            elif current in self._page_controls.get(1, []):
                self._apps.activate(current.application_id)
            elif self._network_enabled and current is self._network_row:
                self.network_requested.emit()
            elif self._system_page is not None and isinstance(current, SettingsRow) and current in self._page_controls[self._system_page]:
                self._handle_row_activation(current)
            elif self._input_page is not None and isinstance(current, SettingsRow) and current in self._page_controls[self._input_page]:
                self._handle_row_activation(current)
        elif event.action is InputAction.BACK:
            self.reject()

    def _open_dropdown(self) -> QComboBox | None:
        """Return the currently open Appearance combo box, if any."""
        combos = [
            self._theme_combo,
            self._background_combo,
            self._snowflakes_combo,
            self._language_combo,
        ]
        if self._input_page is not None:
            combos.append(self._input_port)
            if self._keyboard_combo is not None:
                combos.append(self._keyboard_combo)
        for combo in combos:
            if combo.view().isVisible():
                return combo
        return None

    def _handle_row_activation(self, row: SettingsRow) -> None:
        """Adjust a row or open its selector with Enter/Space."""
        if row is self._theme_row:
            self._theme_combo.showPopup()
        elif row is self._background_row:
            self._background_combo.showPopup()
        elif row is self._snowflakes_row:
            self._snowflakes_combo.showPopup()
        elif row is self._language_row:
            self._language_combo.showPopup()
        elif self._input_page is not None and row in self._input_rows.values():
            if row is self._input_rows["cec_enabled"]:
                self._input_enabled.toggle()
            elif row is self._input_rows["cec_auto"]:
                self._input_auto.toggle()
            elif row is self._input_rows["cec_switch"]:
                self._input_switch.toggle()
            elif row is self._input_rows["cec_wake"]:
                self._input_wake.toggle()
            elif row is self._input_rows["cec_port"]:
                self._input_port.showPopup()
            elif row is self._input_rows.get("keyboard_layout") and self._keyboard_combo is not None:
                self._keyboard_combo.showPopup()
            elif row is self._input_rows["cec_connect"]:
                self.cec_connection_requested.emit(True)
            elif row is self._input_rows["cec_disconnect"]:
                self.cec_connection_requested.emit(False)
            elif row is self._input_rows["cec_debug"]:
                self.cec_debug_requested.emit()
        elif self._pideck_page is not None and hasattr(self, "_beta_updates_row") and row is self._beta_updates_row:
            self._beta_updates_switch.toggle()
        elif self._pideck_page is not None and row is self._rollback_row:
            self._confirm_rollback()
        elif self._network_enabled and row is self._network_row:
            self.network_requested.emit()
        elif self._system_page is not None and row is self._audio_row:
            self.audio_requested.emit()
        elif self._system_page is not None and row is self._display_row:
            self.display_requested.emit()
        elif self._system_page is not None and row is self._timezone_row:
            self.timezone_requested.emit()
        elif self._system_page is not None and row is self._bluetooth_row:
            self.bluetooth_requested.emit()
        elif self._system_page is not None and row is self._drives_row:
            self.drives_requested.emit()
        elif self._system_page is not None and row is self._system_info_row:
            self.system_info_requested.emit()
        elif self._system_page is not None and row is self._remote_support_row:
            self.remote_support_requested.emit()
        elif self._system_page is not None:
            for action, power_row in self._power_rows.items():
                if row is power_row:
                    self._confirm_power(action)
                    break

    def _handle_language_changed(self, index: int) -> None:
        """Apply the selected language and emit the persisted settings update."""
        language = self._language_combo.itemData(index)
        if language in {"en", "de"}:
            self._language = language
            self.apply_language(language)
            self._emit_current_settings()

    def apply_language(self, language: str) -> None:
        """Translate all visible SettingsWindow strings."""
        self._language = language if language in {"en", "de"} else "en"
        self.setWindowTitle(tr(self._language, "settings"))
        self._nav_buttons[0].setText(tr(self._language, "appearance"))
        self._nav_buttons[1].setText(tr(self._language, "applications"))
        if self._pideck_page is not None:
            self._nav_buttons[self._pideck_page].setText(tr(self._language, "pideck_updates"))
        if self._network_page is not None:
            self._nav_buttons[self._network_page].setText(tr(self._language, "network"))
        if self._input_page is not None:
            self._nav_buttons[self._input_page].setText(tr(self._language, "input"))
            self._input_port.setItemText(0, tr(self._language, "cec_auto_port"))
            if self._keyboard_combo is not None:
                for index in range(self._keyboard_combo.count()):
                    option = self._keyboard_combo.itemData(index)
                    self._keyboard_combo.setItemText(index, tr(self._language, f"keyboard_layout_{option}"))
            for control in (
                self._input_enabled, self._input_auto, self._input_switch, self._input_wake,
            ):
                control.set_state_texts(tr(self._language, "on"), tr(self._language, "off"))
            for key, labels in self._input_labels.items():
                labels[0].setText(tr(self._language, key))
                labels[1].setText(tr(self._language, f"{key}_hint"))
            for key, heading in self._input_section_headers.items():
                heading.setText(tr(self._language, key))
            if hasattr(self, "_cec_status"):
                self.set_cec_status(self._cec_status)
        if self._network_enabled:
            self._network_labels[0].setText(tr(self._language, "network" if self._system_page is not None else "wifi_open"))
            self._network_labels[1].setText(tr(self._language, "network_description"))
            self._network_row.setAccessibleName(self._network_labels[0].text())
            self._network_row.setAccessibleDescription(self._network_labels[1].text())
        if self._system_page is not None:
            self._nav_buttons[self._system_page].setText(tr(self._language, "system"))
            for key, heading in self._system_section_headers.items():
                heading.setText(tr(self._language, key))
            self._display_labels[0].setText(tr(self._language, "display"))
            self._display_labels[1].setText(tr(self._language, "display_description"))
            self._timezone_labels[0].setText(tr(self._language, "timezone"))
            self._timezone_labels[1].setText(tr(self._language, "timezone_description"))
            self._audio_labels[0].setText(tr(self._language, "audio"))
            self._audio_labels[1].setText(tr(self._language, "audio_system_description"))
            self._bluetooth_labels[0].setText(tr(self._language, "bluetooth"))
            self._bluetooth_labels[1].setText(tr(self._language, "bluetooth_description"))
            self._drives_labels[0].setText(tr(self._language, "drives"))
            self._drives_labels[1].setText(tr(self._language, "drives_system_description"))
            self._system_info_labels[0].setText(tr(self._language, "system_info"))
            self._system_info_labels[1].setText(tr(self._language, "system_info_description"))
            self._refresh_remote_support_labels()
            for row, labels in (
                (self._display_row, self._display_labels),
                (self._timezone_row, self._timezone_labels),
                (self._audio_row, self._audio_labels),
                (self._bluetooth_row, self._bluetooth_labels),
                (self._drives_row, self._drives_labels),
                (self._system_info_row, self._system_info_labels),
                (self._remote_support_row, self._remote_support_labels),
            ):
                row.setAccessibleName(labels[0].text())
                row.setAccessibleDescription(labels[1].text())
            for action in ("restart", "shutdown"):
                self._power_labels[action][0].setText(tr(self._language, action))
                self._power_labels[action][1].setText(tr(self._language, f"power_{action}_description"))
                self._power_rows[action].setAccessibleName(self._power_labels[action][0].text())
                self._power_rows[action].setAccessibleDescription(self._power_labels[action][1].text())
        self._back_button.setText(tr(self._language, "back"))
        self._sidebar_subtitle.setText(tr(self._language, "launcher_settings"))
        setting_rows = (
            (self._theme_labels, "theme", "theme_hint"),
            (self._background_labels, "background", "background_hint"),
            (self._snowflakes_labels, "snowflakes", "snowflakes_hint"),
            (self._language_labels, "language", "language_hint"),
        )
        for labels, title_key, hint_key in setting_rows:
            labels[0].setText(tr(self._language, title_key))
            labels[1].setText(tr(self._language, hint_key))
        self._select_page(self._current_page, focus_first=False)
        self._apps.set_language(self._language)
        with QSignalBlocker(self._background_combo):
            for index, style_id in enumerate(BACKGROUND_STYLE_IDS):
                self._background_combo.setItemText(
                    index, tr(self._language, f"background_{style_id}"),
                )
        with QSignalBlocker(self._snowflakes_combo):
            for index, mode in enumerate(SNOWFLAKES_MODES):
                self._snowflakes_combo.setItemText(
                    index, tr(self._language, f"snowflakes_{mode}"),
                )
        self._language_combo.setItemText(0, tr(self._language, "english"))
        self._language_combo.setItemText(1, tr(self._language, "german"))
        if self._pideck_row is not None:
            self._pideck_row.set_language(self._language)
            self._pideck_row.set_image_build_date(self._build_date)
            self._pideck_check_button.setText(tr(self._language, "check_for_updates"))
            if hasattr(self, "_beta_updates_switch"):
                self._beta_updates_switch.set_state_texts(
                    tr(self._language, "on"), tr(self._language, "off"),
                )
                self._beta_updates_labels[0].setText(tr(self._language, "beta_updates"))
                self._beta_updates_labels[1].setText(tr(self._language, "beta_updates_hint"))
            self._rollback_labels[1].setText(tr(self._language, "rollback_hint"))
            if self._pideck_info is not None:
                self._show_rollback(self._pideck_info)
                self._show_release_notes(self._pideck_info)

    def set_pideck_update_info(self, info: PiDeckUpdateInfo) -> None:
        """Display the latest application-independent PiDeck update state."""
        previous_status = self._pideck_info.status if self._pideck_info is not None else None
        self._pideck_info = info
        if self._pideck_row is not None:
            busy = {PiDeckUpdateStatus.CHECKING, PiDeckUpdateStatus.PREPARING}
            check_had_focus = self._pideck_check_button.hasFocus()
            action_had_focus = self._pideck_action_button.hasFocus()
            row_had_focus = self._pideck_row.hasFocus()
            self._pideck_row.set_pideck_info(info)
            self._set_pideck_check_enabled(info)
            self._show_rollback(info)
            if check_had_focus and (
                self._pideck_check_button.isHidden()
                or not self._pideck_check_button.isEnabled()
            ):
                self._focus_pideck_page_control()
            elif action_had_focus and (
                self._pideck_action_button.isHidden()
                or not self._pideck_action_button.isEnabled()
            ):
                self._focus_pideck_page_control()
            elif self._current_page == self._pideck_page and (
                row_had_focus
                or (previous_status in busy and info.status not in busy)
            ):
                # Leave the busy version card and land on Check / Update again.
                self._focus_pideck_page_control()
            self._show_release_notes(info)

    def _show_rollback(self, info: PiDeckUpdateInfo) -> None:
        """Offer the previous release unless an update is running or waiting for a restart."""
        row = self._rollback_row
        available = info.previous_version is not None and info.status not in (
            PiDeckUpdateStatus.CHECKING, PiDeckUpdateStatus.PREPARING, PiDeckUpdateStatus.PENDING,
        )
        had_focus = row.hasFocus()
        row.setVisible(available)
        title = tr(self._language, "rollback", version=info.previous_version or "")
        self._rollback_labels[0].setText(title)
        row.setAccessibleName(title)
        row.setAccessibleDescription(tr(self._language, "rollback_hint"))
        if had_focus and not available:
            self._focus_pideck_page_control()

    def _confirm_rollback(self) -> None:
        """Ask once before returning to the previous release and restarting."""
        info = self._pideck_info
        if self._power_dialog is not None or info is None or info.previous_version is None:
            return
        dialog = ConfirmationDialog(
            tr(self._language, "rollback_title", version=info.previous_version),
            tr(self._language, "rollback_message", current=info.current_version or ""),
            tr(self._language, "rollback_confirm"),
            tr(self._language, "cancel"),
            self._theme,
            self,
        )
        self._power_dialog = dialog

        def finish(result: int) -> None:
            self._power_dialog = None
            if result == QDialog.DialogCode.Accepted:
                self.pideck_rollback_requested.emit()
            dialog.deleteLater()

        dialog.finished.connect(finish)
        dialog.open()

    def _show_release_notes(self, info: PiDeckUpdateInfo) -> None:
        """Show what's new in the available PiDeck release, if notes were published."""
        if self._release_notes.hasFocus() and not info.release_notes:
            self._focus_pideck_page_control()
        self._release_notes.set_notes(info.release_notes)
        self._release_notes_title.setVisible(bool(info.release_notes))
        self._release_notes_title.setText(tr(
            self._language, "release_notes_title", version=info.available_version or "",
        ))

    def _set_pideck_check_enabled(self, info: PiDeckUpdateInfo) -> None:
        """Enable manual checks only when there is no primary Update action."""
        enabled = info.status in (
            PiDeckUpdateStatus.UP_TO_DATE,
            PiDeckUpdateStatus.FAILED,
        )
        check_had_focus = self._pideck_check_button.hasFocus()
        self._pideck_check_button.setEnabled(enabled)
        if not enabled and check_had_focus:
            self._focus_pideck_page_control()

    def _emit_beta_updates(self, checked: bool) -> None:
        """Persist the About beta-rail choice and notify bootstrap."""
        self._beta_updates = bool(checked)
        self.beta_updates_changed.emit(self._beta_updates)

    def _request_pideck_check(self) -> None:
        """Request a fresh release check without starting an update."""
        if self._pideck_check_button.isEnabled():
            self.pideck_check_requested.emit()

    def show_power_error(self, message: str) -> None:
        """Display a failed host power request in the active settings view."""
        self.show_error(tr(self._language, "power_action_failed", message=message))

    def offer_update_restart(self) -> None:
        """Ask whether to reboot now that a PiDeck update is ready to apply."""
        version = ""
        if self._pideck_info is not None:
            version = self._pideck_info.available_version or ""
        dialog = ConfirmationDialog(
            tr(self._language, "update_restart_title"),
            tr(self._language, "update_restart_message", version=version),
            tr(self._language, "restart"),
            tr(self._language, "later"),
            self._theme,
            self,
        )
        self._power_dialog = dialog
        try:
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.power_requested.emit("restart")
        finally:
            self._power_dialog = None
            dialog.deleteLater()

    def _activate_pideck_update(self) -> None:
        """Request a PiDeck update, retry a failure, or reboot when pending."""
        if self._pideck_info is None:
            return
        if self._pideck_info.status in (
            PiDeckUpdateStatus.AVAILABLE,
            PiDeckUpdateStatus.FAILED,
        ):
            self.pideck_update_requested.emit()
        elif self._pideck_info.status is PiDeckUpdateStatus.PENDING:
            self.offer_update_restart()

    def _handle_update_navigation(self, key: int) -> None:
        """Move through update rows; Left returns to the active settings category."""
        current = self.focusWidget()
        if self._current_page == self._pideck_page and current is self._pideck_row:
            if key == Qt.Key.Key_Left:
                self._focus_selected_nav()
            elif key == Qt.Key.Key_Down:
                notes = self._release_notes
                if notes.isEnabled() and not notes.isHidden():
                    notes.setFocus(Qt.FocusReason.OtherFocusReason)
            return
        rows = [
            row for row in self._page_controls.get(self._current_page, [])
            if row.isEnabled() and not row.isHidden()
        ]
        if current not in rows:
            return
        index = rows.index(current)
        if (
            self._current_page == self._pideck_page
            and current in (self._pideck_check_button, self._pideck_action_button)
        ):
            check_usable = (
                self._pideck_check_button.isEnabled() and not self._pideck_check_button.isHidden()
            )
            action_usable = (
                self._pideck_action_button.isEnabled() and not self._pideck_action_button.isHidden()
            )
            if key == Qt.Key.Key_Right and current is self._pideck_check_button and action_usable:
                self._pideck_action_button.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            if key == Qt.Key.Key_Left and current is self._pideck_action_button and check_usable:
                self._pideck_check_button.setFocus(Qt.FocusReason.OtherFocusReason)
                return
            if key == Qt.Key.Key_Left and current in (
                self._pideck_check_button, self._pideck_action_button,
            ):
                self._focus_selected_nav()
                return
            if key == Qt.Key.Key_Down:
                for candidate in rows:
                    if candidate not in (self._pideck_check_button, self._pideck_action_button):
                        candidate.setFocus(Qt.FocusReason.OtherFocusReason)
                        return
                return
            if key == Qt.Key.Key_Up:
                return
        if key == Qt.Key.Key_Up:
            if index > 0:
                rows[index - 1].setFocus(Qt.FocusReason.OtherFocusReason)
            elif (
                self._current_page == self._pideck_page
                and current is self._release_notes
                and self._pideck_row is not None
                and self._pideck_row.focusPolicy() is not Qt.FocusPolicy.NoFocus
            ):
                self._pideck_row.setFocus(Qt.FocusReason.OtherFocusReason)
        elif key == Qt.Key.Key_Down and index < len(rows) - 1:
            rows[index + 1].setFocus(Qt.FocusReason.OtherFocusReason)
        elif key == Qt.Key.Key_Left:
            self._focus_selected_nav()

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        """Implement deterministic D-pad navigation across the settings surface."""
        if event.type() == QEvent.Type.FocusOut and isinstance(watched, QWidget):
            self._prior_focus = watched
        if event.type() == QEvent.Type.FocusIn and watched in self._nav_buttons:
            focus_event = event
            index = self._nav_buttons.index(watched)
            prior = self._prior_focus
            intentional = isinstance(focus_event, QFocusEvent) and (
                focus_event.reason() is Qt.FocusReason.MouseFocusReason
                or focus_event.reason() is Qt.FocusReason.ShortcutFocusReason
                or (
                    focus_event.reason() in (
                        Qt.FocusReason.TabFocusReason,
                        Qt.FocusReason.BacktabFocusReason,
                    )
                    and prior in self._nav_buttons
                )
            )
            if intentional:
                self._select_page(index, focus_first=False)
            elif (
                index != self._current_page
                and self._pideck_page is not None
                and self._current_page == self._pideck_page
            ):
                # Qt reuses TabFocusReason when an About button is hidden; stay on About.
                call_soon(self, self._focus_first_page_control)
        if (
            event.type() == QEvent.Type.FocusIn
            and self._system_page is not None
            and isinstance(watched, QWidget)
            and watched in self._page_controls.get(self._system_page, [])
        ):
            self._system_scroll.ensureWidgetVisible(watched, 12, scaled(_SETTINGS_SCROLL_Y_MARGIN, current_scale(self)))
        if (
            event.type() == QEvent.Type.FocusIn
            and self._input_page is not None
            and isinstance(watched, QWidget)
            and watched in self._page_controls.get(self._input_page, [])
        ):
            self._input_scroll.ensureWidgetVisible(watched, 12, scaled(_SETTINGS_SCROLL_Y_MARGIN, current_scale(self)))
        if (
            event.type() == QEvent.Type.FocusIn
            and isinstance(watched, QWidget)
            and watched in self._page_controls.get(0, [])
        ):
            self._appearance_scroll.ensureWidgetVisible(watched, 12, scaled(_SETTINGS_SCROLL_Y_MARGIN, current_scale(self)))
        if (
            event.type() == QEvent.Type.FocusIn
            and self._pideck_page is not None
            and isinstance(watched, QWidget)
            and watched in self._page_controls.get(self._pideck_page, [])
        ):
            self._pideck_scroll.ensureWidgetVisible(watched, 12, scaled(_SETTINGS_SCROLL_Y_MARGIN, current_scale(self)))
        if event.type() != QEvent.Type.KeyPress:
            return super().eventFilter(watched, event)
        key_event = event
        if not isinstance(key_event, QKeyEvent):
            return super().eventFilter(watched, event)
        key = key_event.key()
        apps = getattr(self, "_apps", None)
        if apps is not None and apps.is_sorting and watched in self._page_controls.get(1, []):
            return apps.handle_sorting_key(key)
        if key == Qt.Key.Key_Escape:
            self.reject()
            return True
        if self._pideck_page is not None and watched in (
            self._pideck_check_button, self._pideck_action_button,
        ):
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
                self._handle_update_navigation(key)
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if watched is self._pideck_check_button:
                    self._request_pideck_check()
                else:
                    self._activate_pideck_update()
                return True
        if watched in self._nav_buttons:
            nav_index = self._nav_buttons.index(watched)
            if key == Qt.Key.Key_Left:
                return True
            if key == Qt.Key.Key_Down:
                if nav_index == len(self._nav_buttons) - 1:
                    self._set_active_nav(None)
                    self._back_button.setFocus(Qt.FocusReason.OtherFocusReason)
                    return True
                self._focus_nav(min(nav_index + 1, len(self._nav_buttons) - 1))
                return True
            if key == Qt.Key.Key_Up:
                self._focus_nav(max(nav_index - 1, 0))
                return True
            if key == Qt.Key.Key_Right:
                self._select_page(nav_index)
                self._focus_first_page_control()
                return True
        if watched is self._back_button:
            self._set_active_nav(None)
            if key == Qt.Key.Key_Up:
                self._focus_nav(len(self._nav_buttons) - 1)
                return True
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right):
                # Qt would otherwise move focus to an unstyled widget outside the D-pad navigation.
                return True
            return super().eventFilter(watched, event)
        controls = self._page_controls.get(self._current_page, [])
        if watched in controls:
            return super().eventFilter(watched, event)
        return super().eventFilter(watched, event)

    def _submit(self) -> None:
        """Emit the current settings for compatibility with direct callers."""
        update = self._build_update()
        if update is not None:
            self.settings_submitted.emit(update)

    def _emit_current_settings(self, *_: object) -> None:
        """Emit a valid settings update immediately after a control changes."""
        update = self._build_update()
        if update is not None:
            self.settings_changed.emit(update)

    def _build_update(self) -> SettingsUpdate | None:
        """Build the current typed update or show an inline validation error."""
        selected_applications = self._configuration.home.visible_applications or tuple(
            application.identifier for application in self._configuration.applications
        )
        self._clear_error()
        return SettingsUpdate(
            theme=self._theme_combo.currentData(),
            visible_applications=selected_applications,
            language=self._language,
            background=self._background_combo.currentData(),
            snowflakes=self._snowflakes_combo.currentData(),
        )

    def select_applications_page(self) -> None:
        """Show the Applications page and focus its first row."""
        self._select_page(1)

    def set_configuration(
        self, configuration: Configuration, statuses: tuple[CatalogItemStatus, ...] | None = None,
    ) -> None:
        """Refresh application rows after applications or their order changed."""
        self._configuration = configuration
        if statuses is not None:
            self._catalog_statuses = statuses
        self._apps.set_model(configuration, self._catalog_statuses or ())

    def set_catalog_statuses(self, statuses: tuple[CatalogItemStatus, ...]) -> None:
        """Refresh the install state of every supported application."""
        self.set_configuration(self._configuration, statuses)

    def set_application_busy(self, application_id: str | None, *, removing: bool = False) -> None:
        """Show or clear progress for an application being installed or removed."""
        self._apps.set_busy(application_id, removing=removing)

    def set_application_progress(self, application_id: str, progress: InstallProgress) -> None:
        """Render the latest progress of the running install or removal."""
        self._apps.set_progress(application_id, progress)

    @property
    def applications_page(self) -> ApplicationsPage:
        """Return the page that manages applications."""
        return self._apps

    def apply_theme_definition(self, theme: ThemeDefinition) -> None:
        """Apply a persisted theme change while the settings view remains open."""
        self._theme = theme
        apply_theme(self, theme, asset_root=self._asset_root)

    def show_fullscreen(self) -> None:
        """Open the settings surface fullscreen and focus its category rail."""
        present_fullscreen(self)
        self._nav_buttons[0].setFocus(Qt.FocusReason.OtherFocusReason)

    def hideEvent(self, event: QHideEvent) -> None:
        """Cancel pending fullscreen reasserts when settings closes."""
        cancel_fullscreen_reassert(self)
        super().hideEvent(event)

    def show_error(self, message: str) -> None:
        """Display a recoverable error inside the settings content area."""
        self._error_label.setText(message)
        self._error_label.setVisible(bool(message))

    def _clear_error(self) -> None:
        """Remove a previously shown error and its reserved space."""
        self._error_label.clear()
        self._error_label.hide()
