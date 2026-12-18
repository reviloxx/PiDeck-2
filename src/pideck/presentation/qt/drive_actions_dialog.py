"""Action menu for one drive in Settings > Drives."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QBoxLayout, QWidget

from pideck.application.drive_items import DriveAction
from pideck.application.ports.storage import Drive
from pideck.domain.theme import ThemeDefinition

from .actions_dialog import ActionsDialog
from .localization import tr


def format_size(size: int) -> str:
    """Format a byte count with decimal units as drive vendors label them."""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1000
    return f"{value:.1f} TB"


class DriveActionsDialog(ActionsDialog[DriveAction]):
    """List the actions available for one drive."""

    def __init__(
        self,
        drive: Drive,
        actions: tuple[DriveAction, ...],
        theme: ThemeDefinition,
        language: str,
        parent: QWidget,
        *,
        shared: bool = False,
        share_name: str | None = None,
        share_url: str | None = None,
    ) -> None:
        """Build the menu with the mount and share state of the drive."""
        super().__init__(drive.label, actions, theme, language, parent)
        self.set_details(drive, shared=shared, share_name=share_name, share_url=share_url)

    def _build_details(self, layout: QBoxLayout) -> None:
        self.summary = self._detail_label(layout)
        self.mount_state = self._detail_label(layout)
        self.share_state = self._detail_label(layout)
        self.share_url_label = self._detail_label(layout)
        self.share_url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def _action_text(self, action: DriveAction) -> str:
        return tr(self._language, f"action_{action.value}")

    def _action_value(self, action: DriveAction) -> str:
        return action.value

    def set_details(
        self,
        drive: Drive,
        *,
        shared: bool = False,
        share_name: str | None = None,
        share_url: str | None = None,
    ) -> None:
        """Refresh the drive identity and mount/share detail lines."""
        self.clear_status()
        self.setWindowTitle(drive.label)
        self.title.setText(drive.label)
        self.summary.setText(f"{format_size(drive.size)} · {drive.filesystem}")
        if drive.mounted and drive.mountpoint:
            self.mount_state.setText(tr(self._language, "drives_state_mounted", path=drive.mountpoint))
        else:
            self.mount_state.setText(tr(self._language, "drives_state_unmounted"))
        share = tr(self._language, "drives_state_shared", name=share_name) if shared and share_name else ""
        url = share_url if share and share_url else ""
        for label, text in ((self.share_state, share), (self.share_url_label, url)):
            label.setText(text)
            label.setVisible(bool(text))
