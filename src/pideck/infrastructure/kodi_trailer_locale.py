"""Prefer German YouTube trailers in the Kodi movie library when locale is de."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request

_LOGGER = logging.getLogger(__name__)

_YOUTUBE_PLUGIN = "plugin://plugin.video.youtube/?action=play_video&videoid="
_GERMAN_MARKERS = ("deutsch", "german", " omU", "omu", "deu ", " de ")
_VIDEO_ID_RE = re.compile(r"[\"']videoId[\"']\s*:\s*[\"']([A-Za-z0-9_-]{11})[\"']")
_TITLE_RE = re.compile(r"[\"']title[\"']\s*:\s*[\"']([^\"'\\]*(?:\\.[^\"'\\]*)*)[\"']")


def configure_kodi_german_trailers(
    *,
    home: Path | None = None,
    language: str = "de",
    max_searches: int = 5,
) -> None:
    """Rewrite English-only YouTube movie trailers to a German search hit when possible.

    Safe no-op when language is not German, the library DB is missing, or the
    network/search fails. Never raises. Remembers checked trailer ids so launch
    stays cheap after the first pass.
    """
    if not language.lower().startswith("de"):
        return
    root = home or Path.home()
    database_dir = root / ".kodi" / "userdata" / "Database"
    stamp_path = (
        root
        / ".kodi"
        / "userdata"
        / "addon_data"
        / "service.pideck.trailer-audio"
        / "german-trailer-pass.json"
    )
    try:
        databases = sorted(database_dir.glob("MyVideos*.db"))
    except OSError as error:
        _LOGGER.warning("Unable to list Kodi video databases: %s", error)
        return
    if not databases:
        return
    path = databases[-1]
    checked = _load_stamp(stamp_path)
    try:
        with sqlite3.connect(path) as connection:
            rows = connection.execute("SELECT idMovie, c00, c19 FROM movie").fetchall()
            changed = 0
            searches = 0
            for movie_id, title, trailer in rows:
                if not isinstance(trailer, str) or "plugin.video.youtube" not in trailer:
                    continue
                video_id = _video_id_from_trailer(trailer)
                if not video_id:
                    continue
                stamp_key = f"{movie_id}:{video_id}"
                if stamp_key in checked:
                    continue
                if _trailer_looks_german(video_id):
                    checked[stamp_key] = "german"
                    continue
                if not isinstance(title, str) or not title.strip():
                    checked[stamp_key] = "skipped"
                    continue
                if searches >= max_searches:
                    break
                searches += 1
                german_id = _search_german_trailer(title.strip())
                if not german_id or german_id == video_id:
                    checked[stamp_key] = "no-german"
                    continue
                new_trailer = f"{_YOUTUBE_PLUGIN}{german_id}"
                connection.execute(
                    "UPDATE movie SET c19=? WHERE idMovie=?",
                    (new_trailer, movie_id),
                )
                changed += 1
                checked[stamp_key] = german_id
                checked[f"{movie_id}:{german_id}"] = "german"
                _LOGGER.info(
                    "Prefer German trailer for %r: %s → %s",
                    title,
                    video_id,
                    german_id,
                )
            if changed:
                connection.commit()
                _LOGGER.info("Updated %s German trailer URL(s) in %s", changed, path.name)
        _save_stamp(stamp_path, checked)
    except (OSError, sqlite3.Error, urllib.error.URLError, TimeoutError, ValueError) as error:
        _LOGGER.warning("Unable to prefer German Kodi trailers: %s", error)


def _load_stamp(path: Path) -> dict[str, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {str(key): str(value) for key, value in payload.items()}


def _save_stamp(path: Path, payload: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _video_id_from_trailer(trailer: str) -> str:
    match = re.search(r"(?:videoid|video_id)=([A-Za-z0-9_-]{11})", trailer, re.I)
    return match.group(1) if match else ""


def _trailer_looks_german(video_id: str) -> bool:
    title = _oembed_title(video_id)
    if not title:
        return False
    lowered = f" {title.lower()} "
    return any(marker in lowered for marker in _GERMAN_MARKERS)


def _oembed_title(video_id: str) -> str:
    url = (
        "https://www.youtube.com/oembed?format=json&url="
        + urllib.parse.quote(f"https://www.youtube.com/watch?v={video_id}", safe="")
    )
    try:
        with urllib.request.urlopen(url, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        return ""
    title = payload.get("title")
    return title if isinstance(title, str) else ""


def _search_german_trailer(title: str) -> str:
    query = f"{title} Trailer Deutsch"
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(query)
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.5",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        html = response.read().decode("utf-8", errors="replace")
    # Prefer a result whose nearby title text looks German.
    for match in _VIDEO_ID_RE.finditer(html):
        video_id = match.group(1)
        window = html[max(0, match.start() - 400) : match.end() + 800]
        titles = [m.group(1) for m in _TITLE_RE.finditer(window)]
        blob = " ".join(titles).lower()
        if any(marker.strip() in blob for marker in ("deutsch", "german")):
            return video_id
    # Fall back to the first search hit.
    first = _VIDEO_ID_RE.search(html)
    return first.group(1) if first else ""
