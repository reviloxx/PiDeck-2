"""Tests for Raspberry Pi HDMI audio recovery after a late display wake-up."""

import json
import subprocess

import pytest

from pideck.application.ports.audio import AudioError, HdmiAudioMode
from pideck.infrastructure import system_audio, vc4_audio
from pideck.infrastructure.audio_preferences import SavedAudioPreferences
from pideck.infrastructure.system_audio import PulseAudioGateway
from pideck.infrastructure.vc4_audio import HdmiAudioRestorer

_PI_CARDS = """\
 0 [vc4hdmi0       ]: vc4-hdmi - vc4-hdmi-0
                      vc4-hdmi-0
 1 [vc4hdmi1       ]: vc4-hdmi - vc4-hdmi-1
                      vc4-hdmi-1
 2 [Device         ]: USB-Audio - USB Audio Device
                      C-Media Electronics Inc. USB Audio Device
"""
_X86_CARDS = """\
 0 [PCH            ]: HDA-Intel - HDA Intel PCH
                      HDA Intel PCH at 0xdf320000 irq 138
 1 [NVidia         ]: HDA-Intel - HDA NVidia
                      HDA NVidia at 0xdf080000 irq 17
"""
_USB = {
    "name": "alsa_output.usb-dongle.analog-stereo", "description": "USB",
    "properties": {"alsa.card": "2", "device.profile.name": "analog-stereo"},
}
_HDMI = {
    "name": "alsa_output.platform-107c706400.hdmi.hdmi-surround", "description": "HDMI",
    "properties": {
        "alsa.card": "1", "device.profile.name": "hdmi-surround",
        "alsa.driver_name": "vc4",
    },
}


class _Server:
    """A PulseAudio stand-in that loads HDMI only when card 1 is probed again."""

    def __init__(self, monkeypatch, tmp_path, proc_cards: str, *, ready: bool) -> None:
        self.sinks = [_USB]
        self.commands: list[tuple[str, ...]] = []
        self.probed: list[int] = []
        self.slept: list[float] = []
        proc = tmp_path / "cards"
        proc.write_text(proc_cards, encoding="utf-8")
        monkeypatch.setattr(vc4_audio, "_PROC_CARDS", proc)

        def reprobe(index: int) -> bool:
            self.probed.append(index)
            if not ready or index != 1:
                return False
            self.sinks = [_USB, _HDMI]
            return True

        def run(command, **_kwargs):
            key = tuple(command[1:])
            self.commands.append(key)
            data: object = None
            if key == ("--format=json", "info"):
                data = {"default_sink_name": _USB["name"]}
            elif key == ("--format=json", "list", "sinks"):
                data = self.sinks
            elif key == ("--format=json", "list", "cards"):
                data = [{"index": 0, "name": "alsa_card.usb-dongle", "profiles": {},
                         "properties": {"alsa.card": "2"}}]
            elif key == ("--format=json", "list", "modules"):
                data = []
            return subprocess.CompletedProcess(
                command, 0, "" if data is None else json.dumps(data), "",
            )

        monkeypatch.setattr(system_audio, "reprobe", reprobe)
        monkeypatch.setattr(system_audio.subprocess, "run", run)
        monkeypatch.setattr(
            PulseAudioGateway, "_sleep", staticmethod(self.slept.append),
        )


def test_only_vc4_cards_are_recognised(monkeypatch, tmp_path) -> None:
    """The driver decides, not the word HDMI; a missing file means no card."""
    cards = tmp_path / "cards"
    monkeypatch.setattr(vc4_audio, "_PROC_CARDS", cards)
    assert vc4_audio.vc4_card_indices() == ()
    cards.write_text(_PI_CARDS, encoding="utf-8")
    assert vc4_audio.vc4_card_indices() == (0, 1)
    cards.write_text(_X86_CARDS, encoding="utf-8")
    assert vc4_audio.vc4_card_indices() == ()


def test_reprobe_reports_whether_the_device_opened(monkeypatch, tmp_path) -> None:
    """A device that cannot be opened is not ready yet."""
    monkeypatch.setattr(vc4_audio, "_SOUND_DEVICES", tmp_path)
    (tmp_path / "pcmC1D0p").touch()
    assert vc4_audio.reprobe(1) is True
    assert vc4_audio.reprobe(0) is False


def test_ensure_hdmi_recovers_and_selects_the_missing_card(monkeypatch, tmp_path) -> None:
    """A late display brings back surround output, using the Pi channel order."""
    server = _Server(monkeypatch, tmp_path, _PI_CARDS, ready=True)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.SURROUND)
    assert server.probed == [0, 1]
    selected = [command[1] for command in server.commands if command[0] == "set-default-sink"]
    assert selected == [_HDMI["name"]]


def test_sleeping_display_fails_without_waiting(monkeypatch, tmp_path) -> None:
    """App starts must not stall while the TV is off."""
    server = _Server(monkeypatch, tmp_path, _PI_CARDS, ready=False)
    with pytest.raises(AudioError, match="No HDMI audio output"):
        PulseAudioGateway().ensure_hdmi()
    assert server.probed == [0, 1]
    assert server.slept == []


def test_existing_hdmi_sink_is_left_alone(monkeypatch, tmp_path) -> None:
    """Working audio is never probed again."""
    server = _Server(monkeypatch, tmp_path, _PI_CARDS, ready=True)
    server.sinks = [_USB, _HDMI]
    assert PulseAudioGateway().recover_missing_hdmi() is False
    assert server.probed == []


def test_x86_without_hdmi_sink_behaves_as_before(monkeypatch, tmp_path) -> None:
    """Without a vc4 card no device is opened and no extra command is sent."""
    server = _Server(monkeypatch, tmp_path, _X86_CARDS, ready=True)
    with pytest.raises(AudioError, match="No HDMI audio output"):
        PulseAudioGateway().ensure_hdmi()
    assert server.probed == []
    assert server.commands == [
        ("--format=json", "info"),
        ("--format=json", "list", "sinks"),
        ("--format=json", "list", "sinks"),
    ]


class _Gateway:
    def __init__(self, failures: int = 0, recovered: bool = False) -> None:
        self.failures = failures
        self.recovered = recovered
        self.applied = 0

    def recover_missing_hdmi(self) -> bool:
        return self.recovered

    def apply_preferences(self, *, default, hdmi_mode) -> None:
        self.applied += 1
        if self.applied <= self.failures:
            raise AudioError("No HDMI audio output is available")


def _restorer(gateway: _Gateway, slept: list[float]) -> HdmiAudioRestorer:
    return HdmiAudioRestorer(gateway, lambda: SavedAudioPreferences(None), sleep=slept.append)


@pytest.mark.parametrize(
    ("cards", "failures", "applied"),
    [((0, 1), 2, 3), ((0, 1), 99, 11), ((), 99, 1)],
)
def test_startup_retries_only_on_the_pi(monkeypatch, cards, failures, applied) -> None:
    """The Pi waits up to 30 seconds for the display; other hardware tries once."""
    monkeypatch.setattr(vc4_audio, "vc4_card_indices", lambda: cards)
    gateway, slept = _Gateway(failures), []
    _restorer(gateway, slept).restore()
    assert gateway.applied == applied
    assert slept == [3.0] * (applied - 1)


@pytest.mark.parametrize("recovered", [True, False])
def test_display_wake_reapplies_only_after_recovery(recovered) -> None:
    """A display change must not disturb audio that already works."""
    gateway = _Gateway(recovered=recovered)
    _restorer(gateway, []).recover()
    assert gateway.applied == int(recovered)


def test_display_wake_starts_nothing_on_x86(monkeypatch) -> None:
    """The hotplug hook is inert without a vc4 card."""
    monkeypatch.setattr(vc4_audio, "vc4_card_indices", lambda: ())

    def fail(**_kwargs):
        raise AssertionError("no thread expected")

    monkeypatch.setattr(vc4_audio.threading, "Thread", fail)
    _restorer(_Gateway(), []).display_recovered()
