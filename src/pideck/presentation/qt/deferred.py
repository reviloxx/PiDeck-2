"""Run a callback on the next event-loop turn, but only while its owner exists."""

from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer


def call_soon(owner: QObject, callback: Callable[[], None]) -> None:
    """Call back once pending events are handled, unless ``owner`` is destroyed first.

    ``QTimer.singleShot`` still calls a bound method after the C++ widget is gone.
    The resulting error stays pending inside PySide, and version 6.10 and later
    then release the wrong method reference, which crashes the process.
    """
    timer = QTimer(owner)
    timer.setSingleShot(True)
    timer.timeout.connect(callback)
    timer.timeout.connect(timer.deleteLater)
    timer.start(0)
