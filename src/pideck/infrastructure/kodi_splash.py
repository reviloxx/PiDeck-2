"""Install PiDeck's version-free Kodi splash under ~/.kodi/media."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil

_LOGGER = logging.getLogger(__name__)
_SPLASH_NAME = "splash.jpg"
# Editable checkout: <repo>/src/pideck/infrastructure → <repo>/assets
# Installed release: <prefix>/python/pideck/infrastructure → <prefix>/assets
_SEED = (
    Path(__file__).resolve().parents[3]
    / "assets"
    / "app-defaults"
    / "kodi"
    / "media"
    / _SPLASH_NAME
)


def configure_kodi_splash(*, home: Path | None = None, seed: Path | None = None) -> None:
    """Copy PiDeck's splash into ``home/.kodi/media`` so it overrides the package art.

    Overwrites on every launch so OTA updates apply. Failures are logged and
    never raised.
    """
    source = seed or _SEED
    destination = (home or Path.home()) / ".kodi" / "media" / _SPLASH_NAME
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
    except OSError as error:
        _LOGGER.warning("Unable to install Kodi splash %s: %s", destination, error)
        return
    _LOGGER.info("Installed Kodi splash at %s", destination)
