#!/bin/bash
# Remote Buttons: run as root by fpp-remote-buttons.service each time the button page stops (FPP
# stopped, Remote Buttons turned off, a restart). Removes only the plugin's own Tailscale Funnel
# entry, so nothing on the internet points at a page that isn't there. Quick, and never fails the
# stop: apply.sh puts Funnel back when the page starts again, if it's still wanted and allowed.
# (The Cloudflare tunnel is its own unit and stops with FPP by itself; port forwarding is served
# by the button page.)
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"
REPO=fpp-remote-buttons
HERE="$(cd "$(dirname "$0")/.." && pwd)"
TS_DIR="${MEDIADIR}/plugindata/${REPO}/tailscale"
command -v tailscale >/dev/null || exit 0
t() { if command -v timeout >/dev/null; then timeout "$@"; else shift; "$@"; fi; }
PORT="$(sed -n 's/^RemoteButtonsPort[[:space:]]*=[[:space:]]*"\{0,1\}\([0-9]*\)"\{0,1\}.*/\1/p' "${MEDIADIR}/config/plugin.${REPO}" 2>/dev/null | tail -n 1)"
ours="$( (cd "$HERE" && t 5 python3 -m remote_buttons.tsctl ours "${PORT:-8098}") 2>/dev/null) $(cat "${TS_DIR}/funnel.port" 2>/dev/null)"
for https in $(echo $ours | tr ' ' '\n' | sort -u); do
    if t 5 tailscale funnel --https="$https" off >/dev/null 2>&1; then
        printf '%s apply: Tailscale Funnel off while the button page is stopped (https port %s)\n' \
            "$(date '+%Y-%m-%d %H:%M:%S')" "$https" >> "${LOGDIR}/plugin-${REPO}.log"
    fi
done
exit 0
