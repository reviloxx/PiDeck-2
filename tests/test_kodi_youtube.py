"""Verify PiDeck hardens plugin.video.youtube against GVS HTTP 403 stalls."""

from __future__ import annotations

from pathlib import Path

from pideck.infrastructure.kodi_youtube import (
    _ANDROID_BLOCK_NEW,
    _ANDROID_BLOCK_OLD,
    _ANDROID_VR_BLOCK_OLD,
    configure_kodi_youtube,
)

_VR_SNIPPET = (
    "        'android_vr': {\n"
    "            '_id': {\n"
    "                'client_id': 28,\n"
    "                'client_name': 'ANDROID_VR',\n"
    "            },\n"
    + _ANDROID_VR_BLOCK_OLD
    + "\n"
    "        },\n"
)


def test_patches_android_adaptive_and_settings(tmp_path: Path) -> None:
    request = (
        tmp_path
        / ".kodi/addons/plugin.video.youtube/resources/lib/youtube_plugin/youtube/client/request_client.py"
    )
    request.parent.mkdir(parents=True)
    request.write_text(
        "prefix\n" + _ANDROID_BLOCK_OLD + "\n" + _VR_SNIPPET + "suffix\n",
        encoding="utf-8",
    )
    cache = request.parent / "__pycache__"
    cache.mkdir()
    (cache / "request_client.cpython-313.pyc").write_bytes(b"stale")

    settings = tmp_path / ".kodi/userdata/addon_data/plugin.video.youtube/settings.xml"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        '<?xml version="1.0"?>\n<settings version="2">\n'
        '    <setting id="kodion.default_player.fallback_video" default="true">false</setting>\n'
        '    <setting id="youtube.http.stream_redirect" default="true">false</setting>\n'
        '    <setting id="youtube.language" default="true">en</setting>\n'
        '    <setting id="youtube.region" default="true">US</setting>\n'
        '    <setting id="|end_settings_marker|">true</setting>\n'
        "</settings>\n",
        encoding="utf-8",
    )

    configure_kodi_youtube(home=tmp_path)

    text = request.read_text(encoding="utf-8")
    assert "PiDeck: ANDROID adaptive URLs 403" in text
    assert "PiDeck: ANDROID_VR adaptive" in text
    assert "_use_adaptive': False" in text
    assert _ANDROID_BLOCK_OLD not in text
    assert _ANDROID_VR_BLOCK_OLD not in text
    assert not cache.exists()

    settings_text = settings.read_text(encoding="utf-8")
    assert ">true</setting>" in settings_text
    assert 'id="kodion.default_player.fallback_video"' in settings_text
    assert (
        '<setting id="kodion.default_player.fallback_video" default="true">true</setting>'
        in settings_text
    )
    assert (
        '<setting id="youtube.http.stream_redirect" default="true">true</setting>'
        in settings_text
    )
    assert '<setting id="youtube.language" default="true">de</setting>' in settings_text
    assert '<setting id="youtube.region" default="true">DE</setting>' in settings_text


def test_idempotent_when_already_patched(tmp_path: Path) -> None:
    request = (
        tmp_path
        / ".kodi/addons/plugin.video.youtube/resources/lib/youtube_plugin/youtube/client/request_client.py"
    )
    request.parent.mkdir(parents=True)
    request.write_text(_ANDROID_BLOCK_NEW, encoding="utf-8")
    configure_kodi_youtube(home=tmp_path)
    assert request.read_text(encoding="utf-8") == _ANDROID_BLOCK_NEW


def test_missing_addon_is_noop(tmp_path: Path) -> None:
    configure_kodi_youtube(home=tmp_path)
