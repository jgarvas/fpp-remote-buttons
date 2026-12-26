#!/bin/bash
# Remote Buttons: install cloudflared when the owner clicks "Install cloudflared". Run as root, as its
# own job, by scripts/apply.sh; never by fpp_install.sh. Follows FPP plugin guidelines 14.14:
# the signing key ships in this repo, the source is pinned to the cloudflared package only, and
# fpp_uninstall.sh removes all of it again. Output goes to the settings page.
#   cloudflared-install.sh <plugin cloudflare data dir>
set -euo pipefail
CF_DIR="$1"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
NAME=fpp-remote-buttons-cloudflare
KEYRING="/etc/apt/keyrings/${NAME}.gpg"
LIST="/etc/apt/sources.list.d/${NAME}.list"
PIN="/etc/apt/preferences.d/${NAME}"

# Wait up to a minute for apt's lock (an unattended upgrade or FPP may hold it), and try a package
# list download a second time before giving up.
apt() { apt-get -o DPkg::Lock::Timeout=60 "$@"; }
apt_update() { apt update "$@" || { echo "Retrying the package list download…"; sleep 10; apt update "$@"; }; }

# A source for the same repository with another key file makes apt refuse to run at all, so if the
# player already has one, use it and add none.
existing="$(grep -lsE '^[^#]*pkg\.cloudflare\.com' /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources 2>/dev/null | grep -v "/${NAME}\.list$" | head -n 1 || true)"
if [ -n "$existing" ]; then
    echo "Using the Cloudflare package source already on this player ($existing)…"
    rm -f "$KEYRING" "$LIST" "$PIN"
    apt_update -qq || true
else
    echo "Adding Cloudflare's package source (pkg.cloudflare.com), limited to the cloudflared package…"
    install -d -m 0755 /etc/apt/keyrings
    install -m 0644 "$HERE/cloudflare/cloudflare-main.gpg" "$KEYRING"
    # "any": Cloudflare's one suite for every Debian release.
    echo "deb [signed-by=${KEYRING}] https://pkg.cloudflare.com/cloudflared any main" > "$LIST"
    printf 'Package: *\nPin: origin pkg.cloudflare.com\nPin-Priority: -1\n\nPackage: cloudflared\nPin: origin pkg.cloudflare.com\nPin-Priority: 500\n' > "$PIN"
    chmod 0644 "$LIST" "$PIN"
    echo "Downloading the package list…"
    apt_update -o Dir::Etc::sourcelist="$LIST" -o Dir::Etc::sourceparts=- -o APT::Get::List-Cleanup=0 -qq
fi

echo "Installing cloudflared…"
# Not in pluginInfo.json's dependencies.packages, on purpose (FPP plugin guidelines 6.2, first case):
# - cloudflared comes from a package source this script adds (above), which dependencies can't express;
# - it must never install with the plugin: only when the owner clicks "Install cloudflared" on the
#   Remote access tab (installers may not set up tunnels);
# - fpp_uninstall.sh purges it and the source, but only if this script installed it.
# The package sets up no service of its own; the plugin runs it as fpp-remote-buttons-cloudflared.service.
if DEBIAN_FRONTEND=noninteractive apt install -y -qq --no-install-recommends cloudflared; then
    rm -f "${CF_DIR}/installed-by-plugin" "${CF_DIR}/removed-by-reinstall"; (set -C; : > "${CF_DIR}/installed-by-plugin")
    echo "$(cloudflared --version | head -n 1) is installed."
    # Carry on with the owner's settings (e.g. start the tunnel again after a restore).
    systemctl start --no-block fpp-remote-buttons-apply.service 2>/dev/null || true
else
    echo "cloudflared could not be installed. Removing its package source again."
    rm -f "$KEYRING" "$LIST" "$PIN"
    exit 1
fi
