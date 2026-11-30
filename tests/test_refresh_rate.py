"""Refresh-rate policy selection, store merge, and session hand-over."""

from __future__ import annotations

from pathlib import Path

from pideck.application.catalog import (
    catalog_refresh_policies,
    effective_refresh_policy,
)
from pideck.application.ports.display import DisplayMode, DisplayOutput, SessionDisplayOverride
from pideck.application.refresh_rate import rates_for_resolution, select_refresh_mode
from pideck.application.session import ApplicationSessionService, LaunchStatus, SessionState
from pideck.domain.configuration import ApplicationDefinition, RefreshRateKind, RefreshRatePolicy
from pideck.infrastructure.config.catalog import load_catalog
from pideck.infrastructure.process import SubprocessLaunchError
from pideck.infrastructure.refresh_policies import RefreshPolicyStore
from pideck.infrastructure.session.refresh import SessionRefreshController
from tests.test_application_session import FakeSupervisor, RecordingObserver

ROOT = Path(__file__).resolve().parents[1]

_MODES_1080 = (
    DisplayMode("1920x1080", "60.00"),
    DisplayMode("1920x1080", "50.00"),
    DisplayMode("1920x1080", "59.94"),
    DisplayMode("1920x1080", "24.00"),
    DisplayMode("1280x720", "60.00"),
)


def test_select_prefer_50_and_max() -> None:
    """prefer-50 and prefer-max pick same-resolution modes only."""
    current = DisplayMode("1920x1080", "60.00")
    assert select_refresh_mode(current, _MODES_1080, RefreshRatePolicy.prefer_50()) == DisplayMode(
        "1920x1080", "50.00",
    )
    assert select_refresh_mode(current, _MODES_1080, RefreshRatePolicy.prefer_max()) is None
    assert select_refresh_mode(
        DisplayMode("1920x1080", "50.00"),
        _MODES_1080,
        RefreshRatePolicy.prefer_max(),
    ) == DisplayMode("1920x1080", "60.00")


def test_select_exact_and_hold_and_missing() -> None:
    """Exact rates match by string or numeric equality; hold and missing no-op."""
    current = DisplayMode("1920x1080", "60.00")
    assert select_refresh_mode(current, _MODES_1080, RefreshRatePolicy.hold()) is None
    assert select_refresh_mode(
        current, _MODES_1080, RefreshRatePolicy.exact("59.94"),
    ) == DisplayMode("1920x1080", "59.94")
    assert select_refresh_mode(
        current, _MODES_1080, RefreshRatePolicy.exact("50"),
    ) == DisplayMode("1920x1080", "50.00")
    assert select_refresh_mode(
        current, _MODES_1080, RefreshRatePolicy.exact("120.00"),
    ) is None
    assert select_refresh_mode(
        current,
        (DisplayMode("1280x720", "50.00"),),
        RefreshRatePolicy.prefer_50(),
    ) is None


def test_rates_for_resolution_sorted_descending() -> None:
    """UI rate lists are unique and highest-first."""
    assert rates_for_resolution(_MODES_1080, "1920x1080") == ("60.00", "59.94", "50.00", "24.00")


def test_catalog_refresh_defaults() -> None:
    """Bundled catalog declares browser, game, and Kodi refresh policies."""
    policies = catalog_refresh_policies(load_catalog(ROOT / "assets/catalog/applications.yaml"))
    assert policies["chrome"].kind is RefreshRateKind.PREFER_50
    assert policies["youtube"].kind is RefreshRateKind.PREFER_50
    assert policies["steam-link"].kind is RefreshRateKind.PREFER_MAX
    assert policies["moonlight"].kind is RefreshRateKind.PREFER_MAX
    assert policies["kodi"].kind is RefreshRateKind.HOLD
    assert "remote-support" not in policies


def test_effective_policy_prefers_browser_override(tmp_path: Path) -> None:
    """Settings browser override wins for browser ids only."""
    catalog = {
        "chrome": RefreshRatePolicy.prefer_50(),
        "steam-link": RefreshRatePolicy.prefer_max(),
    }
    assert effective_refresh_policy(
        "chrome", catalog_policies=catalog, browsers_override=None,
    ) == RefreshRatePolicy.prefer_50()
    assert effective_refresh_policy(
        "chrome",
        catalog_policies=catalog,
        browsers_override=RefreshRatePolicy.hold(),
    ) == RefreshRatePolicy.hold()
    assert effective_refresh_policy(
        "steam-link",
        catalog_policies=catalog,
        browsers_override=RefreshRatePolicy.hold(),
    ) == RefreshRatePolicy.prefer_max()
    assert effective_refresh_policy(
        "unknown", catalog_policies=catalog, browsers_override=RefreshRatePolicy.exact("50.00"),
    ) == RefreshRatePolicy.hold()


def test_refresh_policy_store_round_trip(tmp_path: Path) -> None:
    """refresh-policies.yaml keeps an explicit browsers override."""
    store = RefreshPolicyStore(tmp_path / "refresh-policies.yaml")
    assert store.load_browsers() is None
    store.save_browsers(RefreshRatePolicy.exact("50.00"))
    assert store.load_browsers() == RefreshRatePolicy.exact("50.00")
    store.save_browsers(None)
    assert store.load_browsers() is None
    assert "browsers" not in (tmp_path / "refresh-policies.yaml").read_text(encoding="utf-8")


class _DisplayGateway:
    """Capture session refresh apply/restore calls."""

    def __init__(self) -> None:
        self.applied: list[RefreshRatePolicy] = []
        self.restored: list[SessionDisplayOverride | None] = []
        self.override = SessionDisplayOverride("HDMI-1", DisplayMode("1920x1080", "60.00"))

    def apply_session_refresh(self, policy: RefreshRatePolicy) -> SessionDisplayOverride | None:
        self.applied.append(policy)
        return self.override if policy.kind is not RefreshRateKind.HOLD else None

    def restore_session_refresh(self, override: SessionDisplayOverride | None) -> None:
        self.restored.append(override)


def test_session_applies_and_restores_refresh_on_success() -> None:
    """Refresh hand-over mirrors compositor: apply on start, restore on exit."""
    display = _DisplayGateway()
    observer = RecordingObserver()
    supervisor = FakeSupervisor()
    chrome = ApplicationDefinition("chrome", "Chrome", "google-chrome-stable")
    service = ApplicationSessionService(
        supervisor,
        observer,
        refresh_resource=SessionRefreshController(
            display,  # type: ignore[arg-type]
            lambda _app: RefreshRatePolicy.prefer_50(),
        ),
    )
    result = service.request_launch(chrome)
    assert result.status is LaunchStatus.STARTED
    assert display.applied == [RefreshRatePolicy.prefer_50()]
    token = next(iter(supervisor.handles))
    supervisor.emit(token, 0)
    assert service.snapshot.state is SessionState.IDLE
    assert display.restored == [display.override]


def test_session_restores_refresh_when_launch_fails() -> None:
    """A failed start still restores any applied refresh override."""
    display = _DisplayGateway()

    class Boom(FakeSupervisor):
        def start(self, command, token, on_exit):
            raise SubprocessLaunchError("unable to start")

    observer = RecordingObserver()
    chrome = ApplicationDefinition("chrome", "Chrome", "google-chrome-stable")
    service = ApplicationSessionService(
        Boom(),
        observer,
        refresh_resource=SessionRefreshController(
            display,  # type: ignore[arg-type]
            lambda _app: RefreshRatePolicy.prefer_50(),
        ),
    )
    result = service.request_launch(chrome)
    assert result.status is LaunchStatus.FAILED
    assert display.applied == [RefreshRatePolicy.prefer_50()]
    assert display.restored == [display.override]


def test_catalog_refresh_does_not_enter_parser_application_keys() -> None:
    """refresh is catalog-only and never part of ApplicationDefinition serialization surface."""
    entry = next(
        item
        for item in load_catalog(ROOT / "assets/catalog/applications.yaml")
        if item.identifier == "chrome"
    )
    assert entry.refresh_policy == RefreshRatePolicy.prefer_50()
    assert not hasattr(entry.application, "refresh_policy")
