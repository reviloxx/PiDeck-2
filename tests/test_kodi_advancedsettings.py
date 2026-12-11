"""Verify PiDeck disables the Kodi startup splash via advancedsettings.xml."""

from pathlib import Path

from pideck.infrastructure.kodi_advancedsettings import configure_kodi_advancedsettings


def test_creates_advancedsettings_with_splash_disabled(tmp_path: Path) -> None:
    """Kodi launch writes advancedsettings.xml with splash false."""
    configure_kodi_advancedsettings(home=tmp_path)
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    text = path.read_text(encoding="utf-8")
    assert "<splash>false</splash>" in text
    assert 'version="1.0"' in text


def test_forces_splash_false_without_dropping_other_settings(tmp_path: Path) -> None:
    """Existing advancedsettings keep other keys; splash is forced off."""
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    path.parent.mkdir(parents=True)
    path.write_text(
        '<advancedsettings version="1.0">\n'
        "  <splash>true</splash>\n"
        "  <video>\n"
        "    <busydialogdelayms>500</busydialogdelayms>\n"
        "  </video>\n"
        "</advancedsettings>\n",
        encoding="utf-8",
    )

    configure_kodi_advancedsettings(home=tmp_path)

    text = path.read_text(encoding="utf-8")
    assert "<splash>false</splash>" in text
    assert "<busydialogdelayms>500</busydialogdelayms>" in text
    assert "<splash>true</splash>" not in text


def test_noop_when_splash_already_disabled(tmp_path: Path) -> None:
    """Already-disabled splash leaves the file bytes unchanged."""
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    path.parent.mkdir(parents=True)
    original = (
        '<advancedsettings version="1.0">\n'
        "  <splash>false</splash>\n"
        "</advancedsettings>\n"
    )
    path.write_text(original, encoding="utf-8")

    configure_kodi_advancedsettings(home=tmp_path)

    assert path.read_text(encoding="utf-8") == original


def test_removes_legacy_media_splash_override(tmp_path: Path) -> None:
    """Older OTAs left ~/.kodi/media/splash.jpg; that file is deleted."""
    splash = tmp_path / ".kodi/media/splash.jpg"
    splash.parent.mkdir(parents=True)
    splash.write_bytes(b"legacy")

    configure_kodi_advancedsettings(home=tmp_path)

    assert not splash.exists()

