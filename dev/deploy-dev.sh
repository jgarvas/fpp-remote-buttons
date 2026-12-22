#!/bin/bash
# Copy this working tree to a DEVELOPMENT FPP and run the plugin's installer there, the way
# FPP's Plugin Manager would (while the GitHub repo is private, Plugin Manager can't fetch it).
#
#   dev/deploy-dev.sh fpp@fpp-dev.local            # expects the player's hostname to be fpp-dev
#   EXPECT_HOST=myplayer-dev dev/deploy-dev.sh fpp@192.168.1.50
#
# Safety: it refuses unless the remote hostname is exactly $EXPECT_HOST (default fpp-dev) and
# contains "dev", so the show player can't be hit by a typo. Not part of the plugin itself.
set -euo pipefail
TARGET="${1:?usage: dev/deploy-dev.sh user@host}"
EXPECT_HOST="${EXPECT_HOST:-fpp-dev}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DEST=/home/fpp/media/plugins/fpp-remote-buttons

case "$EXPECT_HOST" in *dev*) ;; *) echo "EXPECT_HOST must contain 'dev'." >&2; exit 1 ;; esac
REMOTE_HOST="$(ssh "$TARGET" hostname)"
if [ "$REMOTE_HOST" != "$EXPECT_HOST" ]; then
    echo "Refusing: $TARGET is '$REMOTE_HOST', not '$EXPECT_HOST'." >&2
    exit 1
fi

echo "Copying to $REMOTE_HOST:$DEST"
# COPYFILE_DISABLE and --no-xattrs: macOS's tar would otherwise add "._name" files holding Finder
# metadata, which land in the plugin's git checkout and block Plugin Manager's Update.
COPYFILE_DISABLE=1 tar --no-xattrs -C "$HERE" --exclude '._*' --exclude .git --exclude .venv --exclude __pycache__ --exclude .pytest_cache \
    --exclude docs --exclude art --exclude dev --exclude tests --exclude .DS_Store -czf - . |
    ssh "$TARGET" "mkdir -p '$DEST' && tar -C '$DEST' -xzf -"

# Plugin Manager installs pluginInfo.json's packages, then runs the installer as root.
echo "Installing packages and running scripts/fpp_install.sh"
ssh -t "$TARGET" "sudo apt-get install -y --no-install-recommends python3-flask python3-waitress python3-requests python3-qrcode python3-numpy &&
    sudo FPPDIR=/opt/fpp bash '$DEST/scripts/fpp_install.sh'"
echo "Done. Open http://$REMOTE_HOST.local/plugin.php?plugin=fpp-remote-buttons&page=content.php"
