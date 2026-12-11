"""Synthesize key presses for DRM/GBM sessions through ``/dev/uinput``.

PiDeck images already load ``uinput`` and ship the Steam Link udev rule that
grants the ``input`` group access to ``/dev/uinput``. The session user is in
that group, so this adapter needs neither root nor X11.
"""

from __future__ import annotations

import logging
import time

from pideck.application.ports.keyboard import VirtualKey

_LOGGER = logging.getLogger(__name__)

# Linux input event codes (include/uapi/linux/input-event-codes.h).
_KEY_CODES = {
    VirtualKey.UP: 103,
    VirtualKey.DOWN: 108,
    VirtualKey.LEFT: 105,
    VirtualKey.RIGHT: 106,
    VirtualKey.RETURN: 28,
    VirtualKey.ESCAPE: 1,
    VirtualKey.BACKSPACE: 14,
    VirtualKey.MEDIA_PLAY: 200,
    VirtualKey.MEDIA_PAUSE: 201,
    VirtualKey.MEDIA_PLAY_PAUSE: 164,
    VirtualKey.MEDIA_STOP: 166,
    VirtualKey.MEDIA_REWIND: 168,
    VirtualKey.MEDIA_FAST_FORWARD: 208,
}


class UinputKeyInjector:
    """Send complete key presses to the seat via a virtual keyboard device."""

    def __init__(self) -> None:
        """Defer opening ``/dev/uinput`` until the first key press."""
        self._device = None
        self._unavailable = False

    def tap(self, key: VirtualKey) -> None:
        """Press and release one key; unavailable devices are logged once."""
        device = self._connect()
        if device is None:
            return
        code = _KEY_CODES.get(key)
        if code is None:
            _LOGGER.warning("uinput has no mapping for key %s", key.value)
            return
        try:
            device.write("EV_KEY", code, 1)
            device.syn()
            time.sleep(0.02)
            device.write("EV_KEY", code, 0)
            device.syn()
        except OSError as error:
            _LOGGER.warning("uinput rejected key %s: %s", key.value, error)

    def close(self) -> None:
        """Destroy the virtual keyboard if it was created."""
        device = self._device
        self._device = None
        if device is None:
            return
        try:
            device.close()
        except OSError as error:
            _LOGGER.warning("Unable to close uinput keyboard: %s", error)

    def _connect(self):  # noqa: ANN202 — evdev type is optional at runtime
        """Open a virtual keyboard once; remember permanent failures."""
        if self._device is not None or self._unavailable:
            return self._device
        try:
            from evdev import ecodes, uinput
        except ImportError as error:
            return self._disable(f"python3-evdev is unavailable: {error}")
        capabilities = {
            ecodes.EV_KEY: sorted(set(_KEY_CODES.values())),
        }
        try:
            self._device = uinput.UInput(
                capabilities,
                name="PiDeck remote keyboard",
                bustype=ecodes.BUS_VIRTUAL,
            )
        except OSError as error:
            return self._disable(f"Unable to open /dev/uinput: {error}")
        return self._device

    def _disable(self, reason: str) -> None:
        """Stop retrying after a permanent failure."""
        _LOGGER.warning("DRM remote key forwarding unavailable: %s", reason)
        self._unavailable = True
        return None
