"""Remove the retired Kodi HDMI stereo-switching trailer service on OTA."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3

_LOGGER = logging.getLogger(__name__)
_ADDON_ID = "service.pideck.trailer-audio"
_HELPER_NAME = "pideck-hdmi-mode"


def configure_kodi_trailer_audio(*, home: Path | None = None, seed: Path | None = None) -> None:
    """Disable and delete the retired trailer-audio addon from the user tree.

    Stereo YouTube trailers now stay on surround via Fixed 5.1 + stereoupmix.
    ``seed`` is accepted for call-site compatibility and ignored.
    Failures are logged and never raised.
    """
    del seed  # retired install path — OTA only uninstalls
    root = home or Path.home()
    _remove_addon_dir(root)
    _disable_addon(root)
    _remove_hdmi_mode_helper(root)


def _remove_addon_dir(home: Path) -> None:
    addon_dir = home / ".kodi" / "addons" / _ADDON_ID
    if not addon_dir.exists():
        return
    try:
        shutil.rmtree(addon_dir)
        _LOGGER.info("Removed retired Kodi trailer-audio addon at %s", addon_dir)
    except OSError as error:
        _LOGGER.warning("Unable to remove Kodi trailer-audio addon: %s", error)


def _disable_addon(home: Path) -> None:
    database_dir = home / ".kodi" / "userdata" / "Database"
    try:
        databases = sorted(database_dir.glob("Addons*.db"))
    except OSError as error:
        _LOGGER.warning("Unable to list Kodi addon databases: %s", error)
        return
    if not databases:
        return
    path = databases[-1]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with sqlite3.connect(path) as connection:
            row = connection.execute(
                "SELECT enabled FROM installed WHERE addonID=?",
                (_ADDON_ID,),
            ).fetchone()
            if row is None:
                return
            if row[0] != 0:
                connection.execute(
                    "UPDATE installed SET enabled=0, lastUpdated=? WHERE addonID=?",
                    (now, _ADDON_ID),
                )
                connection.commit()
                _LOGGER.info("Disabled %s in %s", _ADDON_ID, path.name)
    except sqlite3.Error as error:
        _LOGGER.warning("Unable to disable %s in %s: %s", _ADDON_ID, path, error)


def _remove_hdmi_mode_helper(home: Path) -> None:
    """Drop the trailer-only helper; Settings still switches HDMI via Pulse APIs."""
    destination = home / ".local" / "bin" / _HELPER_NAME
    try:
        if destination.is_file():
            destination.unlink()
            _LOGGER.info("Removed %s", destination)
    except OSError as error:
        _LOGGER.warning("Unable to remove %s: %s", destination, error)
