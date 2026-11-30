"""Select an XRandR mode for a session refresh-rate policy."""

from __future__ import annotations

from pideck.application.ports.display import DisplayMode
from pideck.domain.configuration import RefreshRateKind, RefreshRatePolicy


def select_refresh_mode(
    current: DisplayMode,
    modes: tuple[DisplayMode, ...],
    policy: RefreshRatePolicy,
) -> DisplayMode | None:
    """Return a same-resolution mode for *policy*, or ``None`` when nothing changes."""
    if policy.kind is RefreshRateKind.HOLD:
        return None
    candidates = tuple(mode for mode in modes if mode.resolution == current.resolution)
    if not candidates:
        return None
    if policy.kind is RefreshRateKind.PREFER_50:
        chosen = _prefer_rate(candidates, 50.0)
    elif policy.kind is RefreshRateKind.PREFER_MAX:
        chosen = max(candidates, key=_rate_value)
    elif policy.kind is RefreshRateKind.EXACT:
        assert policy.rate is not None
        chosen = next((mode for mode in candidates if mode.rate == policy.rate), None)
        if chosen is None:
            try:
                target = float(policy.rate)
            except ValueError:
                return None
            chosen = _prefer_rate(candidates, target)
    else:
        return None
    if chosen is None or chosen == current:
        return None
    return chosen


def rates_for_resolution(modes: tuple[DisplayMode, ...], resolution: str) -> tuple[str, ...]:
    """Return unique refresh-rate strings for *resolution*, highest first."""
    rates = {mode.rate for mode in modes if mode.resolution == resolution}
    return tuple(sorted(rates, key=_rate_value, reverse=True))


def _prefer_rate(candidates: tuple[DisplayMode, ...], target: float) -> DisplayMode | None:
    """Pick the candidate whose numeric rate equals *target*, if any."""
    for mode in candidates:
        if abs(_rate_value(mode) - target) < 0.01:
            return mode
    return None


def _rate_value(mode: DisplayMode | str) -> float:
    """Parse an XRandR rate string; unknown values sort as zero."""
    raw = mode.rate if isinstance(mode, DisplayMode) else mode
    try:
        return float(raw)
    except ValueError:
        return 0.0
