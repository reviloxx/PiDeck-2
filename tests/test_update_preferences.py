"""Tests for the beta update-rail preference file."""

from pathlib import Path

from pideck.infrastructure.update_preferences import UpdatePreferences


def test_missing_file_defaults_to_production(tmp_path: Path) -> None:
    """Absent updates.yaml means beta is off."""
    assert UpdatePreferences(tmp_path / "updates.yaml").load() is False


def test_round_trip_beta_preference(tmp_path: Path) -> None:
    """Beta preference survives an atomic save and reload."""
    path = tmp_path / "updates.yaml"
    preferences = UpdatePreferences(path)
    preferences.save(True)
    assert path.read_text(encoding="utf-8") == "version: 1\nbeta: true\n"
    assert preferences.load() is True
    preferences.save(False)
    assert preferences.load() is False


def test_invalid_file_defaults_to_production(tmp_path: Path) -> None:
    """Corrupt preference files do not enable beta."""
    path = tmp_path / "updates.yaml"
    path.write_text("not: yaml: [[\n", encoding="utf-8")
    assert UpdatePreferences(path).load() is False
    path.write_text("version: 2\nbeta: true\n", encoding="utf-8")
    assert UpdatePreferences(path).load() is False
