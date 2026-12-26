#!/bin/bash
# Remote Buttons: install Tailscale when the owner clicks "Install Tailscale". Run as root, as its
# own job, by scripts/apply.sh; never by fpp_install.sh. Follows FPP plugin guidelines 14.14:
# the signing key ships in this repo, the source is pinned to the tailscale package only, and
# fpp_uninstall.sh removes all of it again. Output goes to the settings page.
#   tailscale-install.sh <debian codename> <plugin tailscale data dir> [debian|raspbian]
set -euo pipefail
CODENAME="$1"
TS_DIR="$2"
DISTRO="${3:-debian}"     # raspbian: 32-bit Raspberry Pi OS (Tailscale signs both with the same key)
HERE="$(cd "$(dirname "$0")/.." && pwd)"
NAME=fpp-remote-buttons-tailscale
KEYRING="/etc/apt/keyrings/${NAME}.gpg"
LIST="/etc/apt/sources.list.d/${NAME}.list"
PIN="/etc/apt/preferences.d/${NAME}"
case "$CODENAME" in bookworm|trixie) ;; *) echo "Unsupported Debian release: $CODENAME"; exit 1 ;; esac
case "$DISTRO" in debian|raspbian) ;; *) echo "Unsupported system: $DISTRO"; exit 1 ;; esac

# Wait up to a minute for apt's lock (an unattended upgrade or FPP may hold it), and try a package
# list download a second time before giving up.
apt() { apt-get -o DPkg::Lock::Timeout=60 "$@"; }
apt_update() { apt update "$@" || { echo "Retrying the package list download…"; sleep 10; apt update "$@"; }; }

# A source for the same repository with another key file makes apt refuse to run at all, so if the
# player already has one (the owner's, or another plugin's), use it and add none.
existing="$(grep -lsE '^[^#]*pkgs\.tailscale\.com' /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources 2>/dev/null | grep -v "/${NAME}\.list$" | head -n 1 || true)"
if [ -n "$existing" ]; then
    echo "Using the Tailscale package source already on this player ($existing)…"
    rm -f "$KEYRING" "$LIST" "$PIN"
    apt_update -qq || true
else
    echo "Adding Tailscale's package source (pkgs.tailscale.com), limited to the tailscale package…"
    install -d -m 0755 /etc/apt/keyrings
    install -m 0644 "$HERE/tailscale/tailscale-archive-keyring.gpg" "$KEYRING"
    echo "deb [signed-by=${KEYRING}] https://pkgs.tailscale.com/stable/${DISTRO} ${CODENAME} main" > "$LIST"
    printf 'Package: *\nPin: origin pkgs.tailscale.com\nPin-Priority: -1\n\nPackage: tailscale\nPin: origin pkgs.tailscale.com\nPin-Priority: 500\n' > "$PIN"
    chmod 0644 "$LIST" "$PIN"
    echo "Downloading the package list…"
    apt_update -o Dir::Etc::sourcelist="$LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 -qq
fi

echo "Installing tailscale…"
# Not in pluginInfo.json's dependencies.packages, on purpose (FPP plugin guidelines 6.2, first case):
# - tailscale comes from a package source this script adds (above), which dependencies can't express;
# - it must never install with the plugin: only when the owner clicks "Install Tailscale" on the Remote
#   access tab (installers may not set up tunnels);
# - fpp_uninstall.sh purges it, its state and the source, but only if this script installed it.
# Masked while installing, so the package can't start tailscaled before log upload is turned off
# and, after a Reinstall or an FPP OS upgrade, before this player's saved identity is put back.
systemctl mask tailscaled >/dev/null 2>&1 || true
if DEBIAN_FRONTEND=noninteractive apt install -y -qq --no-install-recommends tailscale; then
    rm -f "${TS_DIR}/installed-by-plugin" "${TS_DIR}/removed-by-reinstall"; (set -C; : > "${TS_DIR}/installed-by-plugin")
    # No log upload to Tailscale (privacy block). apply.sh puts the flag back if an update drops it.
    if [ -f /etc/default/tailscaled ] && grep -q '^FLAGS=' /etc/default/tailscaled; then
        sed -i 's/^FLAGS=.*/FLAGS="--no-logs-no-support"/' /etc/default/tailscaled
    else
        echo 'FLAGS="--no-logs-no-support"' >> /etc/default/tailscaled
    fi
    STATE_DIR="${TS_STATE_DIR:-/var/lib/tailscale}"
    # Only a copy the plugin made: in a folder of root's (-O), not a link. The data folder is fpp's, so
    # anything else there could be someone else's identity, joining this player to their tailnet.
    ID_DIR="${TS_DIR}/identity"
    if [ -s "${ID_DIR}/tailscaled.state" ] && [ ! -s "${STATE_DIR}/tailscaled.state" ] \
            && [ ! -L "$ID_DIR" ] && [ -O "$ID_DIR" ] && [ ! -L "${ID_DIR}/tailscaled.state" ]; then
        install -d -m 0700 "$STATE_DIR"
        install -m 0600 "${TS_DIR}/identity/tailscaled.state" "${STATE_DIR}/tailscaled.state"
        echo "Restored this player's Tailscale identity, so its address stays the same."
    fi
    systemctl unmask tailscaled >/dev/null 2>&1 || true
    systemctl enable --now tailscaled
    echo "Tailscale $(tailscale version | head -n 1) is installed."
    # Carry on with the owner's settings (e.g. put Funnel back after a restore).
    systemctl start --no-block fpp-remote-buttons-apply.service 2>/dev/null || true
else
    systemctl unmask tailscaled >/dev/null 2>&1 || true
    echo "Tailscale could not be installed. Removing its package source again."
    rm -f "$KEYRING" "$LIST" "$PIN"
    exit 1
fi
