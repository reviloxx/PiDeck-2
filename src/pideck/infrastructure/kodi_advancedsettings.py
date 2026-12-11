"""Ensure Kodi advancedsettings disable the startup splash image."""

from __future__ import annotations

import logging
from pathlib import Path
import xml.etree.ElementTree as ET

_LOGGER = logging.getLogger(__name__)
_ADVANCEDSETTINGS = Path(".kodi") / "userdata" / "advancedsettings.xml"
_EMPTY = '<advancedsettings version="1.0">\n</advancedsettings>\n'


def configure_kodi_advancedsettings(*, home: Path | None = None) -> None:
    """Set ``<splash>false</splash>`` under ``userdata/advancedsettings.xml``.

    Creates the file when missing and preserves any other advanced settings.
    Also removes a leftover PiDeck ``media/splash.jpg`` override from older OTAs.
    Failures are logged and never raised.
    """
    root = home or Path.home()
    path = root / _ADVANCEDSETTINGS
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            text = path.read_text(encoding="utf-8")
        else:
            text = _EMPTY
        updated = _ensure_splash_disabled(text)
        if updated != text or not path.exists():
            path.write_text(updated, encoding="utf-8")
        _remove_legacy_splash_override(root)
    except OSError as error:
        _LOGGER.warning("Unable to configure Kodi advancedsettings at %s: %s", path, error)
        return
    except ET.ParseError as error:
        _LOGGER.warning("Unable to parse Kodi advancedsettings %s: %s", path, error)
        return
    _LOGGER.info("Disabled Kodi splash in %s", path)


def _remove_legacy_splash_override(home: Path) -> None:
    """Drop ``~/.kodi/media/splash.jpg`` left by the short-lived custom splash OTA."""
    splash = home / ".kodi" / "media" / "splash.jpg"
    try:
        splash.unlink(missing_ok=True)
    except OSError as error:
        _LOGGER.warning("Unable to remove legacy Kodi splash %s: %s", splash, error)


def _ensure_splash_disabled(text: str) -> str:
    """Return advancedsettings XML with splash disabled."""
    root = ET.fromstring(text)
    if root.tag != "advancedsettings":
        raise ET.ParseError(f"expected <advancedsettings> root, found <{root.tag}>")
    splash = root.find("splash")
    if splash is None:
        splash = ET.SubElement(root, "splash")
        splash.text = "false"
    elif (splash.text or "").strip().lower() == "false":
        return text
    else:
        splash.text = "false"
    return _serialize(root)


def _serialize(root: ET.Element) -> str:
    """Serialize advancedsettings with one top-level child per line."""
    version = root.attrib.get("version")
    opening = (
        f'<advancedsettings version="{version}">'
        if version is not None
        else "<advancedsettings>"
    )
    lines = [opening]
    for child in list(root):
        lines.append(f"  {ET.tostring(child, encoding='unicode')}")
    lines.append("</advancedsettings>")
    return "\n".join(lines) + "\n"
