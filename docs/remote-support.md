# Remote support SSH (on-device TV debug)

Use this when a real TV/appliance cannot be diagnosed from the developer PC
alone (maximize, focus, CEC-in-apps, Flatpak/SSL, Openbox, session helpers).
Console login is often impossible: the x86 image has **no password** for UID
1000, and a Pi image uses whatever Raspberry Pi Imager set.

## How it works

1. Maintainer workstation has an ed25519 key pair at `~/.ssh/pideck-tv-support`
   (private key never ships in the repo or OTA).
2. The matching **public** key lives in [`assets/support/ssh-authorized-keys`](../assets/support/ssh-authorized-keys).
3. On the TV, **Settings → System → Remote support → Enable** installs
   `openssh-server` via the package catalog/broker, writes
   `~/.ssh/authorized_keys` for the appliance user, and starts `ssh`
   (pubkey only; no PasswordAuthentication).
4. Agent or maintainer SSHs from the LAN with that private key.

Disable removes the support keys and stops `ssh`.

## Lab hosts (Oliver’s LAN)

These are the two appliances used for on-device debug. IPs are DHCP and can
change — if SSH fails, read the address **and username** from Settings →
Fernwartung (or Network) and update this table (and [`AGENTS.md`](../AGENTS.md)).
The username is the Imager UID 1000 account, which is **`oliver` on the Pi** and
**`pideck` on the x86 image** — connecting as the wrong name looks like
“Fernwartung is broken” even when it is still on.

| Appliance | Arch | LAN IP | User | Connect |
|---|---|---|---|---|
| **Raspberry Pi** TV | aarch64 | `192.168.0.96` | `oliver` | `ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes oliver@192.168.0.96` |
| **x86-64** TV | x86_64 | `192.168.0.11` | `pideck` | `ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes pideck@192.168.0.11` |

Use the Pi for HDMI surround / speaker-map issues. Use x86 for Openbox,
maximize, Flatpak, and hibernate/initramfs work. Never treat `192.168.0.11` as
the Pi.

**Persistence:** Enable Fernwartung once. That plants the support key and runs
`systemctl enable --now ssh.service`. You should not need to toggle it daily.
A failed login with `pideck@…` on the Pi is almost always the wrong username,
not a dead service.

## Agent workflow

1. Confirm the TV is on a released build that includes Remote support
   (v0.5.55+). If not, ship/update first.
2. Prefer the [lab hosts](#lab-hosts-olivers-lan) table above. Otherwise ask
   the operator to: update if needed → **Enable remote support** → send the
   **LAN IP** (Settings → Network or router). Username is normally `pideck`
   (UID 1000 on the x86 image).
3. Connect (example for the Pi — note user `oliver`, not `pideck`):

   ```bash
   ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes oliver@192.168.0.96
   ```

4. Prefer evidence before more maximize OTAs. Typical dump (DISPLAY is often
   unset over SSH):

   ```bash
   export DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/1000
   date; timedatectl status || true
   python3 -c 'import pideck; print(pideck.__version__)'
   # Flatpak / SSL (curl may be absent; urllib is fine)
   python3 -c 'import urllib.request; print(urllib.request.urlopen("https://flathub.org/", timeout=15).status)'
   flatpak list
   wmctrl -m; wmctrl -d; wmctrl -lGpx
   ps aux | grep -E 'openbox|picom|pideck|brave|Xorg' | grep -v grep
   # Optional UI screenshot for agent review (ImageMagick)
   mkdir -p /tmp/pideck-ui-review
   import -window root "/tmp/pideck-ui-review/tv-$(date +%Y%m%d-%H%M%S).png"
   # Zombies under bootstrap mean the WM died after release-config restart
   ```

   Copy screenshots off the TV with `scp` when agents need visual evidence.

5. Fix from that evidence only; ship an OTA when code must change. Blind
   maximize releases without SSH evidence have already failed on hardware.

## Root SSH (initramfs / systemd / image files)

Normal Remote support installs the pubkey only for the appliance user
(`pideck`). That is enough for launcher/X debugging. Changing initramfs hooks,
GRUB, or early systemd units needs **root**.

On the **x86** TV the support pubkey was also planted in
`/root/.ssh/authorized_keys`, so agents can:

```bash
ssh -i ~/.ssh/pideck-tv-support -o BatchMode=yes root@192.168.0.11
```

Prefer root SSH for boot-image work; do not enable PasswordAuthentication.

Hibernate host prep (swapfile, GRUB/initramfs resume, polkit, xsession flag)
is documented under [x86 image → Hibernate / Turn off](x86-image.md#hibernate--turn-off).
OTA does not apply those pieces.

### Historical bootstrap (do not reinject)

Before path validation, Samba share enable accepted a path containing a
newline. Writing that into `shares.conf` as `path = …\n  root preexec = …`
made a guest open of the share run arbitrary commands as root (used once to
install the support key under `/root/.ssh`). That hole is **fixed** in
`src/pideck/infrastructure/privileged_shares.py` (rejects `\n` / `\r` / `\t`
in paths). Use root SSH already on the device, or a new image with the key
baked/managed intentionally. Do not reinject via Samba.

## What broke before (so you check it)

- **Openbox/picom zombies** under `python -m pideck.bootstrap`: xsession starts
  them, bootstrap `exec`s in, SIGTERM leaves unreaped zombies, restart aborts →
  **no window manager** → apps stay small and focus/CEC-in-apps fail. See
  `src/pideck/infrastructure/session/openbox.py` and `picom.py`.
- **Flatpak SSL error 60**: usually a wrong clock; check `timedatectl` / time
  before chasing CA certs.
- OTA updates replace `/usr/lib/pideck/current` (Python + assets), not the
  root image updater daemon. Privileged package installs go through the
  catalog/broker path Remote support already uses.

## Keys and assets

See [`assets/support/README.md`](../assets/support/README.md). Do not commit the
private key. Do not enable PasswordAuthentication.
