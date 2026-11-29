# Speaker-test voice clips

Mono 48 kHz 16-bit PCM WAVs used by Settings → Audio → Test speakers.

Filenames match PulseAudio channel names. Each clip is played as mono with
`paplay --channel-map=<name>` so routing follows the (corrected) sink map.
Playback order is a room walk (front left → center → front right → rear right
→ rear left → subwoofer).

On NVIDIA/Intel HDA HDMI, PiDeck also sets the sink channel map to SMPTE wire
order so Steam Link, Kodi, and other apps stop putting Center on Surround Left.

Regenerate with espeak-ng (example):

```bash
espeak-ng -v en-us -s 130 -w en/front-left.wav "Front Left"
espeak-ng -v de -s 130 -w de/front-left.wav "Vorne links"
# then resample to 48000 Hz if the tool writes another rate
```
