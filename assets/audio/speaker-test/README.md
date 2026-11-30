# Speaker-test voice clips

Mono 48 kHz 16-bit PCM WAVs used by Settings → Audio → Test speakers.

Filenames match PulseAudio channel names. Each clip is expanded onto the
matching index of the default sink’s channel map and played with
`paplay --no-remix --no-remap`.

Playback order is a room walk (front left → center → front right → rear right
→ rear left → subwoofer).

On HDMI→AVR, PiDeck keeps apps on CEA channel names while feeding the hardware
wire order. PulseAudio 17 cannot relabel ALSA sinks, so PiDeck installs exactly
one hidden `pideck.surround51` remap (Pi: FL FR LFE FC RL RR; many HDA: SMPTE).
Settings → Audio lists only the normal HDMI description — never Remapped
duplicates.

Regenerate with espeak-ng (example):

```bash
espeak-ng -v en-us -s 130 -w en/front-left.wav "Front Left"
espeak-ng -v de -s 130 -w de/front-left.wav "Vorne links"
# then resample to 48000 Hz if the tool writes another rate
```
