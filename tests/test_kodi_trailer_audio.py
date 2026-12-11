"""Verify PiDeck installs the Kodi YouTube trailer HDMI stereo service."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pideck.infrastructure.kodi_trailer_audio import configure_kodi_trailer_audio

SEED = Path(__file__).resolve().parents[1] / "assets/app-defaults/kodi/service.pideck.trailer-audio"


def test_installs_addon_and_helper(tmp_path: Path) -> None:
    """Kodi launch copies the service addon and writes pideck-hdmi-mode."""
    configure_kodi_trailer_audio(home=tmp_path, seed=SEED)

    addon = tmp_path / ".kodi/addons/service.pideck.trailer-audio"
    assert (addon / "addon.xml").is_file()
    assert (addon / "service.py").is_file()
    assert 'id="service.pideck.trailer-audio"' in (addon / "addon.xml").read_text(encoding="utf-8")
    assert "TrailerAudioService" in (addon / "service.py").read_text(encoding="utf-8")

    helper = tmp_path / ".local/bin/pideck-hdmi-mode"
    assert helper.is_file()
    assert helper.stat().st_mode & 0o111
    text = helper.read_text(encoding="utf-8")
    assert "pideck.infrastructure.hdmi_mode" in text


def test_overwrites_managed_addon_files(tmp_path: Path) -> None:
    """OTA refreshes managed trailer-audio files without touching other addons."""
    addon = tmp_path / ".kodi/addons/service.pideck.trailer-audio"
    addon.mkdir(parents=True)
    (addon / "addon.xml").write_text("<addon />\n", encoding="utf-8")
    other = tmp_path / ".kodi/addons/plugin.video.youtube"
    other.mkdir(parents=True)
    (other / "addon.xml").write_text("<addon id='youtube' />\n", encoding="utf-8")

    configure_kodi_trailer_audio(home=tmp_path, seed=SEED)

    assert 'version="1.5.3"' in (addon / "addon.xml").read_text(encoding="utf-8")
    assert (other / "addon.xml").read_text(encoding="utf-8") == "<addon id='youtube' />\n"


def test_youtube_path_markers_cover_plugin_and_cdn() -> None:
    """Trailer detection must match plugin URLs and resolved googlevideo streams."""
    import importlib.util
    import sys
    from types import ModuleType

    xbmc = ModuleType("xbmc")
    xbmc.LOGINFO = 0
    xbmc.LOGERROR = 1
    xbmc.LOGWARNING = 2
    xbmc.log = lambda *_a, **_k: None
    xbmc.Monitor = object
    xbmc.Player = object
    xbmc.getInfoLabel = lambda *_a, **_k: ""
    xbmc.executeJSONRPC = lambda *_a, **_k: "{}"
    xbmc.sleep = lambda *_a, **_k: None
    sys.modules["xbmc"] = xbmc

    path = SEED / "service.py"
    spec = importlib.util.spec_from_file_location("trailer_audio_service", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module._is_youtube_path(
        "plugin://plugin.video.youtube/play/?video_id=skiD2oYeCJY"
    )
    assert module._is_youtube_path(
        "plugin://plugin.video.youtube/?action=play_video&videoid=Bp4ouxXN0yo"
    )
    assert module._is_youtube_path(
        "https://rr1---sn-abc.googlevideo.com/videoplayback?id=1"
    )
    assert not module._is_youtube_path("/home/pideck/Movies/Film.mkv")
    assert not module._is_youtube_path("")
    assert module._is_trailer_title("RESIDENT EVIL – Official Teaser Trailer (4K)")
    assert module._is_trailer_title("RESIDENT EVIL Trailer 2 German Deutsch (2026)")
    assert not module._is_trailer_title("Resident Evil")
    assert 'version="1.5.3"' in (SEED / "addon.xml").read_text(encoding="utf-8")


def test_enables_addon_in_existing_database(tmp_path: Path) -> None:
    """When Addons*.db exists, the service is inserted or forced enabled."""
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
            "INSERT INTO installed VALUES (?, 0, '2020-01-01 00:00:00', "
            "'2020-01-01 00:00:00', NULL, '', 0)",
            ("service.pideck.trailer-audio",),
        )
        connection.commit()

    configure_kodi_trailer_audio(home=tmp_path, seed=SEED)

    with sqlite3.connect(db_path) as connection:
        enabled = connection.execute(
            "SELECT enabled FROM installed WHERE addonID=?",
            ("service.pideck.trailer-audio",),
        ).fetchone()
    assert enabled == (1,)
