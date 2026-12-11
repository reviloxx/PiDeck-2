"""Tests for PulseAudio-compatible system audio operations."""

import json
from pathlib import Path
import subprocess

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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
        if key[0] == "set-sink-channel-map":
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


def test_nvidia_surround_installs_cea_name_remap(monkeypatch) -> None:
    """NVIDIA HDA HDMI remaps CEA clients onto Pulse's SMPTE-labeled sink by name."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-nvidia.hdmi-surround",
        "description": "GP108 Digital Surround 5.1 (HDMI)",
        "volume": {"a": {"value": 65536}},
        "channel_map": [
            "front-left",
            "front-right",
            "rear-left",
            "rear-right",
            "front-center",
            "lfe",
        ],
        "properties": {
            "alsa.card": "1",
            "alsa.driver_name": "snd_hda_intel",
            "alsa.card_name": "HDA NVidia",
            "device.profile.name": "output:hdmi-surround",
        },
    }]
    cards = [{
        "index": 1,
        "name": "alsa_card.pci-nvidia",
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
                command, 0, json.dumps({"default_sink_name": sinks[0]["name"]}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
        if key[0] == "set-sink-channel-map":
            return subprocess.CompletedProcess(command, 1, "", "Invalid command")
        if key[0] == "load-module" and key[1] == "module-remap-sink":
            sinks[:] = [
                sinks[0],
                {
                    "name": "pideck.surround51",
                    "description": "Remapped GP108 Digital Surround 5.1 (HDMI)",
                    "volume": {"a": {"value": 65536}},
                    "channel_map": [
                        "front-left",
                        "front-right",
                        "front-center",
                        "lfe",
                        "rear-left",
                        "rear-right",
                    ],
                    "properties": {
                        "device.master_device": "alsa_output.pci-nvidia.hdmi-surround",
                    },
                },
            ]
            return subprocess.CompletedProcess(command, 0, "42", "")
        if key == ("set-default-sink", "pideck.surround51"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.SURROUND)
    load = next(command for command in commands if command[1:3] == ["load-module", "module-remap-sink"])
    assert "master=alsa_output.pci-nvidia.hdmi-surround" in load
    assert "master_channel_map=front-left,front-right,front-center,lfe,rear-left,rear-right" in load
    assert ["pactl", "set-default-sink", "pideck.surround51"] in commands



def test_inspect_hides_pideck_surround_remap(monkeypatch) -> None:
    """Audioausgabe lists only the ALSA HDMI sink, not Remapped pideck.surround51*."""
    sinks = [
        {
            "name": "alsa_output.platform-hdmi0.hdmi-surround",
            "description": "Internes Audio Digital Surround 5.1 (HDMI)",
            "volume": {"a": {"value": 40000}},
            "channel_map": [
                "front-left",
                "front-right",
                "rear-left",
                "rear-right",
                "front-center",
                "lfe",
            ],
            "properties": {
                "alsa.card": "0",
                "alsa.driver_name": "vc4",
                "device.profile.name": "output:hdmi-surround",
            },
        },
        {
            "name": "pideck.surround51",
            "description": "Remapped Internes Audio Digital Surround 5.1 (HDMI)",
            "volume": {"a": {"value": 50000}},
            "channel_map": [
                "front-left",
                "front-right",
                "front-center",
                "lfe",
                "rear-left",
                "rear-right",
            ],
            "properties": {
                "device.master_device": "alsa_output.platform-hdmi0.hdmi-surround",
            },
        },
        {
            "name": "pideck.surround51.2",
            "description": "Remapped Internes Audio Digital Surround 5.1 (HDMI)",
            "volume": {"a": {"value": 50000}},
            "channel_map": [
                "front-left",
                "front-right",
                "front-center",
                "lfe",
                "rear-left",
                "rear-right",
            ],
            "properties": {
                "device.master_device": "alsa_output.platform-hdmi0.hdmi-surround",
            },
        },
    ]
    cards = [{
        "index": 0,
        "name": "alsa_card.platform-hdmi0",
        "active_profile": "output:hdmi-surround",
        "profiles": {
            "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
        },
    }]

    def run(command, **kwargs):
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "pideck.surround51.2"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    state = PulseAudioGateway().inspect(hdmi_mode=HdmiAudioMode.SURROUND)
    assert state.current == "sink:alsa_output.platform-hdmi0.hdmi-surround"
    assert [output.description for output in state.outputs] == [
        "Internes Audio Digital Surround 5.1 (HDMI)",
    ]
    assert state.volume == 76


def test_raspberry_pi_surround_installs_single_cea_to_wire_remap(monkeypatch) -> None:
    """Pulse 17 cannot set-sink-channel-map; Pi gets one CEA→FL FR LFE FC RL RR remap."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.platform-hdmi0.hdmi-surround",
        "description": "Built-in Audio Digital Surround 5.1 (HDMI)",
        "volume": {"a": {"value": 65536}},
        "channel_map": [
            "front-left",
            "front-right",
            "front-center",
            "lfe",
            "rear-left",
            "rear-right",
        ],
        "properties": {
            "alsa.card": "0",
            "alsa.driver_name": "vc4",
            "alsa.card_name": "vc4-hdmi-1",
            "device.profile.name": "output:hdmi-surround",
        },
    }]
    cards = [{
        "index": 0,
        "name": "alsa_card.platform-hdmi0",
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
                command, 0, json.dumps({"default_sink_name": sinks[0]["name"]}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
        if key[0] == "set-sink-channel-map":
            return subprocess.CompletedProcess(command, 1, "", "Invalid command")
        if key[0] == "load-module" and key[1] == "module-remap-sink":
            sinks[:] = [
                sinks[0],
                {
                    "name": "pideck.surround51",
                    "description": "Remapped Built-in Audio Digital Surround 5.1 (HDMI)",
                    "volume": {"a": {"value": 65536}},
                    "channel_map": [
                        "front-left",
                        "front-right",
                        "front-center",
                        "lfe",
                        "rear-left",
                        "rear-right",
                    ],
                    "properties": {
                        "device.master_device": "alsa_output.platform-hdmi0.hdmi-surround",
                    },
                },
            ]
            return subprocess.CompletedProcess(command, 0, "42", "")
        if key == ("set-default-sink", "pideck.surround51"):
            return subprocess.CompletedProcess(command, 0, "", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.SURROUND)
    load = next(command for command in commands if command[1:3] == ["load-module", "module-remap-sink"])
    assert "master=alsa_output.platform-hdmi0.hdmi-surround" in load
    assert "master_channel_map=front-left,front-right,rear-right,rear-left,front-center,lfe" in load
    assert ["pactl", "set-default-sink", "pideck.surround51"] in commands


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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
        if key[0] == "set-sink-channel-map":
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


def test_ensure_hdmi_surround_ignores_motherboard_spdif(monkeypatch) -> None:
    """ensure_hdmi ignores motherboard S/PDIF and switches to HDMI 5.1."""
    commands: list[list[str]] = []
    sinks = [
        {
            "name": "alsa_output.pci-0000_00_1f.3.iec958-stereo",
            "description": "Internes Audio Digital Stereo (IEC958)",
            "volume": {"a": {"value": 65536}},
            "properties": {
                "alsa.card": "0",
                "device.profile.name": "output:iec958-stereo",
            },
        },
        {
            "name": "alsa_output.pci-0000_01_00.1.hdmi-surround",
            "description": "GP108 Digital Surround 5.1 (HDMI)",
            "volume": {"a": {"value": 65536}},
            "properties": {
                "alsa.card": "1",
                "device.profile.name": "output:hdmi-surround",
            },
        },
    ]
    cards = [
        {
            "index": 0,
            "name": "alsa_card.pci-0000_00_1f.3",
            "active_profile": "output:iec958-stereo",
            "profiles": {
                "output:iec958-stereo": {"description": "Digital Stereo (IEC958)"},
            },
        },
        {
            "index": 1,
            "name": "alsa_card.pci-0000_01_00.1",
            "active_profile": "output:hdmi-surround",
            "profiles": {
                "output:hdmi-stereo": {"description": "Digital Stereo (HDMI)"},
                "output:hdmi-surround": {"description": "Digital Surround 5.1 (HDMI)"},
            },
        },
    ]

    def run(command, **kwargs):
        commands.append(command)
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command,
                0,
                json.dumps({"default_sink_name": "alsa_output.pci-0000_00_1f.3.iec958-stereo"}),
                "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        if key == ("--format=json", "list", "cards"):
            return subprocess.CompletedProcess(command, 0, json.dumps(cards), "")
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
        if key[0] == "set-sink-channel-map":
            return subprocess.CompletedProcess(command, 0, "", "")
        if key == ("set-default-sink", "alsa_output.pci-0000_01_00.1.hdmi-surround"):
            return subprocess.CompletedProcess(command, 0, "", "")
        if key[0] == "load-module":
            return subprocess.CompletedProcess(command, 0, "42", "")
        raise AssertionError(command)

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    PulseAudioGateway().ensure_hdmi(hdmi_mode=HdmiAudioMode.SURROUND)
    assert ["pactl", "set-default-sink", "alsa_output.pci-0000_00_1f.3.iec958-stereo"] not in commands
    assert any(
        command[:2] == ["pactl", "set-default-sink"]
        and "hdmi" in command[-1]
        for command in commands
    )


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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
        if key[0] == "set-sink-channel-map":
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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
        if key[0] == "set-sink-channel-map":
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


def test_play_speaker_test_surround_plays_indexed_channels(monkeypatch, tmp_path) -> None:
    """Surround speaker test writes each clip onto the matching sink channel index."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "pideck.surround51",
        "description": "Digital Surround 5.1 (HDMI)",
        "volume": {"a": {"value": 65536}},
        "channel_map": [
            "front-left",
            "front-right",
            "front-center",
            "lfe",
            "rear-left",
            "rear-right",
        ],
        "properties": {},
    }]
    written: list[Path] = []

    def run(command, **kwargs):
        commands.append(command)
        if command[0] == "paplay":
            assert "--no-remix" in command
            assert "--no-remap" in command
            assert command[1] == (
                "--channel-map=front-left,front-right,front-center,lfe,rear-left,rear-right"
            )
            return subprocess.CompletedProcess(command, 0, "", "")
        key = tuple(command[1:])
        if key == ("--format=json", "info"):
            return subprocess.CompletedProcess(
                command, 0, json.dumps({"default_sink_name": "pideck.surround51"}), "",
            )
        if key == ("--format=json", "list", "sinks"):
            return subprocess.CompletedProcess(command, 0, json.dumps(sinks), "")
        raise AssertionError(command)

    def fake_temp(**kwargs):
        path = tmp_path / f"speaker-{len(written)}.wav"
        path.write_bytes(b"")
        written.append(path)
        handle = type("Handle", (), {"name": str(path)})()
        return type(
            "Temp",
            (),
            {"__enter__": lambda self: handle, "__exit__": lambda self, *args: False},
        )()

    monkeypatch.setattr(PulseAudioGateway, "ensure_hdmi", lambda self, **kwargs: None)
    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    monkeypatch.setattr("pideck.infrastructure.system_audio.tempfile.NamedTemporaryFile", fake_temp)
    monkeypatch.setattr("pideck.infrastructure.system_audio.time.sleep", lambda _seconds: None)
    PulseAudioGateway().play_speaker_test(hdmi_mode=HdmiAudioMode.SURROUND, language="en")
    paplay = [command for command in commands if command[0] == "paplay"]
    assert len(paplay) == 6


def test_play_speaker_test_bitstream_plays_stereo_indices(monkeypatch, tmp_path) -> None:
    """Bitstream speaker test announces Front Left then Front Right only."""
    commands: list[list[str]] = []
    sinks = [{
        "name": "alsa_output.pci-hdmi.hdmi-stereo",
        "description": "HDMI Stereo",
        "volume": {"a": {"value": 65536}},
        "channel_map": ["front-left", "front-right"],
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
        if key == ("--format=json", "list", "modules"):
            return subprocess.CompletedProcess(command, 0, "[]", "")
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
            {"__enter__": lambda self: handle, "__exit__": lambda self, *args: False},
        )()

    monkeypatch.setattr(PulseAudioGateway, "ensure_hdmi", lambda self, **kwargs: None)
    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", run)
    monkeypatch.setattr("pideck.infrastructure.system_audio.tempfile.NamedTemporaryFile", fake_temp)
    monkeypatch.setattr("pideck.infrastructure.system_audio.time.sleep", lambda _seconds: None)
    PulseAudioGateway().play_speaker_test(hdmi_mode=HdmiAudioMode.BITSTREAM, language="de")
    paplay = [command for command in commands if command[0] == "paplay"]
    assert len(paplay) == 2


def test_speaker_test_directory_finds_shipped_english_clips() -> None:
    """Release assets include the English voice clips for every surround channel."""
    directory = PulseAudioGateway._speaker_test_directory("en")
    assert directory is not None
    for name in (
        "front-left",
        "front-center",
        "front-right",
        "rear-right",
        "rear-left",
        "lfe",
    ):
        assert (directory / f"{name}.wav").is_file()


@pytest.mark.parametrize("volume", [-1, 101, True])
def test_audio_rejects_invalid_volume_without_running_commands(monkeypatch, volume) -> None:
    """Never pass invalid volume input to the host audio service."""
    def unexpected(*args, **kwargs):
        raise AssertionError("command must not be executed")

    monkeypatch.setattr("pideck.infrastructure.system_audio.subprocess.run", unexpected)
    with pytest.raises(AudioError, match="Invalid audio volume"):
        PulseAudioGateway().set_volume(volume)
