"""Tests for callbacks tied to the lifetime of a Qt object."""

from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtWidgets import QApplication

from pideck.presentation.qt.deferred import call_soon
from tests.test_scaling import _launcher


def _delete_pending() -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def test_call_soon_runs_once_and_leaves_no_timer() -> None:
    """A living owner gets exactly one call."""
    app = QApplication.instance() or QApplication([])
    owner = QObject()
    calls: list[int] = []
    call_soon(owner, lambda: calls.append(1))
    assert calls == []
    for _ in range(3):
        app.processEvents()
        _delete_pending()
    assert calls == [1]
    assert owner.children() == []


def test_call_soon_is_dropped_with_its_owner() -> None:
    """A destroyed owner is never called back."""
    app = QApplication.instance() or QApplication([])
    owner = QObject()
    calls: list[int] = []
    call_soon(owner, lambda: calls.append(1))
    owner.deleteLater()
    _delete_pending()
    app.processEvents()
    assert calls == []


def test_tile_destroyed_after_losing_focus_is_not_called_back(monkeypatch) -> None:
    """Rebuilding the grid must not leave a focus callback on a destroyed tile."""
    app = QApplication.instance() or QApplication([])
    window = _launcher(6)
    window.show()
    app.processEvents()
    called: list[str] = []
    monkeypatch.setattr(
        type(window._tiles[0]),
        "_finish_focus_out",
        lambda tile: called.append(tile.application.identifier),
    )
    window._focus_current_tile()
    old = [tile.application.identifier for tile in window._tiles]
    window._tiles[0].setFocus()
    window._tiles[1].setFocus()
    called.clear()
    window._rebuild_tiles()
    _delete_pending()
    app.processEvents()
    window.close()
    assert old and called == []
