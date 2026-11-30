"""Apply catalog/Settings refresh policies around application sessions."""

from __future__ import annotations

import logging
from collections.abc import Callable

from pideck.application.ports.display import DisplayGateway, SessionDisplayOverride
from pideck.domain.configuration import ApplicationDefinition, RefreshRatePolicy

_LOGGER = logging.getLogger(__name__)

RefreshPolicyForApp = Callable[[ApplicationDefinition], RefreshRatePolicy]


class SessionRefreshController:
    """Modeset refresh rate for a launch, then restore the desktop mode."""

    def __init__(
        self,
        gateway: DisplayGateway,
        policy_for: RefreshPolicyForApp,
    ) -> None:
        """Create a controller with display gateway and per-app policy lookup."""
        self._gateway = gateway
        self._policy_for = policy_for
        self._override: SessionDisplayOverride | None = None

    def apply(self, application: ApplicationDefinition) -> None:
        """Apply the effective refresh policy for *application*."""
        policy = self._policy_for(application)
        try:
            self._override = self._gateway.apply_session_refresh(policy)
        except Exception:
            _LOGGER.warning(
                "Session refresh apply failed for %s",
                application.identifier,
                exc_info=True,
            )
            self._override = None

    def restore(self) -> None:
        """Restore the saved or previous mode after the application exits."""
        override = self._override
        self._override = None
        try:
            self._gateway.restore_session_refresh(override)
        except Exception:
            _LOGGER.warning("Session refresh restore failed", exc_info=True)
