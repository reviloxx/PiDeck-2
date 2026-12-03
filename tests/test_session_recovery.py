"""Post-client launcher/compositor recovery after Steam Link and similar apps."""

from __future__ import annotations

import ast
import os
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from pideck import bootstrap
from pideck.application.launcher import LauncherController
from pideck.infrastructure.config.defaults import DEFAULT_THEME
from pideck.infrastructure.config.parser import YamlConfigurationParser
from pideck.presentation.qt.launcher_window import LauncherWindow
from tests.test_configuration import configuration_document


@pytest.fixture(scope="module")
def application() -> QApplication:
    """Create one offscreen Qt application for the module."""
    return QApplication.instance() or QApplication([])


def _launcher(application: QApplication) -> LauncherWindow:
    """Build a minimal launcher for recovery tests."""
    document = configuration_document()
    document["applications"] = [
        {"id": "one", "name": "One", "executable": "one"},
    ]
    document["home"]["visible_applications"] = []
    window = LauncherWindow(
        LauncherController(YamlConfigurationParser().parse(document)),
        DEFAULT_THEME,
        Path.cwd(),
    )
    window.resize(800, 600)
    window.show()
    application.processEvents()
    return window


def test_recover_session_compositor_retries_until_picom_lives(
    application: QApplication, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Forced picom bounce re-asserts fullscreen and schedules follow-ups."""
    window = _launcher(application)
    reassert_calls: list[int] = []
    picom_calls = {"count": 0}
    scheduled: list[tuple[int, object]] = []

    monkeypatch.setattr(
        window, "schedule_fullscreen_reassert", lambda delay=100: reassert_calls.append(delay),
    )

    def bump_picom(*, force: bool = False) -> None:
        del force
        picom_calls["count"] += 1

    monkeypatch.setattr(bootstrap, "apply_release_picom", bump_picom)
    monkeypatch.setattr(bootstrap, "live_picom_running", lambda: picom_calls["count"] >= 2)
    monkeypatch.setattr(
        bootstrap,
        "post_map_refresh_followup_delay_ms",
        lambda attempt: 1500 if attempt == 0 else None,
    )

    def schedule(delay: int, callback: object) -> None:
        scheduled.append((delay, callback))

    bootstrap.recover_session_compositor(window, schedule=schedule)
    assert picom_calls["count"] == 1
    assert reassert_calls == [100]
    assert len(scheduled) == 1
    assert scheduled[0][0] == 1500

    scheduled[0][1]()
    assert picom_calls["count"] == 2
    assert reassert_calls == [100, 100]
    window.close()


def test_session_finished_still_restores_visible_launcher(
    application: QApplication,
) -> None:
    """Exit after a hidden session remaps the launcher before compositor recovery."""
    window = _launcher(application)
    target = window._tiles[0].application
    window.notify_session_started(target, None)
    application.processEvents()
    window.notify_session_visible(target)
    application.processEvents()
    assert window.isVisible() is False

    window.notify_session_finished(target, 0)
    application.processEvents()

    assert window.isVisible()
    window.close()


def test_clear_session_overlay_omits_process_events() -> None:
    """Overlay teardown must not pump the event loop (reentrancy / deadlock risk)."""
    source = Path(bootstrap.__file__).read_text(encoding="utf-8")
    module = ast.parse(source)
    found = False
    for node in module.body:
        if not isinstance(node, ast.FunctionDef) or node.name != "main":
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.FunctionDef) and child.name == "clear_session_overlay":
                found = True
                body = ast.get_source_segment(source, child) or ""
                assert "processEvents" not in body
                assert "deleteLater" in body
    assert found, "clear_session_overlay not found inside bootstrap.main"
