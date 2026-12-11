"""Verify PiDeck can seed the YouTube trailer add-on stack."""

from __future__ import annotations

import hashlib
from pathlib import Path
import zipfile

from pideck.infrastructure.kodi_youtube_addons import (
    _addon_ids_from_system,
    configure_kodi_youtube_addons,
)


def test_lists_youtube_stack_dirs(tmp_path: Path) -> None:
    system = tmp_path / "addons"
    for name in ("plugin.video.youtube", "script.module.requests", "other.addon"):
        (system / name).mkdir(parents=True)
    assert _addon_ids_from_system(system) == [
        "plugin.video.youtube",
        "script.module.requests",
    ]


def test_skips_when_user_addon_present(tmp_path: Path) -> None:
    home = tmp_path / "home"
    addon = home / ".kodi/addons/plugin.video.youtube"
    addon.mkdir(parents=True)
    (addon / "addon.xml").write_text('<addon id="plugin.video.youtube" />\n', encoding="utf-8")
    configure_kodi_youtube_addons(home=home, pin_file=tmp_path / "missing.env")
    assert (addon / "addon.xml").is_file()


def test_installs_from_pins(tmp_path: Path, monkeypatch) -> None:
    addon_id = "plugin.video.youtube"
    blob = tmp_path / "addon.zip"
    with zipfile.ZipFile(blob, "w") as archive:
        archive.writestr(f"{addon_id}/addon.xml", f'<addon id="{addon_id}" />\n')
    digest = hashlib.sha256(blob.read_bytes()).hexdigest()
    pins = tmp_path / "pins.env"
    pins.write_text(f"https://example.test/{addon_id}.zip {digest}\n", encoding="utf-8")

    def fake_urlopen(url, timeout=120):  # noqa: ANN001
        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return blob.read_bytes()

        assert str(url).endswith(f"{addon_id}.zip")
        return _Resp()

    monkeypatch.setattr(
        "pideck.infrastructure.kodi_youtube_addons.urllib.request.urlopen",
        fake_urlopen,
    )
    home = tmp_path / "home"
    configure_kodi_youtube_addons(home=home, pin_file=pins)
    assert (home / ".kodi/addons" / addon_id / "addon.xml").is_file()
