"""Harden plugin.video.youtube against GVS HTTP 403 stalls on trailers."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import shutil

_LOGGER = logging.getLogger(__name__)

_ADDON_ID = "plugin.video.youtube"
_REQUEST_CLIENT = (
    Path(".kodi")
    / "addons"
    / _ADDON_ID
    / "resources"
    / "lib"
    / "youtube_plugin"
    / "youtube"
    / "client"
    / "request_client.py"
)
_SETTINGS = Path(".kodi") / "userdata" / "addon_data" / _ADDON_ID / "settings.xml"
_PATCH_MARKER = "PiDeck: ANDROID adaptive URLs 403"

# ANDROID (client 3 / android_testsuite_params) adaptive ranges 403 after ~60s.
_ANDROID_BLOCK_OLD = """        'android_testsuite_params': {
            '_id': {
                'client_id': 3,
                'client_name': 'ANDROID',
                'client_version': '20.10.38',
                'android_sdk_version': '32',
                'os_name': 'Android',
                'os_version': '15',
                'package_id': 'com.google.android.youtube',
                'platform': 'MOBILE',
            },
            '_auth_type': False,
            '_use_subtitles': 'optional',"""

_ANDROID_BLOCK_NEW = """        'android_testsuite_params': {
            '_id': {
                'client_id': 3,
                'client_name': 'ANDROID',
                'client_version': '20.10.38',
                'android_sdk_version': '32',
                'os_name': 'Android',
                'os_version': '15',
                'package_id': 'com.google.android.youtube',
                'platform': 'MOBILE',
            },
            '_auth_type': False,
            '_use_adaptive': False,  # PiDeck: ANDROID adaptive URLs 403 after ~60s
            '_use_subtitles': 'optional',"""

_SETTINGS_VALUES = {
    "kodion.default_player.fallback_video": "true",
    "youtube.http.stream_redirect": "true",
}


def configure_kodi_youtube(*, home: Path | None = None) -> None:
    """Patch YouTube client profiles and settings for reliable trailer streams.

    Failures are logged and never raised. Safe to call when the addon is absent.
    """
    root = home or Path.home()
    try:
        _patch_request_client(root)
        _patch_settings(root)
    except OSError as error:
        _LOGGER.warning("Unable to configure Kodi YouTube: %s", error)


def _patch_request_client(home: Path) -> None:
    path = home / _REQUEST_CLIENT
    if not path.is_file():
        _LOGGER.info("YouTube request_client missing at %s; skip 403 patch", path)
        return
    text = path.read_text(encoding="utf-8")
    if _PATCH_MARKER in text:
        _LOGGER.info("YouTube ANDROID adaptive patch already present")
    elif _ANDROID_BLOCK_OLD in text:
        path.write_text(text.replace(_ANDROID_BLOCK_OLD, _ANDROID_BLOCK_NEW, 1), encoding="utf-8")
        _LOGGER.info("Patched YouTube android_testsuite_params _use_adaptive=False")
    else:
        _LOGGER.warning(
            "YouTube request_client layout changed; ANDROID 403 patch not applied (%s)",
            path,
        )
        return
    # Drop bytecode so the patched module is loaded on next Kodi start.
    cache = path.parent / "__pycache__"
    if cache.is_dir():
        shutil.rmtree(cache, ignore_errors=True)


def _patch_settings(home: Path) -> None:
    path = home / _SETTINGS
    if not path.is_file():
        _LOGGER.info("YouTube settings missing at %s; skip", path)
        return
    original = path.read_text(encoding="utf-8")
    updated = original
    for setting_id, value in _SETTINGS_VALUES.items():
        pattern = rf'(<setting id="{re.escape(setting_id)}"[^>]*>)([^<]*)(</setting>)'
        if not re.search(pattern, updated):
            _LOGGER.warning("YouTube setting %s missing; skip", setting_id)
            continue
        updated = re.sub(pattern, rf"\g<1>{value}\g<3>", updated, count=1)
    if updated == original:
        return
    path.write_text(updated, encoding="utf-8")
    _LOGGER.info("Updated YouTube playback settings at %s", path)
