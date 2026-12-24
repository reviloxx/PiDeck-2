"""Recover Raspberry Pi HDMI audio when the display wakes after PulseAudio started.

A vc4 HDMI sound card cannot be opened while no display is connected. PulseAudio
then drops the card and does not look again when the display appears. It does
probe a card again after its playback device was closed by a writer, so opening
and closing that device is enough. Other sound drivers are never touched.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from pideck.application.ports.audio import AudioError, HdmiAudioMode
from pideck.infrastructure.audio_preferences import SavedAudioPreferences

_LOGGER = logging.getLogger(__name__)
_PROC_CARDS = Path("/proc/asound/cards")
_SOUND_DEVICES = Path("/dev/snd")
_VC4_CARD = re.compile(r"^\s*(\d+)\s+\[[^\]]*\]:\s+vc4-hdmi\s+-\s", re.MULTILINE)
_RETRY_SECONDS = 3.0
_RETRY_LIMIT_SECONDS = 30.0


def vc4_card_indices() -> tuple[int, ...]:
    """Return the ALSA indices of Raspberry Pi HDMI cards; empty on other hardware."""
    try:
        text = _PROC_CARDS.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ()
    return tuple(int(index) for index in _VC4_CARD.findall(text))


def reprobe(index: int) -> bool:
    """Make PulseAudio probe a card again; False while it has no display or is busy."""
    try:
        descriptor = os.open(
            _SOUND_DEVICES / f"pcmC{index}D0p",
            os.O_WRONLY | os.O_NONBLOCK | os.O_CLOEXEC,
        )
    except OSError:
        return False
    os.close(descriptor)
    return True


class _RecoverableGateway(Protocol):
    def recover_missing_hdmi(self) -> bool: ...

    def apply_preferences(self, *, default: str | None, hdmi_mode: HdmiAudioMode) -> None: ...


class HdmiAudioRestorer:
    """Apply saved audio preferences at startup and after a late display wake-up."""

    def __init__(
        self,
        gateway: _RecoverableGateway,
        load_preferences: Callable[[], SavedAudioPreferences],
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Bind the audio gateway and the loader for the saved preferences."""
        self._gateway = gateway
        self._load_preferences = load_preferences
        self._sleep = sleep
        self._lock = threading.Lock()

    def _apply(self) -> None:
        saved = self._load_preferences()
        self._gateway.apply_preferences(default=saved.default, hdmi_mode=saved.hdmi_mode)

    def restore(self) -> None:
        """Apply the preferences, on a Raspberry Pi retrying while HDMI is missing."""
        attempts = 1
        if vc4_card_indices():
            attempts += int(_RETRY_LIMIT_SECONDS / _RETRY_SECONDS)
        for attempt in range(attempts):
            if attempt:
                self._sleep(_RETRY_SECONDS)
            try:
                with self._lock:
                    self._apply()
                return
            except AudioError as error:
                failure = error
        _LOGGER.warning("Unable to restore HDMI audio preferences: %s", failure)

    def recover(self) -> None:
        """Bring back a missing HDMI sink; leave working audio alone."""
        try:
            with self._lock:
                if self._gateway.recover_missing_hdmi():
                    self._apply()
        except AudioError as error:
            _LOGGER.warning("Unable to recover HDMI audio: %s", error)

    def restore_async(self) -> None:
        """Run ``restore`` off the UI thread."""
        threading.Thread(target=self.restore, name="pideck-audio-restore", daemon=True).start()

    def display_recovered(self) -> None:
        """Run ``recover`` in the background after a display appeared (Raspberry Pi only)."""
        if vc4_card_indices():
            threading.Thread(target=self.recover, name="pideck-audio-recover", daemon=True).start()
