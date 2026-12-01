"""Helpers for listing refresh rates at a fixed display resolution."""

from __future__ import annotations

from pideck.application.ports.display import DisplayMode


def rates_for_resolution(modes: tuple[DisplayMode, ...], resolution: str) -> tuple[str, ...]:
    """Return unique refresh-rate strings for *resolution*, highest first."""
    rates = {mode.rate for mode in modes if mode.resolution == resolution}
    return tuple(sorted(rates, key=_rate_value, reverse=True))


def _rate_value(rate: str) -> float:
    """Parse an XRandR rate string; unknown values sort as zero."""
    try:
        return float(rate)
    except ValueError:
        return 0.0
