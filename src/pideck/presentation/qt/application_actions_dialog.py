"""Action menu for one application in Settings > Applications.

Choosing an action closes the menu; moving continues in the list itself.
"""

from PySide6.QtWidgets import QBoxLayout, QWidget

from pideck.application.application_items import ApplicationAction
from pideck.domain.theme import ThemeDefinition

from .actions_dialog import ActionsDialog
from .localization import tr


class ApplicationActionsDialog(ActionsDialog[ApplicationAction]):
    """List the actions available for one application."""

    closes_on_choice = True

    def __init__(
        self, name: str, actions: tuple[ApplicationAction, ...], theme: ThemeDefinition,
        language: str, parent: QWidget, *, description: str = "",
    ) -> None:
        """Build the menu with an optional description of the application."""
        super().__init__(name, actions, theme, language, parent)
        self.description.setText(description)
        self.description.setVisible(bool(description))

    def _build_details(self, layout: QBoxLayout) -> None:
        self.description = self._detail_label(layout, "settings_description")

    def _action_text(self, action: ApplicationAction) -> str:
        return tr(self._language, f"action_{action.value}")

    def _action_value(self, action: ApplicationAction) -> str:
        return action.value
