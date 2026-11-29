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

## Bootstrap note

The About toggle and prerelease-aware discovery must ship once as a normal
production release so existing appliances can opt in. After that, new tags
default to the beta rail until promoted.

## Related

- OTA behaviour: [raspberry-pi-image.md](raspberry-pi-image.md#application-release-artifacts)
- Agent notes: [AGENTS.md](../AGENTS.md)
