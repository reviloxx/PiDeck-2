"""Prefer German YouTube trailers in the Kodi library when locale is de."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from pideck.infrastructure.kodi_trailer_locale import configure_kodi_german_trailers


def _movie_db(home: Path) -> Path:
    database = home / ".kodi/userdata/Database"
    database.mkdir(parents=True)
    path = database / "MyVideos131.db"
    with sqlite3.connect(path) as connection:
        connection.execute(
            "CREATE TABLE movie (idMovie INTEGER PRIMARY KEY, c00 TEXT, c19 TEXT)"
        )
        connection.execute(
            "INSERT INTO movie VALUES (1, 'Resident Evil', "
            "'plugin://plugin.video.youtube/?action=play_video&videoid=SJPu1spHqfk')"
        )
        connection.commit()
    return path


def test_noop_for_non_german_language(tmp_path: Path) -> None:
    path = _movie_db(tmp_path)
    configure_kodi_german_trailers(home=tmp_path, language="en")
    with sqlite3.connect(path) as connection:
        trailer = connection.execute("SELECT c19 FROM movie").fetchone()[0]
    assert "SJPu1spHqfk" in trailer


def test_rewrites_english_trailer_when_german_search_hits(
    tmp_path: Path, monkeypatch
) -> None:
    path = _movie_db(tmp_path)
    monkeypatch.setattr(
        "pideck.infrastructure.kodi_trailer_locale._trailer_looks_german",
        lambda _video_id: False,
    )
    monkeypatch.setattr(
        "pideck.infrastructure.kodi_trailer_locale._search_german_trailer",
        lambda _title: "KoRLG1qLE5E",
    )
    configure_kodi_german_trailers(home=tmp_path, language="de")
    with sqlite3.connect(path) as connection:
        trailer = connection.execute("SELECT c19 FROM movie").fetchone()[0]
    assert "KoRLG1qLE5E" in trailer
    stamp = (
        tmp_path
        / ".kodi/userdata/addon_data/service.pideck.trailer-audio/german-trailer-pass.json"
    )
    assert stamp.is_file()
