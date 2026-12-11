"""Ensure Kodi advancedsettings keep the startup splash enabled."""

from __future__ import annotations

import logging
from pathlib import Path
import xml.etree.ElementTree as ET

_LOGGER = logging.getLogger(__name__)
_ADVANCEDSETTINGS = Path(".kodi") / "userdata" / "advancedsettings.xml"
_EMPTY = '<advancedsettings version="1.0">\n</advancedsettings>\n'


def configure_kodi_advancedsettings(*, home: Path | None = None) -> None:
    """Set ``<splash>true</splash>`` under ``userdata/advancedsettings.xml``.

    Creates the file when missing and preserves any other advanced settings.
    Clears the splash-off flag written by v0.6.58 so the custom splash image
    is shown again. Failures are logged and never raised.
    """
    path = (home or Path.home()) / _ADVANCEDSETTINGS
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            text = path.read_text(encoding="utf-8")
        else:
            text = _EMPTY
        updated = _ensure_splash_enabled(text)
        if updated == text and path.exists():
            return
        path.write_text(updated, encoding="utf-8")
    except OSError as error:
        _LOGGER.warning("Unable to configure Kodi advancedsettings at %s: %s", path, error)
        return
    except ET.ParseError as error:
        _LOGGER.warning("Unable to parse Kodi advancedsettings %s: %s", path, error)
        return
    _LOGGER.info("Enabled Kodi splash in %s", path)


def _ensure_splash_enabled(text: str) -> str:
    """Return advancedsettings XML with splash enabled."""
    root = ET.fromstring(text)
    if root.tag != "advancedsettings":
        raise ET.ParseError(f"expected <advancedsettings> root, found <{root.tag}>")
    splash = root.find("splash")
    if splash is None:
        splash = ET.SubElement(root, "splash")
        splash.text = "true"
    elif (splash.text or "").strip().lower() == "true":
        return text
    else:
        splash.text = "true"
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
