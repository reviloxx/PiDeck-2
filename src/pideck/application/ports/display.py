"""Display modes and operations independent of the settings presentation."""

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from pideck.domain.configuration import RefreshRatePolicy


class DisplayError(Exception):
    """Report an unavailable display backend or failed mode operation.

    Optional ``code`` is a stable key for UI localization (e.g. ``no_outputs``).
    """

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class DisplayMode:
    """Identify one supported resolution and refresh rate."""

    resolution: str
    rate: str


@dataclass(frozen=True, slots=True)
class DisplayOutput:
    """Describe a connected, active output and its supported modes."""

    name: str
    current: DisplayMode
    modes: tuple[DisplayMode, ...]


@dataclass(frozen=True, slots=True)
class SessionDisplayOverride:
    """Remember the mode active before a non-persistent session refresh change."""

    output: str
    previous: DisplayMode


@runtime_checkable
class DisplayChange(Protocol):
    """Represent a temporary display change guarded by a rollback watchdog."""

    @property
    def deadline(self) -> float:
        """Return the monotonic confirmation deadline."""
        ...

    def confirm(self) -> None:
        """Keep and persist the new mode, or restore it on failure."""
        ...

    def cancel(self) -> None:
        """Restore the prior mode and wait for the watchdog result."""
        ...


class DisplayGateway(Protocol):
    """Inspect X11 outputs and start a temporary, guarded mode change."""

    def inspect(self) -> tuple[DisplayOutput, ...]:
        """Return active outputs and their supported modes."""
        ...

    def begin(self, output: str, mode: DisplayMode) -> DisplayChange:
        """Temporarily apply a validated mode with an independent rollback."""
        ...

    def get_brightness(self) -> int:
        """Return the persisted software brightness percent (10–100)."""
        ...

    def set_brightness(self, percent: int) -> None:
        """Apply and persist whole-screen software brightness for connected outputs."""
        ...

    def apply_session_refresh(self, policy: RefreshRatePolicy) -> SessionDisplayOverride | None:
        """Temporarily apply a refresh policy without persisting or confirming."""
        ...

    def restore_session_refresh(self, override: SessionDisplayOverride | None) -> None:
        """Restore the saved desktop mode, or *override.previous* when unsaved."""
        ...
