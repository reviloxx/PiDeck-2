"""Tests for Raspberry Pi DRM/GBM Kodi launch rewriting."""

from pathlib import Path

from pideck.application.ports.process import ProcessCommand
from pideck.application.session import ApplicationSessionService, SessionState
from pideck.domain.configuration import ApplicationDefinition
from pideck.infrastructure.kodi_drm import (
    apply_kodi_launch_command,
    drm_kodi_session_state_present,
    kodi_drm_state_path,
    kodi_drm_wrapper_available,
)
from tests.test_application_session import FakeSupervisor, FakeVisibilityDetector, RecordingObserver


def test_kodi_drm_wrapper_requires_pi_and_helper(tmp_path: Path) -> None:
    """The DRM path is off unless both the Pi model check and wrapper pass."""
    wrapper = tmp_path / "pideck-kodi-drm"
    wrapper.write_text("#!/bin/sh\n", encoding="utf-8")
    assert kodi_drm_wrapper_available(wrapper=wrapper, raspberry_pi=True)
    assert not kodi_drm_wrapper_available(wrapper=wrapper, raspberry_pi=False)
    assert not kodi_drm_wrapper_available(
        wrapper=tmp_path / "missing", raspberry_pi=True,
    )


def test_apply_kodi_launch_command_rewrites_on_pi(tmp_path: Path) -> None:
    """Pi launches the VT wrapper and clears display variables for GBM."""
    wrapper = tmp_path / "pideck-kodi-drm"
    wrapper.write_text("#!/bin/sh\n", encoding="utf-8")
    command = apply_kodi_launch_command(
        ProcessCommand(executable="kodi", arguments=("--foo",)),
        wrapper=wrapper,
        raspberry_pi=True,
    )
    assert command.executable == str(wrapper)
    assert command.arguments == ()
    assert command.environment == {
        "LIBVA_DRIVER_NAME": "",
        "NVD_BACKEND": "",
        "DISPLAY": "",
        "WAYLAND_DISPLAY": "",
    }


def test_apply_kodi_launch_command_keeps_x11_off_pi() -> None:
    """Non-Pi Kodi keeps the catalog executable and only clears VA-API env."""
    command = apply_kodi_launch_command(
        ProcessCommand(executable="kodi", arguments=()),
        raspberry_pi=False,
    )
    assert command.executable == "kodi"
    assert command.environment == {
        "LIBVA_DRIVER_NAME": "",
        "NVD_BACKEND": "",
    }


def test_session_skips_visibility_for_drm_kodi() -> None:
    """DRM Kodi is marked visible immediately without an X11 window wait."""
    supervisor = FakeSupervisor()
    detector = FakeVisibilityDetector()
    observer = RecordingObserver()
    service = ApplicationSessionService(
        supervisor,
        observer,
        detector,
        skips_visibility=lambda app: app.identifier == "kodi",
    )
    result = service.request_launch(
        ApplicationDefinition("kodi", "Kodi", "kodi"),
    )
    assert result.status.value == "started"
    assert service.snapshot.state is SessionState.RUNNING
    assert observer.visible_applications == ["kodi"]
    assert detector.watches == {}
    service.close()


def test_drm_kodi_session_state_present(tmp_path: Path) -> None:
    """The VT state file marks an active DRM Kodi seat for health checks."""
    state = tmp_path / "pideck-kodi-drm.vt"
    assert not drm_kodi_session_state_present(state_path=state)
    state.write_text("orig=1\napp=3\n", encoding="utf-8")
    assert drm_kodi_session_state_present(state_path=state)


def test_kodi_drm_state_path_is_uid1000_runtime() -> None:
    """State is always under the appliance UID 1000 runtime directory."""
    assert kodi_drm_state_path() == Path("/run/user/1000/pideck-kodi-drm.vt")
