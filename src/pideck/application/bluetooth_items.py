"""Derive the actions offered for one Bluetooth device, without Qt."""

from enum import StrEnum

from pideck.application.ports.bluetooth import BluetoothDevice


class BluetoothAction(StrEnum):
    """Actions offered in a Bluetooth device's options menu."""

    PAIR = "pair"
    CONNECT = "connect"
    DISCONNECT = "disconnect"


def available_actions(device: BluetoothDevice, *, busy: bool = False) -> tuple[BluetoothAction, ...]:
    """Return the actions offered for one Bluetooth device."""
    if busy:
        return ()
    if device.connected:
        return (BluetoothAction.DISCONNECT,)
    if device.paired:
        return (BluetoothAction.CONNECT,)
    return (BluetoothAction.PAIR,)
