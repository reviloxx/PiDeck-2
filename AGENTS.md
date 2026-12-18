# Agent notes

PiDeck is a TV-first launcher for Raspberry Pi and x86-64 Linux appliances.
Prefer evidence from a real device over stack another maximize OTA.
Do not require VirtualBox for development or UI review.

## UI/UX review (no VM)

Use this ladder; do not boot VirtualBox for routine reviews:

1. **Logic / regression** — `pytest` (offscreen Qt suite under `tests/`).
2. **Every screen at once** — [`scripts/ui-render.py`](scripts/ui-render.py)
   renders all screens offscreen, without a display or device, for example
   `scripts/ui-render.py --size 3840x2160 --language de --theme daylight --output /tmp/pideck-ui-review`.
   Check at least 1280x720, 1920x1080 and 3840x2160 after UI changes.
3. **Visual / UX** — run the launcher on the host desktop (`PIDECK_IMAGE` unset):
   `pideck --config config/pideck.yaml`, then capture PNGs with
   [`scripts/ui-review-capture.sh`](scripts/ui-review-capture.sh) into
   `/tmp/pideck-ui-review/` and inspect those images.
4. **Appliance fidelity** — when Openbox, picom, maximize, Flatpak, or TV
   geometry matter, use on-device SSH below (screenshot with `DISPLAY=:0`).

## On-device TV debug (SSH)

When the TV cannot be diagnosed from this PC (window size, focus, CEC-in-apps,
Flatpak/SSL, Openbox), use **Settings → System → Remote support** and SSH from
the LAN. Full workflow, key path, and evidence commands:

→ **[docs/remote-support.md](docs/remote-support.md)**

### Lab hosts (Oliver’s LAN)

Do **not** assume one IP or one username for both appliances — they differ.
The SSH user is always the Imager UID 1000 account (shown in Settings →
Fernwartung), not a hardcoded `pideck`.

| Appliance | Arch | LAN IP | User | SSH |
|---|---|---|---|---|
| Raspberry Pi TV | aarch64 | `192.168.0.96` | `oliver` | `ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes oliver@192.168.0.96` |
| x86-64 TV | x86_64 | `192.168.0.11` | `pideck` | `ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes pideck@192.168.0.11` |

HDMI surround / CEA channel-map work belongs on the **Pi** (`192.168.0.96`).
Openbox/maximize/Flatpak regressions are often reproduced on **x86**
(`192.168.0.11`). Kodi 4K HEVC/DV on the Pi uses a VT-switched DRM/GBM
session (`pideck-kodi-drm`); validate on-device, not under host X11. If SSH
fails, re-check Settings → Network for a DHCP change and update this table —
do **not** toggle Fernwartung daily; once enabled, `ssh.service` stays
enabled across reboots and the support key stays in `~/.ssh/authorized_keys`.

Private key (workstation only): `~/.ssh/pideck-tv-support`. Public key is in
`assets/support/ssh-authorized-keys`. On the x86 TV the same key is also in
`/root/.ssh/authorized_keys` for initramfs/systemd work
(`ssh -i ~/.ssh/pideck-tv-support root@192.168.0.11`). See remote-support.md
for the historical Samba bootstrap and why not to reinject it.

## Release rails

Application OTAs keep tags as `vMAJOR.MINOR.PATCH`. Tag push publishes a GitHub
**prerelease** (beta). Promote to production only when Oliver explicitly asks
(`Promote PiDeck release` workflow or `gh release edit TAG --prerelease=false`).
Do not invent `-beta` tags. Details: [docs/beta-rail.md](docs/beta-rail.md).

## Other docs

- [docs/beta-rail.md](docs/beta-rail.md) — beta vs production OTA rails
- [docs/x86-image.md](docs/x86-image.md) — x86 appliance image (no login password)
- [docs/raspberry-pi-image.md](docs/raspberry-pi-image.md) — Pi image builder
