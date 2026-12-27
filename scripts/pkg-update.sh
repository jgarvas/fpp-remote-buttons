#!/bin/bash
# Remote Buttons: update Tailscale or cloudflared when the owner clicks "Update" on the Remote access
# tab. Run as root, as its own job, by scripts/apply.sh. A copy the plugin installed, or one something
# else installed from the vendor's package source (the page warns first that it's shared, and the
# owner confirms). A copy installed another way, such as a program file copied onto the player, isn't
# touched. It refreshes only that package's source and upgrades only that package; nothing else on the
# player changes. Output goes to the settings page.
#   pkg-update.sh tailscale|cloudflared <plugin data dir for it>
set -uo pipefail
PKG="$1"
DIR="$2"
case "$PKG" in
    tailscale) NAME=fpp-remote-buttons-tailscale; HOST='pkgs\.tailscale\.com' ;;
    cloudflared) NAME=fpp-remote-buttons-cloudflare; HOST='pkg\.cloudflare\.com' ;;
    *) echo "Unknown package: $PKG"; exit 2 ;;
esac
if [ ! -f "$DIR/installed-by-plugin" ]; then
    # Read the status first: piped into grep -q under pipefail, dpkg-query could be cut off (SIGPIPE)
    # and the pipeline fail, wrongly refusing a packaged copy.
    status="$(dpkg-query -W -f='${Status}' "$PKG" 2>/dev/null || true)"
    if [ "${status##* }" != installed ]; then          # "install ok installed", "hold ok installed"
        echo "$PKG on this player ($(command -v "$PKG" || echo "not found")) wasn't installed from a package, so it can't be updated here. Update it the way it was installed."
        exit 1
    fi
fi
apt() { apt-get -o DPkg::Lock::Timeout=60 "$@"; }
LIST="/etc/apt/sources.list.d/${NAME}.list"
if [ -f "$LIST" ]; then
    source_only=(-o Dir::Etc::sourcelist="$LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0)
else
    # The install reused a source already on the player: refresh just that file.
    existing="$(grep -lsE "^[^#]*${HOST}" /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources 2>/dev/null | head -n 1)"
    if [ -n "$existing" ]; then
        source_only=(-o Dir::Etc::sourcelist="$existing" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0)
    elif [ -f "$DIR/installed-by-plugin" ]; then
        source_only=()
    else
        echo "$PKG on this player doesn't come from ${HOST//\\/}, so it can't be updated here. Update it the way it was installed."
        exit 1
    fi
fi
[ -f "$DIR/installed-by-plugin" ] || echo "$PKG wasn't installed by Remote Buttons. Updating it from its package source, as you confirmed."
before="$(dpkg-query -W -f='${Version}' "$PKG" 2>/dev/null)"
echo "Checking for a newer $PKG (installed: ${before:-unknown})…"
if ! apt update -qq "${source_only[@]}"; then
    echo "Retrying the package list download…"
    sleep 10
    apt update -qq "${source_only[@]}" || { echo "Couldn't download the package list. Check the player's internet connection."; exit 1; }
fi
# dpkg's "Reading database ... 5%" progress (carriage returns) would fill the page's output box: dropped.
if ! DEBIAN_FRONTEND=noninteractive apt install -y -qq --only-upgrade --no-install-recommends "$PKG" 2>&1 \
        | tr '\r' '\n' | sed -u '/^(Reading database/d'; then
    echo "$PKG could not be updated."
    exit 1
fi
after="$(dpkg-query -W -f='${Version}' "$PKG" 2>/dev/null)"
if [ "$before" = "$after" ]; then
    echo "$PKG $after is already the newest version."
else
    echo "Updated $PKG from $before to $after."
    # Put back what a package update may undo (Tailscale's no-log-upload flag), and restart the tunnel.
    if [ "$PKG" = cloudflared ]; then
        systemctl try-restart fpp-remote-buttons-cloudflared.service 2>/dev/null || true
    fi
    systemctl start --no-block fpp-remote-buttons-apply.service 2>/dev/null || true
fi
date +%s > "$DIR/update.checked"
# The page and FPP's banner follow the new version.
systemctl start --no-block fpp-remote-buttons-updates.service 2>/dev/null || true
