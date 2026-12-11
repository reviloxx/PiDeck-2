"""Launcher health probes used to restart a wedged appliance UI worker."""

from __future__ import annotations

import pytest

from pideck.infrastructure.session_health import (
    foreign_app_clients_present,
    launcher_appears_stuck,
    list_client_window_ids,
    watch_launcher_health,
    window_is_viewable,
)


class _FakeRun:
    """Return canned stdout for xprop/xwininfo/wmctrl probes."""

    def __init__(self, responses: dict[tuple[str, ...], str]) -> None:
        self.responses = responses
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, command, **_kwargs):  # noqa: ANN001
        key = tuple(command)
        self.calls.append(key)
        stdout = self.responses.get(key, "")
        # Prefix match for xprop -id / xwininfo -id
        if not stdout:
            for stored, value in self.responses.items():
                if key[: len(stored)] == stored:
                    stdout = value
                    break
        from subprocess import CompletedProcess

        return CompletedProcess(command, 0, stdout, "")


def test_list_client_window_ids_parses_xprop() -> None:
    run = _FakeRun(
        {
            ("xprop", "-root", "_NET_CLIENT_LIST"): (
                "_NET_CLIENT_LIST(WINDOW): window id # 0x600007, 0xc00002\n"
            ),
        }
    )
    assert list_client_window_ids(run=run) == [0x600007, 0xC00002]


def test_launcher_not_stuck_when_chrome_client_present() -> None:
    run = _FakeRun(
        {
            ("xprop", "-root", "_NET_CLIENT_LIST"): (
                "_NET_CLIENT_LIST(WINDOW): window id # 0xc00002\n"
            ),
            ("xprop", "-id", "0xc00002", "WM_CLASS"): (
                'WM_CLASS(STRING) = "google-chrome", "Google-chrome"\n'
            ),
            ("wmctrl", "-lx"): "",
        }
    )
    assert foreign_app_clients_present(run=run) is True
    assert launcher_appears_stuck(run=run, drm_kodi_active=lambda: False) is False


def test_launcher_stuck_when_unmapped_and_no_clients() -> None:
    run = _FakeRun(
        {
            ("xprop", "-root", "_NET_CLIENT_LIST"): "_NET_CLIENT_LIST(WINDOW): window id # \n",
            ("wmctrl", "-lx"): "",
        }
    )
    assert launcher_appears_stuck(run=run, drm_kodi_active=lambda: False) is True


def test_launcher_not_stuck_during_drm_kodi_seat() -> None:
    """DRM Kodi has no X11 window; the VT state file must keep the UI alive."""
    run = _FakeRun(
        {
            ("xprop", "-root", "_NET_CLIENT_LIST"): "_NET_CLIENT_LIST(WINDOW): window id # \n",
            ("wmctrl", "-lx"): "",
        }
    )
    assert launcher_appears_stuck(run=run, drm_kodi_active=lambda: True) is False


def test_launcher_not_stuck_when_pideck_viewable() -> None:
    run = _FakeRun(
        {
            ("xprop", "-root", "_NET_CLIENT_LIST"): (
                "_NET_CLIENT_LIST(WINDOW): window id # 0x600007\n"
            ),
            ("wmctrl", "-lx"): "0x00600007  0 pideck.PiDeck  host PiDeck\n",
            ("xwininfo", "-id", "0x600007"): "  Map State: IsViewable\n",
            ("xprop", "-id", "0x600007", "WM_CLASS"): (
                'WM_CLASS(STRING) = "pideck", "PiDeck"\n'
            ),
        }
    )
    assert window_is_viewable(0x600007, run=run) is True
    assert launcher_appears_stuck(run=run, drm_kodi_active=lambda: False) is False


def test_watch_launcher_health_requires_consecutive_strikes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import pideck.infrastructure.session_health as health

    results = [False, True, True, True]
    stuck_calls: list[int] = []
    sleeps: list[float] = []

    monkeypatch.setattr(health, "launcher_appears_stuck", lambda **_k: results.pop(0))

    def on_stuck() -> None:
        stuck_calls.append(1)

    def should_stop() -> bool:
        return bool(stuck_calls) or not results

    watch_launcher_health(
        should_stop=should_stop,
        on_stuck=on_stuck,
        poll_seconds=0.01,
        strikes=3,
        sleep=sleeps.append,
    )
    assert stuck_calls == [1]
    assert len(sleeps) >= 3
