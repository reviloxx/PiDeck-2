"""Install the Kodi service that switches HDMI stereo for YouTube trailers."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
import shutil
import sqlite3

_LOGGER = logging.getLogger(__name__)
_ADDON_ID = "service.pideck.trailer-audio"
# Editable checkout: <repo>/src/pideck/infrastructure → <repo>/assets
# Installed release: <prefix>/python/pideck/infrastructure → <prefix>/assets
_SEED = Path(__file__).resolve().parents[3] / "assets" / "app-defaults" / "kodi" / _ADDON_ID
_HELPER_NAME = "pideck-hdmi-mode"


def configure_kodi_trailer_audio(
    *,
    home: Path | None = None,
    seed: Path | None = None,
) -> None:
    """Install/update the trailer-audio addon, helper CLI, and enable the service.

    Overwrites PiDeck-managed files on every Kodi launch so OTA updates apply.
    Failures are logged and never raised.
    """
    root = home or Path.home()
    source = seed or _SEED
    if not source.is_dir():
        _LOGGER.warning("Trailer audio seed missing at %s", source)
        return
    addon_dir = root / ".kodi" / "addons" / _ADDON_ID
    try:
        addon_dir.mkdir(parents=True, exist_ok=True)
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(source)
            destination = addon_dir / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, destination)
        _LOGGER.info("Installed Kodi trailer-audio addon at %s", addon_dir)
    except OSError as error:
        _LOGGER.warning("Unable to install Kodi trailer-audio addon: %s", error)
        return
    _install_hdmi_mode_helper(root)
    _enable_addon(root)


def _python_path() -> str:
    """Return the PYTHONPATH directory that contains the ``pideck`` package."""
    current = Path("/usr/lib/pideck/current/python")
    if (current / "pideck").is_dir():
        return str(current)
    # Editable / bundled layout: .../python/pideck/infrastructure → .../python
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pideck").is_dir():
        return str(candidate)
    return str(Path(__file__).resolve().parents[3] / "src")


def _install_hdmi_mode_helper(home: Path) -> None:
    """Write ``~/.local/bin/pideck-hdmi-mode`` pointing at the installed package."""
    destination = home / ".local" / "bin" / _HELPER_NAME
    pythonpath = _python_path()
    script = (
        "#!/bin/bash\n"
        f"# Managed by PiDeck — temporary HDMI mode for Kodi YouTube trailers.\n"
        "set -euo pipefail\n"
        'export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"\n'
        f'export PYTHONPATH="{pythonpath}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
        'export LC_ALL=C\n'
        'exec /usr/bin/python3 -m pideck.infrastructure.hdmi_mode "$@"\n'
    )
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(script, encoding="utf-8")
        destination.chmod(0o755)
        _LOGGER.info("Installed %s", destination)
    except OSError as error:
        _LOGGER.warning("Unable to install %s: %s", destination, error)


def _enable_addon(home: Path) -> None:
    """Mark the service enabled in the newest Kodi Addons*.db when present."""
    database_dir = home / ".kodi" / "userdata" / "Database"
    try:
        databases = sorted(database_dir.glob("Addons*.db"))
    except OSError as error:
        _LOGGER.warning("Unable to list Kodi addon databases: %s", error)
        return
    if not databases:
        _LOGGER.info("No Kodi Addons database yet; trailer-audio enable deferred")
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
                connection.execute(
                    "INSERT INTO installed"
                    "(addonID, enabled, installDate, lastUpdated, lastUsed, origin, disabledReason) "
                    "VALUES (?, 1, ?, ?, NULL, '', 0)",
                    (_ADDON_ID, now, now),
                )
            elif row[0] != 1:
                connection.execute(
                    "UPDATE installed SET enabled=1, lastUpdated=? WHERE addonID=?",
                    (now, _ADDON_ID),
                )
            connection.commit()
        _LOGGER.info("Enabled %s in %s", _ADDON_ID, path.name)
    except sqlite3.Error as error:
        _LOGGER.warning("Unable to enable %s in %s: %s", _ADDON_ID, path, error)
