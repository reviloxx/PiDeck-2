"""Detect a wedged launcher so the appliance UI worker can be restarted."""

from __future__ import annotations

import logging
import os
import subprocess
import time
from collections.abc import Callable

_LOGGER = logging.getLogger(__name__)

# Ignore transient hide/show around app hand-off.
DEFAULT_POLL_SECONDS = 3.0
DEFAULT_STRIKES = 3

# Window classes that mean a supervised app still owns the screen.
_APP_CLASS_HINTS = (
    "pideck",  # filtered separately; listed for documentation only
    "google-chrome",
    "chromium",
    "chromium-browser",
    "brave-browser",
    "brave",
    "firefox",
    "steamlink",
    "steam_link",
    "kodi",
    "retroarch",
    "moonlight",
    "vlc",
)


def list_client_window_ids(
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[int]:
    """Return EWMH client window ids from the root window."""
    runner = run or subprocess.run
    try:
        result = runner(
            ["xprop", "-root", "_NET_CLIENT_LIST"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode != 0 or "window id #" not in (result.stdout or ""):
        return []
    # Formats: "_NET_CLIENT_LIST(WINDOW): window id # 0x600007, 0xc00002"
    # or empty list: "window id # "
    payload = result.stdout.split("window id #", 1)[-1]
    ids: list[int] = []
    for token in payload.replace(",", " ").split():
        token = token.strip()
        if token.startswith("0x") or token.isdigit():
            try:
                ids.append(int(token, 0))
            except ValueError:
                continue
    return ids


def window_is_viewable(
    window_id: int,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> bool:
    """Return whether *window_id* is mapped and viewable."""
    runner = run or subprocess.run
    try:
        result = runner(
            ["xwininfo", "-id", hex(window_id)],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return "Map State: IsViewable" in (result.stdout or "")


def window_wm_class(
    window_id: int,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> str:
    """Return the lowercased WM_CLASS string for *window_id*."""
    runner = run or subprocess.run
    try:
        result = runner(
            ["xprop", "-id", hex(window_id), "WM_CLASS"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (result.stdout or "").lower()
    if "not found" in text or "no such" in text:
        return ""
    return text


def find_pideck_window_ids(
    client_ids: list[int] | None = None,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> list[int]:
    """Return PiDeck launcher window ids (may be empty when unmapped)."""
    runner = run or subprocess.run
    # Unmapped windows disappear from _NET_CLIENT_LIST — also scan wmctrl -lx.
    found: list[int] = []
    try:
        result = runner(
            ["wmctrl", "-lx"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
            env=os.environ.copy(),
        )
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if result is not None and result.returncode == 0:
        for line in (result.stdout or "").splitlines():
            parts = line.split(None, 4)
            if len(parts) < 3:
                continue
            klass = parts[2].casefold()
            if "pideck" in klass:
                try:
                    found.append(int(parts[0], 0))
                except ValueError:
                    continue
    if found:
        return found
    for window_id in client_ids or list_client_window_ids(run=runner):
        if "pideck" in window_wm_class(window_id, run=runner):
            found.append(window_id)
    return found


def foreign_app_clients_present(
    client_ids: list[int] | None = None,
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
) -> bool:
    """True when a non-PiDeck application window is still an EWMH client."""
    runner = run or subprocess.run
    for window_id in client_ids or list_client_window_ids(run=runner):
        klass = window_wm_class(window_id, run=runner)
        if not klass or "pideck" in klass:
            continue
        if "openbox" in klass or "picom" in klass:
            continue
        return True
    return False


def drm_kodi_seat_active(
    *,
    state_path: str | os.PathLike[str] | None = None,
) -> bool:
    """True when Pi DRM/GBM Kodi published its VT state file.

    That session has no X11 window, so the usual EWMH stuck probe would falsely
    restart the UI worker while Kodi owns another VT.
    """
    path = os.fspath(state_path) if state_path is not None else "/run/user/1000/pideck-kodi-drm.vt"
    return os.path.isfile(path)


def launcher_appears_stuck(
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    drm_kodi_active: Callable[[], bool] | None = None,
) -> bool:
    """True when PiDeck is hidden and no other app window owns the session."""
    if (drm_kodi_active or drm_kodi_seat_active)():
        return False
    runner = run or subprocess.run
    clients = list_client_window_ids(run=runner)
    if foreign_app_clients_present(clients, run=runner):
        return False
    pideck_ids = find_pideck_window_ids(clients, run=runner)
    if not pideck_ids:
        # Launcher process may still be up with a fully withdrawn window that
        # wmctrl cannot see — treat empty desktop as stuck when no foreign apps.
        return True
    return not any(window_is_viewable(window_id, run=runner) for window_id in pideck_ids)


def watch_launcher_health(
    *,
    should_stop: Callable[[], bool],
    on_stuck: Callable[[], None],
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    strikes: int = DEFAULT_STRIKES,
    run: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Poll until *should_stop*, calling *on_stuck* after consecutive failures."""
    failures = 0
    while not should_stop():
        try:
            stuck = launcher_appears_stuck(run=run)
        except Exception:
            _LOGGER.exception("Launcher health probe failed")
            stuck = False
        if stuck:
            failures += 1
            _LOGGER.warning("Launcher health strike %s/%s", failures, strikes)
            if failures >= strikes:
                on_stuck()
                failures = 0
        else:
            failures = 0
        sleep(poll_seconds)
