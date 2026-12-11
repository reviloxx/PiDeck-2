"""Install pinned plugin.video.youtube (+ deps) into the user Kodi addons tree."""

from __future__ import annotations

import hashlib
import io
import logging
from pathlib import Path
import shutil
import urllib.error
import urllib.request
import zipfile

_LOGGER = logging.getLogger(__name__)

_SEED = Path(__file__).resolve().parents[3] / "assets" / "app-defaults" / "kodi" / "kodi-youtube-addons.env"
_YOUTUBE_ID = "plugin.video.youtube"


def configure_kodi_youtube_addons(
    *,
    home: Path | None = None,
    pin_file: Path | None = None,
) -> None:
    """Ensure the YouTube trailer add-on stack is present under ``~/.kodi/addons``.

    Downloads pinned Omega zips when missing. Failures are logged and never raised.
    """
    root = home or Path.home()
    pins_path = pin_file or _SEED
    addon_root = root / ".kodi" / "addons"
    # Prefer the system image copy when present (no network).
    system = Path("/usr/share/kodi/addons") / _YOUTUBE_ID
    user = addon_root / _YOUTUBE_ID
    try:
        if user.is_dir() and (user / "addon.xml").is_file():
            _LOGGER.info("YouTube add-on already present at %s", user)
            return
        if system.is_dir() and (system / "addon.xml").is_file():
            addon_root.mkdir(parents=True, exist_ok=True)
            for name in _addon_ids_from_system(system.parent):
                source = system.parent / name
                destination = addon_root / name
                if destination.exists() or not source.is_dir():
                    continue
                shutil.copytree(source, destination)
            _LOGGER.info("Copied YouTube trailer add-ons from %s", system.parent)
            return
        if not pins_path.is_file():
            _LOGGER.info("YouTube add-on pins missing at %s; skip", pins_path)
            return
        addon_root.mkdir(parents=True, exist_ok=True)
        for url, sha256 in _load_pins(pins_path):
            _install_zip(url, sha256, addon_root)
        _LOGGER.info("Installed YouTube trailer add-ons into %s", addon_root)
    except (OSError, ValueError, zipfile.BadZipFile, urllib.error.URLError) as error:
        _LOGGER.warning("Unable to install YouTube trailer add-ons: %s", error)


def _addon_ids_from_system(addons_dir: Path) -> list[str]:
    """Return YouTube stack directory names present next to plugin.video.youtube."""
    wanted = {
        "plugin.video.youtube",
        "script.module.requests",
        "script.module.inputstreamhelper",
        "script.module.certifi",
        "script.module.chardet",
        "script.module.idna",
        "script.module.urllib3",
    }
    return sorted(name for name in wanted if (addons_dir / name).is_dir())


def _load_pins(path: Path) -> list[tuple[str, str]]:
    pins: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2:
            raise ValueError(f"Invalid YouTube add-on pin: {raw!r}")
        url, sha256 = parts[0], parts[1]
        if not url.startswith("https://") or len(sha256) != 64:
            raise ValueError(f"Invalid YouTube add-on pin: {raw!r}")
        pins.append((url, sha256))
    if not pins:
        raise ValueError("No YouTube add-on pins configured")
    return pins


def _install_zip(url: str, sha256: str, destination: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise ValueError(f"Checksum mismatch for {url}: {digest}")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if any(name.startswith("/") or ".." in Path(name).parts for name in archive.namelist()):
            raise ValueError(f"Unsafe path in {url}")
        archive.extractall(destination)
