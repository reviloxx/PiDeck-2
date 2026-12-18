"""Load the fonts shipped with a release, so they arrive with application updates."""

import logging
from pathlib import Path

from PySide6.QtGui import QFontDatabase

_LOGGER = logging.getLogger(__name__)
_loaded: set[Path] = set()


def load_shipped_fonts(asset_root: Path) -> None:
    """Register every font below ``assets/fonts`` once; themes fall back to DejaVu Sans."""
    for path in sorted((asset_root.resolve().parent / "assets" / "fonts").rglob("*.ttf")):
        if path in _loaded:
            continue
        if QFontDatabase.addApplicationFont(str(path)) < 0:
            _LOGGER.warning("Unable to load font path=%s", path)
            continue
        _loaded.add(path)
