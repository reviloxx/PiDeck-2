# Beta update rail

PiDeck application OTAs use one version scheme and two GitHub rails.

## Version scheme

Tags remain `vMAJOR.MINOR.PATCH` (three non-negative integers, no `-beta`
suffix). The update bundle, image `--release-tag`, and on-device comparison all
reject any other form. The rail is the GitHub **prerelease** flag on that tag,
not a different version string.

## Publish vs promote

1. **Publish (beta):** pushing a `v*` tag runs
   [Publish PiDeck update](../.github/workflows/release-update.yml) and creates a
   GitHub **prerelease** with `pideck-update.tar` and `pideck-update.json`.
2. **Promote (production):** run
   [Promote PiDeck release](../.github/workflows/promote-release.yml) with the
   same tag (or `gh release edit TAG --prerelease=false`). Assets and version
   stay the same; only the prerelease flag clears.

Agents must publish application OTAs as prereleases and promote to production
only when Oliver explicitly asks. Do not invent `-beta` tags.

## Device opt-in

On a release image, **Settings → About** has a **Beta updates** toggle. The
choice is stored in `~/.config/pideck/updates.yaml` (not in `pideck.yaml`, so
older releases can still load the main config after a rollback).

| Preference | Discovery |
|---|---|
| Off (default) | Highest non-prerelease `vX.Y.Z` with update assets |
| On | Highest `vX.Y.Z` with assets, including GitHub prereleases |

Turning beta off does not downgrade. The device keeps the installed build until
a newer **stable** release appears.

## Returning to the previous version

The updater keeps the running release and the one before it, and removes older
ones after a confirmed start. **Settings → About → Return to version X** switches
back and restarts. It uses the same activation path as an update: if the older
version does not start, the next restart brings the newer one back.

- Only one step back is possible. After returning, install a newer release again
  through the normal update.
- A device that returned from a beta is still offered that beta while **Beta
  updates** is on.
- Settings, installed apps and system files from `assets/host` are not reverted.

The root updater in `/usr/lib/pideck-updater` is part of the image, and OTAs do
not replace it. On appliances flashed before this feature the entry stays hidden
until the updater is refreshed once, after an OTA that contains it:

```bash
scp -i ~/.ssh/pideck-tv-support scripts/refresh-updater.sh USER@HOST:/tmp/
ssh -t -i ~/.ssh/pideck-tv-support USER@HOST sudo sh /tmp/refresh-updater.sh
```

The script copies the updater from the running release, keeps a backup, and
restores it if the service does not answer.

## Bootstrap note

The About toggle and prerelease-aware discovery must ship once as a normal
production release so existing appliances can opt in. After that, new tags
default to the beta rail until promoted.

## Related

- OTA behaviour: [raspberry-pi-image.md](raspberry-pi-image.md#application-release-artifacts)
- Agent notes: [AGENTS.md](../AGENTS.md)
