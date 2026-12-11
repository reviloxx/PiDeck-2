"""Helpers for listing refresh rates at a fixed display resolution."""

from __future__ import annotations

from pideck.application.ports.display import DisplayMode


def is_integer_rate(rate: str) -> bool:
    """Return True when *rate* parses as a whole number (e.g. ``60.00``)."""
    try:
        return float(rate).is_integer()
    except ValueError:
        return False


def rates_for_resolution(modes: tuple[DisplayMode, ...], resolution: str) -> tuple[str, ...]:
    """Return unique integer refresh-rate strings for *resolution*, highest first."""
    rates = {
        mode.rate
        for mode in modes
        if mode.resolution == resolution and is_integer_rate(mode.rate)
    }
    return tuple(sorted(rates, key=_rate_value, reverse=True))


def highest_integer_rate(modes: tuple[DisplayMode, ...], resolution: str) -> str | None:
    """Return the highest integer refresh rate for *resolution*, or ``None``."""
    rates = rates_for_resolution(modes, resolution)
    return rates[0] if rates else None


def _rate_value(rate: str) -> float:
    """Parse an XRandR rate string; unknown values sort as zero."""
    try:
        return float(rate)
    except ValueError:
        return 0.0
