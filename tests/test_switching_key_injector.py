"""Tests for X11/uinput key injector switching."""

from pideck.application.ports.keyboard import VirtualKey
from pideck.infrastructure.switching_key_injector import SwitchingKeyInjector


class _RecordingInjector:
    def __init__(self) -> None:
        self.keys: list[VirtualKey] = []
        self.closed = False

    def tap(self, key: VirtualKey) -> None:
        self.keys.append(key)

    def close(self) -> None:
        self.closed = True


def test_switching_key_injector_routes_by_predicate() -> None:
    """Taps follow the use_uinput predicate without dropping keys."""
    x11 = _RecordingInjector()
    uinput = _RecordingInjector()
    use_uinput = False
    injector = SwitchingKeyInjector(x11, uinput, lambda: use_uinput)
    injector.tap(VirtualKey.UP)
    use_uinput = True
    injector.tap(VirtualKey.DOWN)
    injector.close()
    assert x11.keys == [VirtualKey.UP]
    assert uinput.keys == [VirtualKey.DOWN]
    assert x11.closed and uinput.closed
