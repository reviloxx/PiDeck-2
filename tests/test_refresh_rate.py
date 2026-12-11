"""Tests for refresh-rate listing and DisplayGateway.set_refresh_rate."""

from __future__ import annotations

from pathlib import Path

import pytest

from pideck.application.ports.display import DisplayError, DisplayMode, DisplayOutput
from pideck.application.refresh_rate import (
    highest_integer_rate,
    is_integer_rate,
    rates_for_resolution,
)
from pideck.infrastructure.x11_display import DisplayPreferences, X11DisplayGateway


_MODES_1080 = (
    DisplayMode("1920x1080", "60.00"),
    DisplayMode("1920x1080", "50.00"),
    DisplayMode("1920x1080", "59.94"),
    DisplayMode("1920x1080", "24.00"),
    DisplayMode("1280x720", "60.00"),
)


def test_rates_for_resolution_sorted_descending() -> None:
    """Unique integer rates at one resolution are returned highest-first."""
    assert rates_for_resolution(_MODES_1080, "1920x1080") == ("60.00", "50.00", "24.00")
    assert rates_for_resolution(_MODES_1080, "1280x720") == ("60.00",)
    assert rates_for_resolution(_MODES_1080, "3840x2160") == ()


def test_is_integer_rate() -> None:
    """Whole-number XRandR rates count; NTSC fractions do not."""
    assert is_integer_rate("60.00")
    assert is_integer_rate("50")
    assert not is_integer_rate("59.94")
    assert not is_integer_rate("23.98")
    assert not is_integer_rate("bogus")


def test_highest_integer_rate() -> None:
    """Highest integer rate helper returns the top sorted rate or None."""
    assert highest_integer_rate(_MODES_1080, "1920x1080") == "60.00"
    assert highest_integer_rate(_MODES_1080, "3840x2160") is None


def test_set_refresh_rate_keeps_resolution_and_persists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """set_refresh_rate modesets the same resolution and writes display.yaml."""
    preferences = DisplayPreferences(tmp_path / "display.yaml")
    gateway = X11DisplayGateway(preferences)
    applied: list[tuple[str, DisplayMode]] = []

    def fake_inspect() -> tuple[DisplayOutput, ...]:
        current = preferences.load().get("HDMI-1", DisplayMode("1920x1080", "60.00"))
        return (DisplayOutput("HDMI-1", current, _MODES_1080),)

    def fake_apply(output: str, mode: DisplayMode, *, primary: bool = False) -> None:
        applied.append((output, mode))
        preferences.save(output, mode)

    monkeypatch.setattr(gateway, "_inspect", fake_inspect)
    monkeypatch.setattr(gateway, "_apply", fake_apply)
    monkeypatch.setattr(gateway, "primary_name", lambda: "HDMI-1")
    monkeypatch.setattr(gateway, "_change_in_progress", lambda: False)

    result = gateway.set_refresh_rate("50.00")
    assert result == DisplayMode("1920x1080", "50.00")
    assert applied == [("HDMI-1", DisplayMode("1920x1080", "50.00"))]
    assert preferences.load() == {"HDMI-1": DisplayMode("1920x1080", "50.00")}


def test_set_refresh_rate_noops_when_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Unknown rates leave the current mode untouched."""
    preferences = DisplayPreferences(tmp_path / "display.yaml")
    gateway = X11DisplayGateway(preferences)
    applied: list[DisplayMode] = []

    monkeypatch.setattr(
        gateway,
        "_inspect",
        lambda: (DisplayOutput("HDMI-1", DisplayMode("1920x1080", "60.00"), _MODES_1080),),
    )
    monkeypatch.setattr(gateway, "_apply", lambda *args, **kwargs: applied.append(args[1]))
    monkeypatch.setattr(gateway, "primary_name", lambda: "HDMI-1")
    monkeypatch.setattr(gateway, "_change_in_progress", lambda: False)

    assert gateway.set_refresh_rate("120.00") == DisplayMode("1920x1080", "60.00")
    assert applied == []
    assert preferences.load() == {}


def test_set_refresh_rate_noops_when_change_in_progress(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Settings begin() transaction blocks overlay rate changes."""
    preferences = DisplayPreferences(tmp_path / "display.yaml")
    gateway = X11DisplayGateway(preferences)
    applied: list[DisplayMode] = []

    monkeypatch.setattr(
        gateway,
        "_inspect",
        lambda: (DisplayOutput("HDMI-1", DisplayMode("1920x1080", "60.00"), _MODES_1080),),
    )
    monkeypatch.setattr(gateway, "_apply", lambda *args, **kwargs: applied.append(args[1]))
    monkeypatch.setattr(gateway, "primary_name", lambda: "HDMI-1")
    monkeypatch.setattr(gateway, "_change_in_progress", lambda: True)

    assert gateway.set_refresh_rate("50.00") == DisplayMode("1920x1080", "60.00")
    assert applied == []


def test_set_refresh_rate_raises_when_no_outputs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing outputs surface as DisplayError."""
    gateway = X11DisplayGateway(DisplayPreferences(tmp_path / "display.yaml"))
    monkeypatch.setattr(gateway, "_change_in_progress", lambda: False)

    def boom() -> tuple[DisplayOutput, ...]:
        raise DisplayError("No configurable active X11 displays were found", code="no_outputs")

    monkeypatch.setattr(gateway, "_inspect", boom)
    with pytest.raises(DisplayError):
        gateway.set_refresh_rate("50.00")
