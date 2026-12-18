"""Action menu for one Bluetooth device."""

from PySide6.QtWidgets import QBoxLayout, QWidget

from pideck.application.bluetooth_items import BluetoothAction
from pideck.application.ports.bluetooth import BluetoothDevice
from pideck.domain.theme import ThemeDefinition

from .actions_dialog import ActionsDialog
from .localization import tr


def device_state_label(device: BluetoothDevice, language: str) -> str:
    """Return the localized Connected / Paired / Available label for a device."""
    if device.connected:
        return tr(language, "bluetooth_connected")
    if device.paired:
        return tr(language, "bluetooth_paired")
    return tr(language, "bluetooth_available")


class BluetoothActionsDialog(ActionsDialog[BluetoothAction]):
    """List the actions available for one Bluetooth device."""

    def __init__(
        self, device: BluetoothDevice, actions: tuple[BluetoothAction, ...], theme: ThemeDefinition,
        language: str, parent: QWidget,
    ) -> None:
        """Build the menu with the connection state of the device."""
        super().__init__(device.name, actions, theme, language, parent)
        self.set_details(device)

    def _build_details(self, layout: QBoxLayout) -> None:
        self.state = self._detail_label(layout)

    def _action_text(self, action: BluetoothAction) -> str:
        return tr(self._language, f"bluetooth_{action.value}")

    def _action_value(self, action: BluetoothAction) -> str:
        return action.value

    def set_details(self, device: BluetoothDevice) -> None:
        """Refresh the device identity and connection state line."""
        self.clear_status()
        self.setWindowTitle(device.name)
        self.title.setText(device.name)
        self.state.setText(device_state_label(device, self._language))
