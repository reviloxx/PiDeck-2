"""Verify PiDeck re-enables the Kodi startup splash via advancedsettings.xml."""

from pathlib import Path

from pideck.infrastructure.kodi_advancedsettings import configure_kodi_advancedsettings


def test_creates_advancedsettings_with_splash_enabled(tmp_path: Path) -> None:
    """Kodi launch writes advancedsettings.xml with splash true."""
    configure_kodi_advancedsettings(home=tmp_path)
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    text = path.read_text(encoding="utf-8")
    assert "<splash>true</splash>" in text
    assert 'version="1.0"' in text


def test_forces_splash_true_without_dropping_other_settings(tmp_path: Path) -> None:
    """Existing advancedsettings keep other keys; splash is forced on."""
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    path.parent.mkdir(parents=True)
    path.write_text(
        '<advancedsettings version="1.0">\n'
        "  <splash>false</splash>\n"
        "  <video>\n"
        "    <busydialogdelayms>500</busydialogdelayms>\n"
        "  </video>\n"
        "</advancedsettings>\n",
        encoding="utf-8",
    )

    configure_kodi_advancedsettings(home=tmp_path)

    text = path.read_text(encoding="utf-8")
    assert "<splash>true</splash>" in text
    assert "<busydialogdelayms>500</busydialogdelayms>" in text
    assert "<splash>false</splash>" not in text


def test_noop_when_splash_already_enabled(tmp_path: Path) -> None:
    """Already-enabled splash leaves the file bytes unchanged."""
    path = tmp_path / ".kodi/userdata/advancedsettings.xml"
    path.parent.mkdir(parents=True)
    original = (
        '<advancedsettings version="1.0">\n'
        "  <splash>true</splash>\n"
        "</advancedsettings>\n"
    )
    path.write_text(original, encoding="utf-8")

    configure_kodi_advancedsettings(home=tmp_path)

    assert path.read_text(encoding="utf-8") == original
