"""PulseAudio-compatible audio operations for Linux desktop sessions."""

from __future__ import annotations

import array
import json
import math
import os
import re
import subprocess
import tempfile
import time
import wave
from pathlib import Path
from typing import Any

from pideck.application.ports.audio import AudioError, AudioOutput, AudioState, HdmiAudioMode
from pideck.infrastructure.vc4_audio import reprobe, vc4_card_indices

_SINK_PREFIX = "sink:"
_PROFILE_PREFIX = "profile:"
_HDMI_PORT = re.compile(r"hdmi-(?:stereo|surround71|surround)(?:-(extra\d+))?", re.IGNORECASE)
_PASSTHROUGH_FORMATS = "pcm;ac3-iec61937;dts-iec61937;eac3-iec61937"
# Short: app starts wait for this on the UI thread. Loading took 0.04s on a Pi 5.
_HDMI_RECOVERY_SECONDS = 1.5
_HDMI_RECOVERY_POLL_SECONDS = 0.1
_SPEAKER_TEST_RATE = 48000
_SPEAKER_TEST_HZ = 440.0
_SPEAKER_TEST_SECONDS = 1.0
_SPEAKER_TEST_GAP_SECONDS = 0.35
# Client-facing CEA / WAV 5.1 names (Steam Link, Kodi, paplay).
_CEA_51_MAP = "front-left,front-right,front-center,lfe,rear-left,rear-right"
# NVIDIA/Intel HDA HDMI: Pulse already labels the sink FL FR RL RR FC LFE
# (matching the wire). Remap CEA client names onto those labels by name
# (verified live on Oliver's x86 AVR) — not positional SMPTE pairing.
_SMPTE_51_MAP = "front-left,front-right,front-center,lfe,rear-left,rear-right"
# Raspberry Pi vc4 HDMI: ALSA wire is FL FR LFE FC RL RR, but Pulse labels the
# sink as FL FR RL RR FC LFE. master_channel_map must use those Pulse labels that
# sit on the correct physical speakers (verified live on Oliver's Pi AVR).
_PI_HDMI_51_MAP = "front-left,front-right,rear-right,rear-left,front-center,lfe"
_REMAP_SINK_NAME = "pideck.surround51"
# Room-walk announce order; clip filenames match these Pulse channel names.
_SURROUND_ANNOUNCE = (
    "front-left",
    "front-center",
    "front-right",
    "rear-right",
    "rear-left",
    "lfe",
)
_STEREO_ANNOUNCE = (
    "front-left",
    "front-right",
)
_REAR_TO_SIDE = {
    "rear-left": "side-left",
    "rear-right": "side-right",
}


class PulseAudioGateway:
    """Operate a PulseAudio or PipeWire PulseAudio-compatible server."""

    def _run(self, *arguments: str) -> str:
        try:
            result = subprocess.run(
                ["pactl", *arguments],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise AudioError("The audio service is unavailable or timed out") from error
        if result.returncode:
            raise AudioError(result.stderr.strip() or "The audio service rejected the request")
        return result.stdout

    def _load_json(self, *arguments: str) -> Any:
        try:
            return json.loads(self._run("--format=json", *arguments))
        except json.JSONDecodeError as error:
            raise AudioError("The audio service returned invalid data") from error

    def inspect(self, *, hdmi_mode: HdmiAudioMode = HdmiAudioMode.SURROUND) -> AudioState:
        """Read HDMI sinks and inactive HDMI port profiles for ``hdmi_mode``."""
        info = self._load_json("info")
        sinks = self._load_json("list", "sinks")
        cards = self._load_json("list", "cards")
        if not isinstance(info, dict) or not isinstance(sinks, list) or not isinstance(cards, list):
            raise AudioError("The audio service returned invalid data")
        default = info.get("default_sink_name")
        display_default = default
        if isinstance(default, str) and self._is_pideck_remap_name(default):
            display_default = self._hardware_sink(default)
        all_sinks: list[AudioOutput] = []
        hdmi_sinks: list[AudioOutput] = []
        covered_ports: set[tuple[str, str]] = set()
        current: str | None = None
        current_volume: int | None = None
        remap_volume: int | None = None
        for sink in sinks:
            if not isinstance(sink, dict):
                continue
            name = sink.get("name")
            if isinstance(name, str) and self._is_pideck_remap_name(name):
                _, volume = self._parse_sink(sink)
                if name == default or remap_volume is None:
                    remap_volume = volume
                continue
            output, volume = self._parse_sink(sink)
            all_sinks.append(output)
            if output.name == display_default or output.name == default:
                current = output.identifier
                if output.name == default or remap_volume is None:
                    current_volume = volume
                else:
                    current_volume = remap_volume
            if not self._sink_is_hdmi(sink):
                continue
            hdmi_sinks.append(output)
            port = self._sink_hdmi_port(sink)
            card_name = self._sink_card_name(sink, cards)
            if port is not None and card_name is not None:
                covered_ports.add((card_name, port))
        if (
            isinstance(default, str)
            and self._is_pideck_remap_name(default)
            and remap_volume is not None
        ):
            current_volume = remap_volume
        profile_outputs = self._inactive_hdmi_profiles(cards, covered_ports, hdmi_mode)
        if hdmi_sinks or profile_outputs:
            outputs = hdmi_sinks + profile_outputs
        else:
            outputs = all_sinks
        if current_volume is None or current is None:
            raise AudioError("No active audio output is available")
        identifiers = {output.identifier for output in outputs}
        if current not in identifiers:
            if hdmi_sinks:
                current = hdmi_sinks[0].identifier
            elif outputs:
                current = outputs[0].identifier
        return AudioState(tuple(outputs), current, current_volume)

    def set_output(
        self,
        identifier: str,
        *,
        hdmi_mode: HdmiAudioMode = HdmiAudioMode.SURROUND,
    ) -> None:
        """Change the default sink and apply the chosen HDMI mode on that port."""
        if not isinstance(identifier, str) or not identifier:
            raise AudioError("Invalid audio output")
        if identifier.startswith(_PROFILE_PREFIX):
            sink_name = self._activate_profile(identifier)
        elif identifier.startswith(_SINK_PREFIX):
            sink_name = self._resolve_sink(identifier)
            if self._is_pideck_remap_name(sink_name):
                sink_name = self._hardware_sink(sink_name)
        else:
            raise AudioError("Invalid audio output")
        sink_name = self._promote_hdmi(sink_name, hdmi_mode) or sink_name
        if hdmi_mode is HdmiAudioMode.SURROUND:
            sink_name = self._apply_surround_channel_layout(sink_name)
        else:
            self._unload_pideck_remap()
        self._run("set-default-sink", sink_name)
        if hdmi_mode is HdmiAudioMode.BITSTREAM:
            self._enable_passthrough_formats(sink_name)

    def ensure_hdmi(self, *, hdmi_mode: HdmiAudioMode = HdmiAudioMode.SURROUND) -> None:
        """Promote an HDMI sink for surround PCM or bitstream passthrough.

        Never keeps motherboard S/PDIF or analog as the default: if Pulse has
        drifted there (common after mode flaps), switch to a live HDMI sink
        first, then apply the requested profile/remap.
        """
        info = self._load_json("info")
        if not isinstance(info, dict):
            raise AudioError("The audio service returned invalid data")
        default = info.get("default_sink_name")
        if not isinstance(default, str) or not default:
            raise AudioError("No active audio output is available")
        hardware = self._hardware_sink(default)
        if not self._hardware_sink_is_hdmi(hardware):
            hdmi = self._preferred_hdmi_hardware_sink(hdmi_mode)
            if hdmi is None and self.recover_missing_hdmi():
                hdmi = self._preferred_hdmi_hardware_sink(hdmi_mode)
            if hdmi is None:
                raise AudioError("No HDMI audio output is available")
            hardware = hdmi
        promoted = self._promote_hdmi(hardware, hdmi_mode)
        sink_name = promoted or hardware
        if hdmi_mode is HdmiAudioMode.SURROUND:
            sink_name = self._apply_surround_channel_layout(sink_name)
        else:
            self._unload_pideck_remap()
        self._run("set-default-sink", sink_name)
        if hdmi_mode is HdmiAudioMode.BITSTREAM:
            self._enable_passthrough_formats(sink_name)

    def recover_missing_hdmi(self) -> bool:
        """Reload Raspberry Pi HDMI cards PulseAudio dropped while no display was on.

        Returns True only when an HDMI sink newly appeared. Without a vc4 card
        this neither contacts the audio server nor opens a device.
        """
        indices = vc4_card_indices()
        if not indices or self._has_hdmi_sink():
            return False
        loaded = self._loaded_alsa_cards()
        # A list, not a generator: every missing card must be probed.
        if not any([reprobe(index) for index in indices if str(index) not in loaded]):
            return False
        deadline = time.monotonic() + _HDMI_RECOVERY_SECONDS
        while not self._has_hdmi_sink():
            if time.monotonic() >= deadline:
                return False
            self._sleep(_HDMI_RECOVERY_POLL_SECONDS)
        return True

    def _has_hdmi_sink(self) -> bool:
        return self._preferred_hdmi_hardware_sink(HdmiAudioMode.SURROUND) is not None

    def _loaded_alsa_cards(self) -> set[str]:
        cards = self._load_json("list", "cards")
        if not isinstance(cards, list):
            raise AudioError("The audio service returned invalid data")
        loaded: set[str] = set()
        for card in cards:
            properties = card.get("properties") if isinstance(card, dict) else None
            if isinstance(properties, dict):
                loaded.add(str(properties.get("alsa.card")))
        return loaded

    def apply_preferences(
        self,
        *,
        default: str | None,
        hdmi_mode: HdmiAudioMode = HdmiAudioMode.SURROUND,
    ) -> None:
        """Apply a saved default output and HDMI mode, falling back to ensure_hdmi."""
        if default is not None:
            try:
                self.set_output(default, hdmi_mode=hdmi_mode)
                return
            except AudioError:
                pass
        self.ensure_hdmi(hdmi_mode=hdmi_mode)

    def set_volume(self, volume: int) -> None:
        """Set the default output volume without raising it above 100 percent."""
        if type(volume) is not int or not 0 <= volume <= 100:
            raise AudioError("Invalid audio volume")
        self._run("set-sink-volume", "@DEFAULT_SINK@", f"{volume}%")

    def play_speaker_test(
        self,
        *,
        hdmi_mode: HdmiAudioMode = HdmiAudioMode.SURROUND,
        language: str = "en",
    ) -> None:
        """Announce each speaker on the matching sink channel index (no mono remix)."""
        self.ensure_hdmi(hdmi_mode=hdmi_mode)
        info = self._load_json("info")
        if not isinstance(info, dict):
            raise AudioError("The audio service returned invalid data")
        sink_name = info.get("default_sink_name")
        if not isinstance(sink_name, str) or not sink_name:
            raise AudioError("No active audio output is available")
        channel_map = self._sink_channel_map_names(sink_name)
        if not channel_map:
            raise AudioError("The active output has no channel map")
        announce = _SURROUND_ANNOUNCE if hdmi_mode is HdmiAudioMode.SURROUND else _STEREO_ANNOUNCE
        directory = self._speaker_test_directory(language)
        map_argument = ",".join(channel_map)
        for index, channel in enumerate(announce):
            if index and _SPEAKER_TEST_GAP_SECONDS > 0:
                self._sleep(_SPEAKER_TEST_GAP_SECONDS)
            slot = self._channel_index(channel_map, channel)
            if slot is None:
                raise AudioError(f"The active output has no {channel} channel")
            mono = b""
            if directory is not None:
                clip = directory / f"{channel}.wav"
                if clip.is_file():
                    mono = self._read_mono_pcm(clip)
            if not mono:
                mono = self._mono_tone_pcm()
            path: Path | None = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as handle:
                    path = Path(handle.name)
                self._write_indexed_channel_wav(path, channels=len(channel_map), active=slot, mono=mono)
                self._paplay_indexed(path, channel_map=map_argument)
            finally:
                if path is not None:
                    path.unlink(missing_ok=True)

    @staticmethod
    def _sleep(seconds: float) -> None:
        time.sleep(seconds)

    def _paplay_indexed(self, path: Path, *, channel_map: str) -> None:
        """Play a multi-channel WAV with a 1:1 index map (no remix/remap)."""
        try:
            result = subprocess.run(
                [
                    "paplay",
                    f"--channel-map={channel_map}",
                    "--no-remix",
                    "--no-remap",
                    str(path),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
                env={**os.environ, "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise AudioError("The speaker test could not be played") from error
        if result.returncode:
            raise AudioError(result.stderr.strip() or "The speaker test could not be played")

    @staticmethod
    def _speaker_test_directory(language: str) -> Path | None:
        lang = "de" if language.lower().startswith("de") else "en"
        here = Path(__file__).resolve()
        candidates = (
            here.parents[3] / "assets" / "audio" / "speaker-test" / lang,
            Path("/usr/lib/pideck/current/assets/audio/speaker-test") / lang,
            Path("/usr/share/pideck/assets/audio/speaker-test") / lang,
        )
        for path in candidates:
            if path.is_dir():
                return path
        return None

    @staticmethod
    def _read_mono_pcm(path: Path) -> bytes:
        with wave.open(str(path), "rb") as wav:
            if wav.getnchannels() != 1 or wav.getsampwidth() != 2:
                raise AudioError("Speaker test clip must be mono 16-bit PCM")
            if wav.getframerate() != _SPEAKER_TEST_RATE:
                raise AudioError("Speaker test clip sample rate mismatch")
            return wav.readframes(wav.getnframes())

    @staticmethod
    def _mono_tone_pcm() -> bytes:
        frames = int(_SPEAKER_TEST_RATE * _SPEAKER_TEST_SECONDS)
        samples = array.array("h")
        for index in range(frames):
            samples.append(
                int(
                    0.4
                    * 32767
                    * math.sin(2.0 * math.pi * _SPEAKER_TEST_HZ * index / _SPEAKER_TEST_RATE)
                )
            )
        return samples.tobytes()

    @staticmethod
    def _write_indexed_channel_wav(
        path: Path,
        *,
        channels: int,
        active: int,
        mono: bytes,
    ) -> None:
        """Write multi-channel PCM with mono samples only on ``active``."""
        if channels < 1 or not 0 <= active < channels:
            raise AudioError("Invalid speaker test channel")
        samples = array.array("h")
        samples.frombytes(mono)
        output = array.array("h")
        for sample in samples:
            for channel in range(channels):
                output.append(sample if channel == active else 0)
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(channels)
            wav.setsampwidth(2)
            wav.setframerate(_SPEAKER_TEST_RATE)
            wav.writeframes(output.tobytes())

    @staticmethod
    def _channel_index(channel_map: list[str], channel: str) -> int | None:
        aliases = [channel]
        side = _REAR_TO_SIDE.get(channel)
        if side is not None:
            aliases.append(side)
        for alias in aliases:
            try:
                return channel_map.index(alias)
            except ValueError:
                continue
        return None

    def _sink_channel_map_names(self, sink_name: str) -> list[str]:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            raise AudioError("The audio service returned invalid data")
        for sink in sinks:
            if not isinstance(sink, dict) or sink.get("name") != sink_name:
                continue
            raw = sink.get("channel_map")
            if isinstance(raw, list):
                names = [str(item) for item in raw if isinstance(item, str) and item]
                if names:
                    return names
            if isinstance(raw, str) and raw.strip():
                return [part.strip() for part in raw.split(",") if part.strip()]
        return []

    def _apply_surround_channel_layout(self, sink_name: str) -> str:
        """Expose CEA channel names while feeding the device HDMI wire order.

        PulseAudio 17 cannot ``set-sink-channel-map`` on ALSA sinks, and Pulse
        often mislabels HDMI 5.1 (Pi wire is FL FR LFE FC RL RR; many HDA use
        SMPTE). Use exactly one hidden ``pideck.surround51`` remap so apps keep
        CEA names. Never stack ``pideck.surround51.N`` duplicates in the UI.
        """
        master = self._hardware_sink(sink_name)
        if self._is_pideck_remap_name(master):
            return sink_name
        if not self._needs_hdmi_wire_relabel(master):
            self._unload_pideck_remap()
            return master
        wire_map = self._wire_channel_map_for_sink(master)
        existing = self._existing_surround_remap(master, wire_map)
        if existing is not None:
            self._unload_pideck_remap(keep=existing)
            return existing
        try:
            self._run("set-sink-channel-map", master, wire_map)
        except AudioError:
            return self._ensure_surround_remap(master, wire_map)
        self._unload_pideck_remap()
        return master

    def _needs_hdmi_wire_relabel(self, sink_name: str) -> bool:
        """Return True for 5.1 HDMI sinks that need wire-order channel labels."""
        properties = self._sink_properties(sink_name)
        profile = str(properties.get("device.profile.name", "")).lower()
        blob = self._sink_identity_blob(sink_name, properties, profile)
        if "surround71" in blob or "7.1" in blob:
            return False
        if "hdmi" not in blob:
            return False
        if "surround" in blob:
            return True
        return len(self._sink_channel_map_names(sink_name)) == 6

    @staticmethod
    def _sink_identity_blob(sink_name: str, properties: dict[str, object], profile: str = "") -> str:
        driver = str(properties.get("alsa.driver_name", "")).lower()
        card = str(properties.get("alsa.card_name", "")).lower()
        vendor = str(properties.get("device.vendor.name", "")).lower()
        description = str(properties.get("device.description", "")).lower()
        return f"{driver} {card} {vendor} {description} {sink_name} {profile}".lower()

    def _is_raspberry_pi_hdmi(self, sink_name: str) -> bool:
        """Detect vc4 / bcm HDMI sinks (CEA-861 6ch: FL FR LFE FC RL RR)."""
        properties = self._sink_properties(sink_name)
        blob = self._sink_identity_blob(sink_name, properties)
        return any(
            token in blob
            for token in ("vc4", "bcm2835", "bcm2711", "bcm2712", "raspberry", "platform-hdmi")
        )

    def _wire_channel_map_for_sink(self, sink_name: str) -> str:
        """Return the HDMI PCM wire-order map for the ALSA sink."""
        if self._is_raspberry_pi_hdmi(sink_name):
            return _PI_HDMI_51_MAP
        return _SMPTE_51_MAP

    def _sink_properties(self, sink_name: str) -> dict[str, object]:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            raise AudioError("The audio service returned invalid data")
        for sink in sinks:
            if isinstance(sink, dict) and sink.get("name") == sink_name:
                props = sink.get("properties")
                return props if isinstance(props, dict) else {}
        return {}

    @staticmethod
    def _is_pideck_remap_name(name: str) -> bool:
        """True for ``pideck.surround51`` and Pulse-renamed ``pideck.surround51.N``."""
        return name == _REMAP_SINK_NAME or name.startswith(f"{_REMAP_SINK_NAME}.")

    def _hardware_sink(self, sink_name: str) -> str:
        """Walk remap masters until the underlying ALSA (or non-remap) sink."""
        current = sink_name
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            if not self._is_pideck_remap_name(current):
                return current
            master = self._unwrap_remap_sink(current)
            if master is None or master == current:
                return current
            current = master
        return sink_name

    def _ensure_surround_remap(self, master: str, wire_map: str) -> str:
        """Install exactly one CEA→wire remap; purge any previous pideck remaps."""
        master = self._hardware_sink(master)
        self._unload_pideck_remap()
        self._run(
            "load-module",
            "module-remap-sink",
            f"sink_name={_REMAP_SINK_NAME}",
            f"master={master}",
            "channels=6",
            f"channel_map={_CEA_51_MAP}",
            f"master_channel_map={wire_map}",
            "remix=no",
        )
        if self._sink_exists(_REMAP_SINK_NAME):
            return _REMAP_SINK_NAME
        # Pulse renames when the name is still taken; pick the newest match.
        for name in reversed(self._pideck_remap_sink_names()):
            return name
        return _REMAP_SINK_NAME

    def _existing_surround_remap(self, master: str, wire_map: str) -> str | None:
        """Return the remap sink name when a correct single mapping already exists."""
        master = self._hardware_sink(master)
        expected = (
            f"sink_name={_REMAP_SINK_NAME}",
            f"master={master}",
            f"channel_map={_CEA_51_MAP}",
            f"master_channel_map={wire_map}",
        )
        try:
            modules = self._load_json("list", "modules")
        except AudioError:
            return None
        if not isinstance(modules, list):
            return None
        matches: list[str] = []
        for module in modules:
            if not isinstance(module, dict) or module.get("name") != "module-remap-sink":
                continue
            argument = str(module.get("argument") or module.get("arguments") or "")
            if all(token in argument for token in expected):
                matches.append(_REMAP_SINK_NAME)
        names = self._pideck_remap_sink_names()
        if len(matches) == 1 and names == [_REMAP_SINK_NAME]:
            return _REMAP_SINK_NAME
        if len(matches) >= 1 and len(names) == 1 and names[0].startswith(_REMAP_SINK_NAME):
            # One Pulse-renamed sink whose module args still request the canonical name.
            return names[0]
        return None

    def _pideck_remap_sink_names(self) -> list[str]:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            return []
        names: list[str] = []
        for sink in sinks:
            if not isinstance(sink, dict):
                continue
            name = sink.get("name")
            if isinstance(name, str) and self._is_pideck_remap_name(name):
                names.append(name)
        return names

    def _sink_owner_module(self, sink_name: str) -> int | None:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            return None
        for sink in sinks:
            if isinstance(sink, dict) and sink.get("name") == sink_name:
                index = sink.get("owner_module")
                return index if type(index) is int else None
        return None

    def _unload_pideck_remap(self, *, keep: str | None = None) -> None:
        """Unload every pideck surround remap module (except ``keep`` when set)."""
        keep_index = self._sink_owner_module(keep) if keep is not None else None
        try:
            modules = self._load_json("list", "modules")
        except AudioError:
            return
        if not isinstance(modules, list):
            return
        for module in modules:
            if not isinstance(module, dict) or module.get("name") != "module-remap-sink":
                continue
            argument = str(module.get("argument") or module.get("arguments") or "")
            if _REMAP_SINK_NAME not in argument:
                continue
            index = module.get("index")
            if type(index) is not int:
                continue
            if keep_index is not None and index == keep_index:
                continue
            try:
                self._run("unload-module", str(index))
            except AudioError:
                continue

    def _unwrap_remap_sink(self, sink_name: str) -> str | None:
        """Return the master behind a pideck.surround51* remap sink."""
        if not self._is_pideck_remap_name(sink_name):
            return None
        properties = self._sink_properties(sink_name)
        master = properties.get("device.master_device")
        if isinstance(master, str) and master:
            return master
        try:
            modules = self._load_json("list", "modules")
        except AudioError:
            return None
        if not isinstance(modules, list):
            return None
        for module in modules:
            if not isinstance(module, dict) or module.get("name") != "module-remap-sink":
                continue
            argument = str(module.get("argument") or module.get("arguments") or "")
            if _REMAP_SINK_NAME not in argument:
                continue
            match = re.search(r"master=(\S+)", argument)
            if match is not None:
                return match.group(1)
        return None

    def _resolve_sink(self, identifier: str) -> str:
        sink_name = identifier[len(_SINK_PREFIX) :]
        if not sink_name or not self._sink_exists(sink_name):
            raise AudioError("The selected audio output is unavailable")
        return sink_name

    def _activate_profile(self, identifier: str) -> str:
        card_name, profile_name = self._parse_profile_identifier(identifier)
        self._run("set-card-profile", card_name, profile_name)
        sink_name = self._find_sink_for_card(card_name, profile_name)
        if sink_name is None:
            raise AudioError("The selected audio output is unavailable")
        return sink_name

    def _parse_profile_identifier(self, identifier: str) -> tuple[str, str]:
        remainder = identifier[len(_PROFILE_PREFIX) :]
        card_name, separator, profile_name = remainder.partition(":")
        if not separator or not card_name or not profile_name:
            raise AudioError("Invalid audio output")
        return card_name, profile_name

    def _parse_sink(self, sink: object) -> tuple[AudioOutput, int | None]:
        if not isinstance(sink, dict):
            raise AudioError("The audio service returned invalid output data")
        name = sink.get("name")
        description = sink.get("description")
        if not isinstance(name, str) or not name:
            raise AudioError("The audio service returned invalid output data")
        if not isinstance(description, str) or not description:
            description = name
        volume = self._average_volume(sink.get("volume"))
        return AudioOutput(f"{_SINK_PREFIX}{name}", name, description), volume

    def _average_volume(self, volume: object) -> int | None:
        if not isinstance(volume, dict) or not volume:
            return None
        channels: list[int] = []
        for item in volume.values():
            if not isinstance(item, dict):
                raise AudioError("The audio service returned invalid volume data")
            value = item.get("value")
            if type(value) is not int or value < 0:
                raise AudioError("The audio service returned invalid volume data")
            channels.append(value)
        if not channels:
            return None
        return min(100, round(sum(channels) / len(channels) * 100 / 65536))

    def _sink_exists(self, sink_name: str) -> bool:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            raise AudioError("The audio service returned invalid data")
        for sink in sinks:
            if isinstance(sink, dict) and sink.get("name") == sink_name:
                return True
        return False

    def _enable_passthrough_formats(self, sink_name: str) -> None:
        """Allow AC3/DTS/EAC3 bitstream on the sink when the server supports it."""
        try:
            self._run("set-sink-formats", sink_name, _PASSTHROUGH_FORMATS)
        except AudioError:
            return

    def _hardware_sink_is_hdmi(self, sink_name: str) -> bool:
        """Return whether *sink_name* is an HDMI (or PiDeck HDMI remap) output."""
        if self._is_pideck_remap_name(sink_name):
            return True
        if "hdmi" in sink_name.lower():
            return True
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            return False
        for sink in sinks:
            if isinstance(sink, dict) and sink.get("name") == sink_name:
                return self._sink_is_hdmi(sink)
        return False

    def _preferred_hdmi_hardware_sink(self, hdmi_mode: HdmiAudioMode) -> str | None:
        """Pick a live HDMI sink, preferring surround or stereo for *hdmi_mode*."""
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            raise AudioError("The audio service returned invalid data")
        prefer_surround = hdmi_mode is HdmiAudioMode.SURROUND
        candidates: list[tuple[int, str]] = []
        for sink in sinks:
            if not self._sink_is_hdmi(sink) or not isinstance(sink, dict):
                continue
            name = sink.get("name")
            if not isinstance(name, str) or not name or self._is_pideck_remap_name(name):
                continue
            lower = name.lower()
            if prefer_surround:
                score = 0 if "surround" in lower and "surround71" not in lower else 1
            else:
                score = 0 if "stereo" in lower and "surround" not in lower else 1
            candidates.append((score, name))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][1]

    @staticmethod
    def _sink_is_hdmi(sink: object) -> bool:
        if not isinstance(sink, dict):
            return False
        name = sink.get("name") if isinstance(sink.get("name"), str) else ""
        description = sink.get("description") if isinstance(sink.get("description"), str) else ""
        properties = sink.get("properties") if isinstance(sink.get("properties"), dict) else {}
        profile = properties.get("device.profile.name") if isinstance(properties.get("device.profile.name"), str) else ""
        return "hdmi" in f"{name} {description} {profile}".lower()

    @classmethod
    def _hdmi_port_key(cls, text: str) -> str | None:
        match = _HDMI_PORT.search(text)
        if match is None:
            return None
        return match.group(1) or ""

    @classmethod
    def _sink_hdmi_port(cls, sink: object) -> str | None:
        if not isinstance(sink, dict):
            return None
        properties = sink.get("properties") if isinstance(sink.get("properties"), dict) else {}
        profile = properties.get("device.profile.name")
        if isinstance(profile, str):
            port = cls._hdmi_port_key(profile)
            if port is not None:
                return port
        name = sink.get("name")
        if isinstance(name, str):
            return cls._hdmi_port_key(name)
        return None

    @staticmethod
    def _sink_card_name(sink: object, cards: list[object]) -> str | None:
        if not isinstance(sink, dict):
            return None
        properties = sink.get("properties") if isinstance(sink.get("properties"), dict) else {}
        alsa_card = properties.get("alsa.card")
        name = sink.get("name") if isinstance(sink.get("name"), str) else ""
        for card in cards:
            if not isinstance(card, dict):
                continue
            card_name = card.get("name")
            if not isinstance(card_name, str):
                continue
            index = card.get("index")
            if str(alsa_card).isdigit() and type(index) is int and int(alsa_card) == index:
                return card_name
            if card_name.startswith("alsa_card."):
                suffix = card_name.removeprefix("alsa_card.")
                if name.startswith(f"alsa_output.{suffix}"):
                    return card_name
        return None

    def _inactive_hdmi_profiles(
        self,
        cards: list[object],
        covered_ports: set[tuple[str, str]],
        hdmi_mode: HdmiAudioMode,
    ) -> list[AudioOutput]:
        """One inactive HDMI profile per port for the selected mode."""
        best: dict[tuple[str, str], tuple[int, str, str]] = {}
        for card in cards:
            if not isinstance(card, dict):
                raise AudioError("The audio service returned invalid output data")
            card_name = card.get("name")
            active = card.get("active_profile")
            profiles = card.get("profiles")
            if not isinstance(card_name, str) or not card_name:
                raise AudioError("The audio service returned invalid output data")
            if not isinstance(profiles, dict):
                raise AudioError("The audio service returned invalid output data")
            for profile_name, details in profiles.items():
                if not isinstance(profile_name, str) or not profile_name or profile_name == "off":
                    continue
                if profile_name == active:
                    continue
                port = self._hdmi_port_key(profile_name)
                if port is None:
                    continue
                score = self._hdmi_profile_score(profile_name, hdmi_mode)
                if score is None:
                    continue
                key = (card_name, port)
                if key in covered_ports:
                    continue
                description = profile_name
                if isinstance(details, dict):
                    label = details.get("description")
                    if isinstance(label, str) and label:
                        description = label
                previous = best.get(key)
                if previous is None or score < previous[0]:
                    best[key] = (score, profile_name, description)
        outputs: list[AudioOutput] = []
        for card_name, port in sorted(best, key=lambda item: (item[0], item[1])):
            _score, profile_name, description = best[(card_name, port)]
            outputs.append(
                AudioOutput(
                    f"{_PROFILE_PREFIX}{card_name}:{profile_name}",
                    profile_name,
                    description,
                )
            )
        return outputs

    @staticmethod
    def _hdmi_profile_score(profile_name: str, hdmi_mode: HdmiAudioMode) -> int | None:
        """Lower is better for the active HDMI mode."""
        lower = profile_name.lower()
        if "hdmi" not in lower:
            return None
        if hdmi_mode is HdmiAudioMode.BITSTREAM:
            if "surround71" in lower or "7.1" in lower:
                return 2
            if "surround" in lower:
                return 1
            if "stereo" in lower:
                return 0
            return None
        if "surround71" in lower or "7.1" in lower:
            return 1
        if "surround" in lower:
            return 0
        if "stereo" in lower:
            return 2
        return None

    def _promote_hdmi(self, sink_name: str, hdmi_mode: HdmiAudioMode) -> str | None:
        """Switch the sink's card to the preferred profile on the same HDMI port."""
        card = self._card_for_sink(sink_name)
        if card is None:
            return None
        card_name, active, profiles = card
        if hdmi_mode is HdmiAudioMode.BITSTREAM:
            if self._is_hdmi_stereo_profile(active):
                return sink_name
            port = self._hdmi_port_key(active or "") or self._hdmi_port_key(sink_name)
            profile = self._best_hdmi_stereo_profile(profiles, port_key=port)
        else:
            if self._is_hdmi_surround_51_profile(active):
                return sink_name
            port = self._hdmi_port_key(active or "") or self._hdmi_port_key(sink_name)
            profile = self._best_hdmi_surround_profile(profiles, port_key=port)
        if profile is None:
            return None
        self._run("set-card-profile", card_name, profile)
        found = self._find_sink_for_card(card_name, profile)
        return found or sink_name

    def _card_for_sink(self, sink_name: str) -> tuple[str, str | None, dict[str, object]] | None:
        sinks = self._load_json("list", "sinks")
        cards = self._load_json("list", "cards")
        if not isinstance(sinks, list) or not isinstance(cards, list):
            raise AudioError("The audio service returned invalid data")
        sink_props: dict[str, object] = {}
        for sink in sinks:
            if isinstance(sink, dict) and sink.get("name") == sink_name:
                props = sink.get("properties")
                if isinstance(props, dict):
                    sink_props = props
                break
        else:
            return None
        alsa_card = sink_props.get("alsa.card")
        for card in cards:
            if not isinstance(card, dict):
                continue
            card_name = card.get("name")
            profiles = card.get("profiles")
            active = card.get("active_profile")
            if not isinstance(card_name, str) or not isinstance(profiles, dict):
                continue
            index = card.get("index")
            if str(alsa_card).isdigit() and type(index) is int and int(alsa_card) == index:
                return card_name, active if isinstance(active, str) else None, profiles
            if card_name.startswith("alsa_card."):
                suffix = card_name.removeprefix("alsa_card.")
                if sink_name.startswith(f"alsa_output.{suffix}"):
                    return card_name, active if isinstance(active, str) else None, profiles
        return None

    @staticmethod
    def _is_hdmi_stereo_profile(profile: str | None) -> bool:
        if not isinstance(profile, str):
            return False
        lower = profile.lower()
        return "hdmi" in lower and "stereo" in lower and "surround" not in lower

    @staticmethod
    def _is_hdmi_surround_51_profile(profile: str | None) -> bool:
        if not isinstance(profile, str):
            return False
        lower = profile.lower()
        return "hdmi" in lower and "surround" in lower and "surround71" not in lower and "7.1" not in lower

    @classmethod
    def _best_hdmi_stereo_profile(
        cls,
        profiles: dict[str, object],
        *,
        port_key: str | None,
    ) -> str | None:
        for name in profiles:
            if not isinstance(name, str) or name == "off":
                continue
            if not cls._is_hdmi_stereo_profile(name):
                continue
            this_port = cls._hdmi_port_key(name)
            if port_key is not None and this_port != port_key:
                continue
            return name
        return None

    @classmethod
    def _best_hdmi_surround_profile(
        cls,
        profiles: dict[str, object],
        *,
        port_key: str | None,
    ) -> str | None:
        candidates: list[tuple[int, str]] = []
        for name in profiles:
            if not isinstance(name, str) or name == "off":
                continue
            lower = name.lower()
            if "hdmi" not in lower or "surround" not in lower:
                continue
            this_port = cls._hdmi_port_key(name)
            if port_key is not None and this_port != port_key:
                continue
            priority = 1 if ("surround71" in lower or "7.1" in lower) else 0
            candidates.append((priority, name))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][1]

    def _find_sink_for_card(self, card_name: str, profile_name: str) -> str | None:
        sinks = self._load_json("list", "sinks")
        if not isinstance(sinks, list):
            raise AudioError("The audio service returned invalid data")
        card_index = self._card_index(card_name)
        preferred: str | None = None
        fallback: str | None = None
        for sink in sinks:
            if not isinstance(sink, dict):
                continue
            name = sink.get("name")
            if not isinstance(name, str) or not name:
                continue
            properties = sink.get("properties") if isinstance(sink.get("properties"), dict) else {}
            alsa_card = properties.get("alsa.card")
            profile = properties.get("device.profile.name")
            card_match = False
            if card_index is not None and str(alsa_card) == str(card_index):
                card_match = True
            elif card_name.startswith("alsa_card."):
                suffix = card_name.removeprefix("alsa_card.")
                if name.startswith(f"alsa_output.{suffix}"):
                    card_match = True
            if not card_match:
                continue
            if profile == profile_name:
                return name
            if preferred is None and isinstance(profile, str) and profile in profile_name:
                preferred = name
            if fallback is None:
                fallback = name
        return preferred or fallback

    def _card_index(self, card_name: str) -> int | None:
        cards = self._load_json("list", "cards")
        if not isinstance(cards, list):
            raise AudioError("The audio service returned invalid data")
        for card in cards:
            if isinstance(card, dict) and card.get("name") == card_name:
                index = card.get("index")
                if type(index) is int:
                    return index
        return None
