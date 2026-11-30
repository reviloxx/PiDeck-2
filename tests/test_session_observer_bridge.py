"""Session observer must marshal teardown onto the Qt GUI thread."""

from __future__ import annotations

import os
import threading
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QThread, Qt
from PySide6.QtWidgets import QApplication

from pideck.application.launcher import LauncherController
from pideck.bootstrap import _QtSessionObserver
from pideck.infrastructure.config.defaults import DEFAULT_THEME
from pideck.infrastructure.config.parser import YamlConfigurationParser
from pideck.presentation.qt.launcher_window import LauncherWindow
from tests.test_configuration import configuration_document


@pytest.fixture(scope="module")
def application() -> QApplication:
    """Create one offscreen Qt application for the module."""
    return QApplication.instance() or QApplication([])


def _launcher(application: QApplication) -> LauncherWindow:
    """Build a minimal launcher for observer bridge tests."""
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


def test_session_finished_from_worker_queues_teardown(
    application: QApplication,
) -> None:
    """Process-waiter finished must not run overlay teardown synchronously."""
    window = _launcher(application)
    target = window._tiles[0].application
    gui_thread = QThread.currentThread()
    teardown_threads: list[QThread] = []

    def record_teardown(*_args: object) -> None:
        teardown_threads.append(QThread.currentThread())

    window.session_finished.connect(
        record_teardown,
        Qt.ConnectionType.QueuedConnection,
    )

    window.notify_session_started(target, None)
    application.processEvents()
    window.notify_session_visible(target)
    application.processEvents()
    assert window.isVisible() is False

    observer = _QtSessionObserver(window)
    worker = threading.Thread(target=lambda: observer.finished(target, 0))
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()

    assert teardown_threads == []
    application.processEvents()

    assert teardown_threads == [gui_thread]
    assert window.isVisible()
    window.close()


def test_session_failed_from_worker_queues_teardown(
    application: QApplication,
) -> None:
    """Launch-failure notify must also queue session-end side effects."""
    window = _launcher(application)
    target = window._tiles[0].application
    gui_thread = QThread.currentThread()
    teardown_threads: list[QThread] = []

    def record_teardown(*_args: object) -> None:
        teardown_threads.append(QThread.currentThread())

    window.session_failed.connect(
        record_teardown,
        Qt.ConnectionType.QueuedConnection,
    )

    observer = _QtSessionObserver(window)
    worker = threading.Thread(
        target=lambda: observer.failed(target, "boom"),
    )
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive()

    assert teardown_threads == []
    application.processEvents()

    assert teardown_threads == [gui_thread]
    assert window.isVisible()
    window.close()
