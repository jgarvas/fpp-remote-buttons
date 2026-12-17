#!/bin/bash
# Remote Buttons: uninstall. Runs as root; safe to run more than once.
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"

REPO=fpp-remote-buttons
UNITDIR="${REMOTE_BUTTONS_UNITDIR:-/etc/systemd/system}"   # tests point this elsewhere
for unit in fpp-remote-buttons-apply.path fpp-remote-buttons-apply.service fpp-remote-buttons.service \
            fpp-remote-buttons-cloudflared.service fpp-remote-buttons-pf.timer fpp-remote-buttons-pf.service; do
    systemctl disable --now "$unit" 2>/dev/null || true
    rm -f "${UNITDIR}/${unit}"
done
systemctl daemon-reload 2>/dev/null || true

# Stop any Tailscale or Cloudflare step the settings page started (install, login, waiting for Funnel approval).
for job in fpp-remote-buttons-ts-install fpp-remote-buttons-ts-up fpp-remote-buttons-ts-funnel fpp-remote-buttons-cf-install; do
    systemctl stop "${job}.service" 2>/dev/null || true
done

# A Reinstall (FPP 10.4+) keeps the buttons, links, log and public address; every other
# uninstall removes them, and Tailscale too if (and only if) this plugin installed it.
if [ "${FPP_PLUGIN_REINSTALL:-0}" != "1" ]; then
    HERE="$(cd "$(dirname "$0")/.." && pwd)"
    TS_DIR="${MEDIADIR}/plugindata/${REPO}/tailscale"
    PORT="$(sed -n 's/^RemoteButtonsPort[[:space:]]*=[[:space:]]*"\{0,1\}\([0-9]*\)"\{0,1\}.*/\1/p' "${MEDIADIR}/config/plugin.${REPO}" 2>/dev/null | tail -n 1)"
    if command -v tailscale >/dev/null; then
        # Only the plugin's own Funnel entry: the one that forwards to the button page.
        ours="$( (cd "$HERE" && python3 -m remote_buttons.tsctl ours "${PORT:-8098}") 2>/dev/null) $(cat "${TS_DIR}/funnel.port" 2>/dev/null)"
        for https in $(echo $ours | tr ' ' '\n' | sort -u); do
            tailscale funnel --https="$https" off >/dev/null 2>&1 || true
        done
        if [ -f "${TS_DIR}/installed-by-plugin" ]; then
            tailscale logout >/dev/null 2>&1 || true
        fi
    fi
    if [ -f "${TS_DIR}/installed-by-plugin" ]; then
        # The plugin installed Tailscale, so leave nothing of it behind: purge (package and its
        # configuration) rather than remove, and delete its saved state, which holds this player's
        # machine key. A Tailscale the owner installed is never touched.
        DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq tailscale >/dev/null 2>&1 || true
        rm -rf "${TS_STATE_DIR:-/var/lib/tailscale}"
        rm -f /etc/apt/keyrings/fpp-remote-buttons-tailscale.gpg \
              /etc/apt/sources.list.d/fpp-remote-buttons-tailscale.list \
              /etc/apt/preferences.d/fpp-remote-buttons-tailscale
    fi
    # cloudflared, the same way: purged with its source only if the plugin installed it. The tunnel
    # itself lives in the owner's Cloudflare account and stays there; its token, in the plugin's data
    # folder, is deleted below with the rest.
    CF_DIR="${MEDIADIR}/plugindata/${REPO}/cloudflare"
    if [ -f "${CF_DIR}/installed-by-plugin" ]; then
        DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq cloudflared >/dev/null 2>&1 || true
        rm -f /etc/apt/keyrings/fpp-remote-buttons-cloudflare.gpg \
              /etc/apt/sources.list.d/fpp-remote-buttons-cloudflare.list \
              /etc/apt/preferences.d/fpp-remote-buttons-cloudflare
    fi
    # The sample clips install copied into the music folder: only those still exactly as copied.
    MUSIC="${MEDIADIR}/music/RemoteButtons"
    RECORD="${MEDIADIR}/plugindata/${REPO}/sample-audio.cksum"
    if [ -f "$RECORD" ]; then
        while read -r crc size name; do
            case "$name" in ""|*/*) continue ;; esac
            if [ -f "$MUSIC/$name" ] && [ "$(cksum < "$MUSIC/$name" | awk '{ print $1 " " $2 }')" = "$crc $size" ]; then
                rm -f "$MUSIC/$name"
            fi
        done < "$RECORD"
        rmdir "$MUSIC" 2>/dev/null || true      # only if nothing else is in it
    fi
    rm -rf "${MEDIADIR}/plugindata/${REPO}"
    rm -f "${MEDIADIR}/config/plugin.${REPO}"
    # The dark playlists the plugin made for its pause buttons.
    rm -f "${MEDIADIR}"/playlists/RemoteButtons_Pause_*.json
fi
exit 0
