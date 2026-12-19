#!/bin/bash
# Remote Buttons: runs as root each time fppd starts (FPP plugin guidelines 2.5: fast, nothing waits).
# An FPP OS upgrade replaces /etc and /var, which removes this plugin's systemd units (and a Tailscale
# or cloudflared it installed), but keeps the plugin folder, its settings and its data. If the units
# are gone, put them back in the background with the install script, and mark the plugin as waiting:
# nothing that faces the network starts until the owner clicks "Turn back on" (scripts/apply.sh).
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"
REPO=fpp-remote-buttons
UNITDIR="${REMOTE_BUTTONS_UNITDIR:-/etc/systemd/system}"   # tests point this elsewhere
DATA="${MEDIADIR}/plugindata/${REPO}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"
if [ -d "$DATA" ] && [ ! -f "${UNITDIR}/fpp-remote-buttons-apply.path" ]; then
    rm -f "$DATA/restore-pending" && touch "$DATA/restore-pending" && chown -h fpp:fpp "$DATA/restore-pending"
    nohup /bin/bash "$HERE/scripts/fpp_install.sh" >> "${LOGDIR}/plugin-${REPO}.log" 2>&1 &
fi
exit 0
