"""CLI entry for temporary HDMI stereo/surround switches (Kodi trailers)."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from pideck.application.ports.audio import AudioError, HdmiAudioMode
from pideck.infrastructure.audio_preferences import AudioPreferencesStore
from pideck.infrastructure.system_audio import PulseAudioGateway

_REMAP = "pideck.surround51"
_DEFAULT_AUDIO_YAML = Path.home() / ".config" / "pideck" / "audio.yaml"


def _current_sink(gateway: PulseAudioGateway) -> str:
    try:
        return gateway._run("get-default-sink").strip()
    except AudioError:
        return ""


def _sink_matches(mode: HdmiAudioMode, sink: str) -> bool:
    name = (sink or "").lower()
    if not name or name == "auto_null" or name.endswith(".monitor"):
        return False
    if mode is HdmiAudioMode.BITSTREAM:
        return "hdmi-stereo" in name and "surround" not in name
    return name == _REMAP or ("hdmi-surround" in name and "stereo" not in name)


def apply_hdmi_mode(
    mode: HdmiAudioMode,
    *,
    gateway: PulseAudioGateway | None = None,
    attempts: int = 15,
) -> str:
    """Apply ``mode`` and return the default sink once it matches (or best effort)."""
    audio = gateway or PulseAudioGateway()
    last = ""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            audio.ensure_hdmi(hdmi_mode=mode)
        except AudioError as error:
            last_error = error
        time.sleep(0.15 if attempt < 5 else 0.3)
        last = _current_sink(audio)
        if not _sink_matches(mode, last):
            continue
        if mode is HdmiAudioMode.SURROUND and last != _REMAP:
            try:
                audio.ensure_hdmi(hdmi_mode=mode)
            except AudioError:
                pass
            time.sleep(0.2)
            last = _current_sink(audio) or last
        return last
    try:
        audio.ensure_hdmi(hdmi_mode=mode)
        last = _current_sink(audio)
    except AudioError as error:
        last_error = error
    if _sink_matches(mode, last):
        return last
    message = f"failed to set {mode.value}; sink={last!r}"
    if last_error is not None:
        message += f"; last_error={last_error}"
    raise AudioError(message)


def resolve_mode(argument: str, *, preferences_path: Path | None = None) -> HdmiAudioMode:
    """Map CLI tokens to an HDMI mode (``restore`` uses saved audio preferences)."""
    token = argument.strip().lower()
    if token in {"stereo", "bitstream"}:
        return HdmiAudioMode.BITSTREAM
    if token == "surround":
        return HdmiAudioMode.SURROUND
    if token == "restore":
        path = preferences_path or _DEFAULT_AUDIO_YAML
        try:
            return AudioPreferencesStore(path).load().hdmi_mode
        except AudioError:
            return HdmiAudioMode.SURROUND
    raise ValueError(f"unknown mode {argument!r}")


def main(argv: list[str] | None = None) -> int:
    """``pideck-hdmi-mode surround|stereo|restore`` — print the resulting sink."""
    parser = argparse.ArgumentParser(prog="pideck-hdmi-mode")
    parser.add_argument(
        "mode",
        choices=("surround", "stereo", "bitstream", "restore"),
        help="HDMI mode to apply (restore uses ~/.config/pideck/audio.yaml)",
    )
    args = parser.parse_args(argv)
    try:
        wanted = resolve_mode(args.mode)
        sink = apply_hdmi_mode(wanted)
    except (AudioError, ValueError) as error:
        print(str(error), file=sys.stderr)
        # Callers still want the last sink name when ensure partially ran.
        try:
            sink = _current_sink(PulseAudioGateway()) or "auto_null"
        except Exception:  # noqa: BLE001
            sink = "auto_null"
        print(sink)
        return 1
    print(sink)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
