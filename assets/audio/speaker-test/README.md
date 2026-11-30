# Speaker-test voice clips

Mono 48 kHz 16-bit PCM WAVs used by Settings → Audio → Test speakers.

Filenames match PulseAudio channel names. Each clip is expanded onto the
matching index of the default sink’s channel map and played with
`paplay --no-remix --no-remap`.

Playback order is a room walk (front left → center → front right → rear right
→ rear left → subwoofer).

On HDMI→AVR, PiDeck keeps apps on CEA channel names while feeding the hardware
wire order via one hidden `pideck.surround51` remap. Many HDA cards use SMPTE
labels; Pi vc4 is mislabeled by Pulse as FL FR RL RR FC LFE while the wire is
FL FR LFE FC RL RR, so the Pi master map is
`FL,FR,RR,RL,FC,LFE` (Pulse names → physical speakers). Settings → Audio lists
only the normal HDMI description — never Remapped duplicates.

Regenerate with espeak-ng (example):

```bash
espeak-ng -v en-us -s 130 -w en/front-left.wav "Front Left"
espeak-ng -v de -s 130 -w de/front-left.wav "Vorne links"
# then resample to 48000 Hz if the tool writes another rate
```
