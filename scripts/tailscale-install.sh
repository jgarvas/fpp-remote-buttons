#!/bin/bash
# Remote Buttons: install Tailscale when the owner clicks "Install Tailscale". Run as root, as its
# own job, by scripts/apply.sh; never by fpp_install.sh. Follows FPP plugin guidelines 14.14:
# the signing key ships in this repo, the source is pinned to the tailscale package only, and
# fpp_uninstall.sh removes all of it again. Output goes to the settings page.
#   tailscale-install.sh <debian codename> <plugin tailscale data dir>
set -euo pipefail
CODENAME="$1"
TS_DIR="$2"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
NAME=fpp-remote-buttons-tailscale
KEYRING="/etc/apt/keyrings/${NAME}.gpg"
LIST="/etc/apt/sources.list.d/${NAME}.list"
PIN="/etc/apt/preferences.d/${NAME}"
case "$CODENAME" in bookworm|trixie) ;; *) echo "Unsupported Debian release: $CODENAME"; exit 1 ;; esac

echo "Adding Tailscale's package source (pkgs.tailscale.com), limited to the tailscale package…"
install -d -m 0755 /etc/apt/keyrings
install -m 0644 "$HERE/tailscale/tailscale-archive-keyring.gpg" "$KEYRING"
echo "deb [signed-by=${KEYRING}] https://pkgs.tailscale.com/stable/debian ${CODENAME} main" > "$LIST"
printf 'Package: *\nPin: origin pkgs.tailscale.com\nPin-Priority: -1\n\nPackage: tailscale\nPin: origin pkgs.tailscale.com\nPin-Priority: 500\n' > "$PIN"
chmod 0644 "$LIST" "$PIN"

echo "Downloading the package list…"
apt-get update -o Dir::Etc::sourcelist="$LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 -qq

echo "Installing tailscale…"
# Not in pluginInfo.json's dependencies.packages, on purpose (FPP plugin guidelines 6.2, first case):
# - tailscale comes from a package source this script adds (above), which dependencies can't express;
# - it must never install with the plugin: only when the owner clicks "Install Tailscale" on the Remote
#   access tab (installers may not set up tunnels);
# - fpp_uninstall.sh purges it, its state and the source, but only if this script installed it.
if DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends tailscale; then
    touch "${TS_DIR}/installed-by-plugin"
    systemctl enable --now tailscaled
    echo "Tailscale $(tailscale version | head -n 1) is installed."
else
    echo "Tailscale could not be installed. Removing its package source again."
    rm -f "$KEYRING" "$LIST" "$PIN"
    exit 1
fi
