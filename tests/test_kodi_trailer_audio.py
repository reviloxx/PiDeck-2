"""Verify PiDeck retires the Kodi YouTube trailer HDMI stereo service."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pideck.infrastructure.kodi_trailer_audio import configure_kodi_trailer_audio


def test_removes_addon_and_helper(tmp_path: Path) -> None:
    """Kodi launch deletes the retired service addon and pideck-hdmi-mode helper."""
    addon = tmp_path / ".kodi/addons/service.pideck.trailer-audio"
    addon.mkdir(parents=True)
    (addon / "addon.xml").write_text('<addon id="service.pideck.trailer-audio" />\n', encoding="utf-8")
    (addon / "service.py").write_text("# retired\n", encoding="utf-8")
    helper = tmp_path / ".local/bin/pideck-hdmi-mode"
    helper.parent.mkdir(parents=True)
    helper.write_text("#!/bin/bash\n", encoding="utf-8")
    helper.chmod(0o755)

    configure_kodi_trailer_audio(home=tmp_path)

    assert not addon.exists()
    assert not helper.exists()


def test_leaves_other_addons_alone(tmp_path: Path) -> None:
    """Uninstall only touches the trailer-audio addon directory."""
    other = tmp_path / ".kodi/addons/plugin.video.youtube"
    other.mkdir(parents=True)
    (other / "addon.xml").write_text("<addon id='youtube' />\n", encoding="utf-8")
    configure_kodi_trailer_audio(home=tmp_path)
    assert (other / "addon.xml").read_text(encoding="utf-8") == "<addon id='youtube' />\n"


def test_disables_addon_in_existing_database(tmp_path: Path) -> None:
    """When Addons*.db lists the service, OTA forces it disabled."""
    database_dir = tmp_path / ".kodi/userdata/Database"
    database_dir.mkdir(parents=True)
    db_path = database_dir / "Addons33.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE installed ("
            "addonID TEXT PRIMARY KEY, enabled INTEGER, installDate TEXT, "
            "lastUpdated TEXT, lastUsed TEXT, origin TEXT, disabledReason INTEGER)"
        )
        connection.execute(
            "INSERT INTO installed VALUES (?, 1, '2020-01-01 00:00:00', "
            "'2020-01-01 00:00:00', NULL, '', 0)",
            ("service.pideck.trailer-audio",),
        )
        connection.commit()

    configure_kodi_trailer_audio(home=tmp_path)

    with sqlite3.connect(db_path) as connection:
        enabled = connection.execute(
            "SELECT enabled FROM installed WHERE addonID=?",
            ("service.pideck.trailer-audio",),
        ).fetchone()
    assert enabled == (0,)
