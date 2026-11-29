"""Tests for PulseAudio-compatible system audio operations."""

import json
from pathlib import Path
import subprocess
import wave

import pytest

from pideck.application.ports.audio import AudioError, HdmiAudioMode
from pideck.infrastructure.system_audio import PulseAudioGateway


def test_inspect_surround_lists_inactive_hdmi1_51(monkeypatch) -> None:
    """Surround mode lists Digital Surround 5.1 for inactive HDMI 1."""
    responses = {
        ("--format=json", "info"): {
            "default_sink_name": "alsa_output.pci-gp108.hdmi-surround-extra1",
        },
        ("--format=json", "list", "sinks"): [{
            "name": "alsa_output.pci-gp108.hdmi-surround-extra1",
            "description": "GP108 Digital Surround 5.1 (HDMI 2)",
            "volume": {"front-left": {"value": 32768}, "front-right": {"value": 32768}},
            "properties": {
                "alsa.card": "1",
                "device.profile.name": "output:hdmi-surround-extra1",
            },
        }],
        ("--format=json", "list", "cards"): [{
            "index": 1,
            "name": "alsa_card.pci-gp108",
            "active_profile": "output:hdmi-surround-extra1",
            "profiles": {
                "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
                "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
                "output:hdmi-stereo-extra1": {"description": "Digital Stereo (HDMI 2)"},
                "output:hdmi-surround-extra1": {"description": "Digital Surround 5.1 (HDMI 2)"},
            },
        }],
    }

    def run(command, **kwargs):
        response = responses.get(tuple(command[1:]))
        return subprocess.CompletedProcess(
            command, 0, json.dumps(response) if response is not None else "", "",
        )

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    state = PulseAudioGateway().inspect(hdmi_mode=HdmiAudioMode.SURROUND)
    assert [output.identifier for output in state.outputs] == [
        "sink:alsa_output.pci-gp108.hdmi-surround-extra1",
        "profile:alsa_card.pci-gp108:output:hdmi-surround",
    ]


def test_inspect_bitstream_lists_inactive_hdmi1_stereo(monkeypatch) -> None:
    """Bitstream mode lists Digital Stereo for inactive HDMI 1."""
    responses = {
        ("--format=json", "info"): {
            "default_sink_name": "alsa_output.pci-gp108.hdmi-stereo-extra1",
        },
        ("--format=json", "list", "sinks"): [{
            "name": "alsa_output.pci-gp108.hdmi-stereo-extra1",
            "description": "GP108 Digital Stereo (HDMI 2)",
            "volume": {"a": {"value": 32768}},
            "properties": {
                "alsa.card": "1",
                "device.profile.name": "output:hdmi-stereo-extra1",
            },
        }],
        ("--format=json", "list", "cards"): [{
            "index": 1,
            "name": "alsa_card.pci-gp108",
            "active_profile": "output:hdmi-stereo-extra1",
            "profiles": {
                "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
                "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
                "output:hdmi-stereo-extra1": {"description": "Digital Stereo (HDMI 2)"},
            },
        }],
    }

    def run(command, **kwargs):
        response = responses.get(tuple(command[1:]))
        return subprocess.CompletedProcess(
            command, 0, json.dumps(response) if response is not None else "", "",
        )

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    state = PulseAudioGateway().inspect(hdmi_mode=HdmiAudioMode.BITSTREAM)
    assert state.outputs[1].identifier == "profile:alsa_card.pci-gp108:output:hdmi-stereo"


def test_surround_mode_promotes_stereo_to_51_same_port(monkeypatch) -> None:
    """Surround mode upgrades HDMI 2 stereo to surround 5.1 on the same port."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo-extra1",
        "description": "HDMI 2 Stereo",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-stereo-extra1",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-stereo-extra1",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
            "output:hdmi-stereo-extra1": {"description": "Digital Stereo (HDMI 2)"},
            "output:hdmi-surround-extra1": {"description": "Digital Surround 5.1 (HDMI 2)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround-extra1"):
            sinks[:] = [{
                "name": "alsa_output.pci-hdmi.hdmi-surround-extra1",
                "description": "HDMI 2 Surround",
                "volume": {"a": {"value": 65536}},
                "properties": {
                    "alsa.card": "0",
                    "device.profile.name": "output:hdmi-surround-extra1",
                },
            }]
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-hdmi.hdmi-surround-extra1"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().set_output(
        "sink:alsa_output.pci-hdmi.hdmi-stereo-extra1",
        hdmi_mode=HdmiAudioMode.SURROUND,
    )
    assert [
        "pactl", "set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround-extra1",
    ] in commands
    assert not any(command[1] == "set-sink-formats" for command in commands)


def test_bitstream_mode_promotes_and_sets_formats(monkeypatch) -> None:
    """Bitstream mode promotes surround to stereo and enables sink formats."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-surround",
        "description": "HDMI Surround",
        "volume": {"a": {"value": 65536}},
        "properties": {"alsa.card": "0", "device.profile.name": "output:hdmi-surround"},
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-surround",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "alsa_output.pci-hdmi.hdmi-surround"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-stereo"):
            sinks[:] = [{
                "name": "alsa_output.pci-hdmi.hdmi-stereo",
                "description": "HDMI Stereo",
                "volume": {"a": {"value": 65536}},
                "properties": {
                    "alsa.card": "0",
                    "device.profile.name": "output:hdmi-stereo",
                },
            }]
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-hdmi.hdmi-stereo"):
            return subprocess.CompletedProcess(command, 0, "", "")
        if key[0] == "set-sink-formats":
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.BITSTREAM)
    assert ["pactl", "set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-stereo"] in commands
    assert any(command[1] == "set-sink-formats" for command in commands)


def test_ensure_hdmi_surround_promotes_stereo_default(monkeypatch) -> None:
    """ensure_hdmi(SURROUND) upgrades the default stereo HDMI sink to 5.1."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo",
        "description": "HDMI Stereo",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-stereo",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-stereo",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "alsa_output.pci-hdmi.hdmi-stereo"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround"):
            sinks[:] = [{
                "name": "alsa_output.pci-hdmi.hdmi-surround",
                "description": "HDMI Surround",
                "volume": {"a": {"value": 65536}},
                "properties": {
                    "alsa.card": "0",
                    "device.profile.name": "output:hdmi-surround",
                },
            }]
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-hdmi.hdmi-surround"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.SURROUND)
    assert [
        "pactl", "set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround",
    ] in commands
    assert ["pactl", "set-default-sink", "alsa_output.pci-hdmi.hdmi-surround"] in commands


def test_apply_preferences_uses_saved_output(monkeypatch) -> None:
    """apply_preferences selects the saved sink and promotes for Surround."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo-extra1",
        "description": "HDMI 2 Stereo",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-stereo-extra1",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-stereo-extra1",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
            "output:hdmi-stereo-extra1": {"description": "Digital Stereo (HDMI 2)"},
            "output:hdmi-surround-extra1": {"description": "Digital Surround 5.1 (HDMI 2)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround-extra1"):
            sinks[:] = [{
                "name": "alsa_output.pci-hdmi.hdmi-surround-extra1",
                "description": "HDMI 2 Surround",
                "volume": {"a": {"value": 65536}},
                "properties": {
                    "alsa.card": "0",
                    "device.profile.name": "output:hdmi-surround-extra1",
                },
            }]
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-hdmi.hdmi-surround-extra1"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().apply_preferences(
        default="sink:alsa_output.pci-hdmi.hdmi-stereo-extra1",
        hdmi_mode=HdmiAudioMode.SURROUND,
    )
    assert [
        "pactl", "set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround-extra1",
    ] in commands


def test_apply_preferences_falls_back_when_saved_output_missing(monkeypatch) -> None:
    """A missing saved sink still promotes the current default via ensure_hdmi."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo",
        "description": "HDMI Stereo",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-stereo",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-stereo",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "alsa_output.pci-hdmi.hdmi-stereo"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround"):
            sinks[:] = [{
                "name": "alsa_output.pci-hdmi.hdmi-surround",
                "description": "HDMI Surround",
                "volume": {"a": {"value": 65536}},
                "properties": {
                    "alsa.card": "0",
                    "device.profile.name": "output:hdmi-surround",
                },
            }]
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-hdmi.hdmi-surround"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().apply_preferences(
        default="sink:missing",
        hdmi_mode=HdmiAudioMode.SURROUND,
    )
    assert [
        "pactl", "set-card-profile", "alsa_card.pci-hdmi", "output:hdmi-surround",
    ] in commands


def test_play_speaker_test_surround_uses_paplay(monkeypatch, tmp_path) -> None:
    """Surround speaker test promotes HDMI and plays a 5.1 WAV through paplay."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-surround",
        "description": "HDMI Surround",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-surround",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-surround",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]
    written: list[Path] = []

    def run(command, **kwargs):
        commands.append(command)
        if command[0] == "paplay":
            path = Path(command[2])
            with wave.open(str(path), "rb") as wav:
                assert wav.getnchannels() == 6
                assert wav.getframerate() == 48000
                assert wav.getnframes() > 48000
            return subprocess.CompletedProcess(command, 0, "", "")
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "alsa_output.pci-hdmi.hdmi-surround"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        raise AssertionError(command)

    def fake_temp(**kwargs):
        path = tmp_path / f"speaker-{len(written)}.wav"
        path.write_bytes(b"")
        written.append(path)
        handle = type("Handle", (), {"name": str(path)})()
        return type(
            "Temp",
            (),
            {
                "__enter__": lambda self: handle,
                "__exit__": lambda self, *args: False,
            },
        )()

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    monkeypatch.setattr(
        "pideck.infrastructure.system_audio.tempfile.NamedTemporaryFile",
        fake_temp,
    )
    PulseAudioGateway().play_speaker_test(hdmi_mode=HdmiAudioMode.SURROUND, language="en")
    paplay = next(command for command in commands if command[0] == "paplay")
    assert paplay[1] == (
        "--channel-map=front-left,front-right,front-center,lfe,rear-left,rear-right"
    )
    assert written and not written[0].exists()


def test_play_speaker_test_bitstream_uses_stereo_map(monkeypatch, tmp_path) -> None:
    """Bitstream speaker test plays stereo L/R tones only."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo",
        "description": "HDMI Stereo",
        "volume": {"a": {"value": 65536}},
        "properties": {
            "alsa.card": "0",
            "device.profile.name": "output:hdmi-stereo",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.pci-hdmi",
        "active_profile": "output:hdmi-stereo",
        "profiles": {
            "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]

    def run(command, **kwargs):
        commands.append(command)
        if command[0] == "paplay":
            return subprocess.CompletedProcess(command, 0, "", "")
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "alsa_output.pci-hdmi.hdmi-stereo"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key[0] == "set-sink-formats":
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    def fake_temp(**kwargs):
        path = tmp_path / "speaker.wav"
        path.write_bytes(b"")
        handle = type("Handle", (), {"name": str(path)})()
        return type(
            "Temp",
            (),
            {
                "__enter__": lambda self: handle,
                "__exit__": lambda self, *args: False,
            },
        )()

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    monkeypatch.setattr(
        "pideck.infrastructure.system_audio.tempfile.NamedTemporaryFile",
        fake_temp,
    )
    PulseAudioGateway().play_speaker_test(hdmi_mode=HdmiAudioMode.BITSTREAM, language="de")
    paplay = next(command for command in commands if command[0] == "paplay")
    assert paplay[1] == "--channel-map=front-left,front-right"


def test_speaker_test_voices_place_energy_on_announce_channels(tmp_path: Path) -> None:
    """Spoken Front Left then Center land on Pulse channels 0 and 2."""
    loud = b"\x00\x40" * 1000
    out = tmp_path / "mixed.wav"
    PulseAudioGateway._write_speaker_test_voices(
        out,
        channels=6,
        clips=[(0, loud), (2, loud)],
    )
    with wave.open(str(out), "rb") as wav:
        assert wav.getnchannels() == 6
        frames = wav.readframes(wav.getnframes())
    first = frames[: 1000 * 12]
    for index in range(1000):
        sample = first[index * 12 : (index + 1) * 12]
        channels = [int.from_bytes(sample[c * 2 : c * 2 + 2], "little", signed=True) for c in range(6)]
        assert channels[0] != 0
        assert channels[1:] == [0, 0, 0, 0, 0]
    gap = int(48000 * 0.35)
    second_start = (1000 + gap) * 12
    second = frames[second_start : second_start + 1000 * 12]
    assert second
    for index in range(1000):
        sample = second[index * 12 : (index + 1) * 12]
        channels = [int.from_bytes(sample[c * 2 : c * 2 + 2], "little", signed=True) for c in range(6)]
        assert channels[2] != 0
        assert channels[0] == 0


def test_speaker_test_finds_shipped_english_clips() -> None:
    """Release assets include the English voice clips for every surround channel."""
    clips = PulseAudioGateway._speaker_test_clips(
        "en",
        (
            ("front-left", 0),
            ("front-center", 2),
            ("front-right", 1),
            ("rear-right", 5),
            ("rear-left", 4),
            ("lfe", 3),
        ),
    )
    assert clips is not None
    assert len(clips) == 6


@pytest.mark.parametrize("volume", [-1, 101, True])
def test_audio_rejects_invalid_volume_without_running_commands(monkeypatch, volume) -> None:
    """Never pass invalid volume input to the host audio service."""
    def unexpected(*args, **kwargs):
        raise AssertionError("command must not be executed")

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", unexpected)
    with pytest.raises(AudioError, match="Invalid audio volume"):
        PulseAudioGateway().set_volume(volume)
