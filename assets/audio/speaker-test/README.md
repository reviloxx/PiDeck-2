# Speaker-test voice clips

Mono 48 kHz 16-bit PCM WAVs used by Settings → Audio → Test speakers.

Filenames match PulseAudio channel names. Each clip is expanded onto the
matching index of the default sink’s channel map and played with
`paplay --no-remix --no-remap`.

Playback order is a room walk (front left → center → front right → rear right
→ rear left → subwoofer).

On HDMI→AVR, PiDeck relabels the real surround sink to the hardware wire order
(`pactl set-sink-channel-map`) so apps remix by name: NVIDIA/Intel use SMPTE
(FL FR RL RR FC LFE); Raspberry Pi vc4 uses CEA-861 6ch (FL FR LFE FC RL RR).
Any fallback remap sink stays hidden from Settings → Audio.

Regenerate with espeak-ng (example):

```bash
espeak-ng -v en-us -s 130 -w en/front-left.wav "Front Left"
espeak-ng -v de -s 130 -w de/front-left.wav "Vorne links"
# then resample to 48000 Hz if the tool writes another rate
```
