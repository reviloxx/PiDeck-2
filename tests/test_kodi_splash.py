"""Verify PiDeck installs a custom Kodi splash under ~/.kodi/media."""

from pathlib import Path

from pideck.infrastructure.kodi_splash import configure_kodi_splash

SEED = Path(__file__).resolve().parents[1] / "assets/app-defaults/kodi/media/splash.jpg"


def test_installs_splash_under_kodi_media(tmp_path: Path) -> None:
    """Kodi launch copies the seed splash to ~/.kodi/media/splash.jpg."""
    configure_kodi_splash(home=tmp_path, seed=SEED)
    path = tmp_path / ".kodi/media/splash.jpg"
    assert path.is_file()
    assert path.read_bytes() == SEED.read_bytes()


def test_overwrites_existing_splash(tmp_path: Path) -> None:
    """Managed splash is refreshed on each launch."""
    destination = tmp_path / ".kodi/media/splash.jpg"
    destination.parent.mkdir(parents=True)
    destination.write_bytes(b"stale")

    configure_kodi_splash(home=tmp_path, seed=SEED)

    assert destination.read_bytes() == SEED.read_bytes()
