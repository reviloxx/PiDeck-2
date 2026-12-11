"""Delegate key injection to X11 or uinput based on the active session."""

from __future__ import annotations

from collections.abc import Callable

from pideck.application.ports.keyboard import KeyInjector, VirtualKey


class SwitchingKeyInjector:
    """Choose XTest or uinput per tap without changing forwarding call sites."""

    def __init__(
        self,
        x11: KeyInjector,
        uinput: KeyInjector,
        use_uinput: Callable[[], bool],
    ) -> None:
        """Use ``uinput`` when ``use_uinput`` is true; otherwise ``x11``."""
        self._x11 = x11
        self._uinput = uinput
        self._use_uinput = use_uinput

    def tap(self, key: VirtualKey) -> None:
        """Forward ``key`` to the injector selected for this session."""
        if self._use_uinput():
            self._uinput.tap(key)
        else:
            self._x11.tap(key)

    def close(self) -> None:
        """Close both underlying injectors."""
        self._x11.close()
        self._uinput.close()
