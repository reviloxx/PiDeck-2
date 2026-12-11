"""Raspberry Pi DRM/GBM Kodi launch helpers."""

from __future__ import annotations

from pathlib import Path

from pideck.application.ports.process import ProcessCommand

_WRAPPER = Path("/usr/lib/pideck/pideck-kodi-drm")
_MODEL_PATHS = (
    Path("/proc/device-tree/model"),
    Path("/sys/firmware/devicetree/base/model"),
)


def running_on_raspberry_pi() -> bool:
    """Return whether the firmware device-tree model names a Raspberry Pi."""
    for path in _MODEL_PATHS:
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        text = raw.split(b"\x00", 1)[0].decode("utf-8", errors="ignore")
        if "Raspberry Pi" in text:
            return True
    return False


def kodi_drm_state_path() -> Path:
    """Return the runtime state file written by ``pideck-vt-run``."""
    return Path("/run/user/1000/pideck-kodi-drm.vt")


def kodi_drm_wrapper_available(
    *,
    wrapper: Path | None = None,
    raspberry_pi: bool | None = None,
) -> bool:
    """Return whether Pi DRM Kodi should be launched via the VT wrapper."""
    target = _WRAPPER if wrapper is None else wrapper
    on_pi = running_on_raspberry_pi() if raspberry_pi is None else raspberry_pi
    return on_pi and target.is_file()


def drm_kodi_session_state_present(*, state_path: Path | None = None) -> bool:
    """Return whether DRM Kodi published launcher/app VT numbers."""
    path = kodi_drm_state_path() if state_path is None else state_path
    return path.is_file()


def apply_kodi_launch_command(
    command: ProcessCommand,
    *,
    wrapper: Path | None = None,
    raspberry_pi: bool | None = None,
) -> ProcessCommand:
    """Return the Kodi process command, rewriting to the DRM wrapper on Pi.

    Empty ``DISPLAY`` / ``WAYLAND_DISPLAY`` values are cleared by
    ``SubprocessSupervisor`` so GBM Kodi does not attach to the X server.
    """
    target = _WRAPPER if wrapper is None else wrapper
    environment = dict(command.environment or {})
    environment.setdefault("LIBVA_DRIVER_NAME", "")
    environment.setdefault("NVD_BACKEND", "")
    if not kodi_drm_wrapper_available(wrapper=target, raspberry_pi=raspberry_pi):
        return ProcessCommand(
            executable=command.executable,
            arguments=command.arguments,
            environment=environment,
            working_directory=command.working_directory,
        )
    environment["DISPLAY"] = ""
    environment["WAYLAND_DISPLAY"] = ""
    return ProcessCommand(
        executable=str(target),
        arguments=(),
        environment=environment,
        working_directory=command.working_directory,
    )
