"""Verify HDMI mode CLI token mapping and apply retries."""

from __future__ import annotations

from pathlib import Path

import pytest

from pideck.application.ports.audio import AudioError, HdmiAudioMode
from pideck.infrastructure.hdmi_mode import apply_hdmi_mode, main, resolve_mode


def test_resolve_mode_tokens(tmp_path: Path) -> None:
    """stereo/bitstream map to BITSTREAM; restore reads audio.yaml."""
    assert resolve_mode("stereo") is HdmiAudioMode.BITSTREAM
    assert resolve_mode("bitstream") is HdmiAudioMode.BITSTREAM
    assert resolve_mode("surround") is HdmiAudioMode.SURROUND

    prefs = tmp_path / "audio.yaml"
    prefs.write_text("version: 1\nhdmi_mode: bitstream\n", encoding="utf-8")
    assert resolve_mode("restore", preferences_path=prefs) is HdmiAudioMode.BITSTREAM

    missing = tmp_path / "missing.yaml"
    assert resolve_mode("restore", preferences_path=missing) is HdmiAudioMode.SURROUND


def test_apply_hdmi_mode_retries_until_sink_matches() -> None:
    """ensure_hdmi is retried until the default sink matches the requested mode."""

    class FakeGateway:
        def __init__(self) -> None:
            self.calls = 0

        def ensure_hdmi(self, *, hdmi_mode: HdmiAudioMode) -> None:
            self.calls += 1
            self._mode = hdmi_mode

        def _run(self, *arguments: str) -> str:
            assert arguments == ("get-default-sink",)
            if self.calls < 3:
                return "auto_null\n"
            if self._mode is HdmiAudioMode.BITSTREAM:
                return "alsa_output.pci-0000_01_00.1.hdmi-stereo\n"
            return "pideck.surround51\n"

    gateway = FakeGateway()
    sink = apply_hdmi_mode(HdmiAudioMode.BITSTREAM, gateway=gateway, attempts=5)
    assert sink == "alsa_output.pci-0000_01_00.1.hdmi-stereo"
    assert gateway.calls >= 3


def test_apply_hdmi_mode_raises_when_stuck(monkeypatch: pytest.MonkeyPatch) -> None:
    """A persistent auto_null sink surfaces as AudioError after retries."""

    class FakeGateway:
        def ensure_hdmi(self, *, hdmi_mode: HdmiAudioMode) -> None:
            return None

        def _run(self, *arguments: str) -> str:
            return "auto_null\n"

    monkeypatch.setattr("pideck.infrastructure.hdmi_mode.time.sleep", lambda _s: None)
    with pytest.raises(AudioError, match="failed to set surround"):
        apply_hdmi_mode(HdmiAudioMode.SURROUND, gateway=FakeGateway(), attempts=2)


def test_main_prints_sink(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """CLI success path prints the resulting sink name."""

    monkeypatch.setattr(
        "pideck.infrastructure.hdmi_mode.apply_hdmi_mode",
        lambda mode: "pideck.surround51",
    )
    assert main(["surround"]) == 0
    assert capsys.readouterr().out.strip() == "pideck.surround51"
