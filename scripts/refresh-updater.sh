#!/bin/sh
# Replace the image's root updater with the one from the running PiDeck release.
#
# OTAs never touch /usr/lib/pideck-updater, so appliances keep the updater they
# were flashed with. Run once, as root, on the appliance:
#   sudo sh refresh-updater.sh
# The previous updater stays next to it as pideck.backup and is restored if the
# new one does not answer. Do not run it during an app installation or update,
# because the service restarts. Old releases are only removed after the next start.
set -eu

# Overridable for tests only.
SOURCE="${PIDECK_SOURCE:-/usr/lib/pideck/current/python/pideck}"
TARGET="${PIDECK_UPDATER:-/usr/lib/pideck-updater/python}"
CHECK='import sys
from pideck.infrastructure.image_update_client import request
for attempt in range(20):
    try:
        status = request("status", timeout=5)
        break
    except Exception as error:
        last = error
        __import__("time").sleep(0.5)
else:
    sys.exit(f"Updater does not answer: {last}")
print("Updater answers, running version", status.get("current_version"))'

[ "$(id -u)" = 0 ] || [ -n "${PIDECK_UPDATER:-}" ] || { echo "Run this script as root." >&2; exit 1; }
[ -d "$TARGET/pideck" ] || { echo "No PiDeck updater in $TARGET." >&2; exit 1; }
grep -q '"rollback"' "$SOURCE/infrastructure/image_update_daemon.py" || {
    echo "The running release has no newer updater. Install the PiDeck update first." >&2
    exit 1
}

restart_and_check() {
    systemctl restart pideck-updater.service || return 1
    # The service only answers the appliance user.
    setpriv --reuid=1000 --clear-groups env PYTHONPATH="$TARGET" python3 -c "$CHECK"
}

rm -rf "$TARGET/pideck.new"
cp -R "$SOURCE" "$TARGET/pideck.new"
find "$TARGET/pideck.new" -name __pycache__ -type d -prune -exec rm -rf {} +
chmod -R u=rwX,go=rX "$TARGET/pideck.new"
PYTHONPATH="$TARGET" python3 -m compileall -q "$TARGET/pideck.new/infrastructure"
rm -rf "$TARGET/pideck.backup"
mv "$TARGET/pideck" "$TARGET/pideck.backup"
mv "$TARGET/pideck.new" "$TARGET/pideck"
sync

if restart_and_check; then
    echo "Updater refreshed. The old one is in $TARGET/pideck.backup."
    exit 0
fi
echo "Restoring the previous updater." >&2
rm -rf "$TARGET/pideck"
mv "$TARGET/pideck.backup" "$TARGET/pideck"
systemctl restart pideck-updater.service
exit 1
