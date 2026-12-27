#!/bin/bash
# Remote Buttons: uninstall. Runs as root; safe to run more than once.
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"

REPO=fpp-remote-buttons
UNITDIR="${REMOTE_BUTTONS_UNITDIR:-/etc/systemd/system}"   # tests point this elsewhere
for unit in fpp-remote-buttons-apply.path fpp-remote-buttons-apply.timer fpp-remote-buttons-apply.service fpp-remote-buttons.service \
            fpp-remote-buttons-cloudflared.service fpp-remote-buttons-pf.timer fpp-remote-buttons-pf.service \
            fpp-remote-buttons-updates.timer fpp-remote-buttons-updates.service; do
    systemctl disable --now "$unit" 2>/dev/null || true
    rm -f "${UNITDIR}/${unit}"
    rm -rf "${UNITDIR}/${unit}.d"     # the tunnel's home network block (apply.sh)
done
systemctl daemon-reload 2>/dev/null || true
# The banner's folder in memory, and the entry that makes it at boot.
rm -f "${REMOTE_BUTTONS_TMPFILES_DIR:-/etc/tmpfiles.d}/fpp-remote-buttons.conf"
rm -rf "${REMOTE_BUTTONS_RUN_DIR:-/run/fpp-remote-buttons}"
# The Tailscale firewall block (apply.sh), if it was on: other Tailscale devices can open FPP again.
for ipt in iptables ip6tables; do
    command -v "$ipt" >/dev/null || continue
    while "$ipt" -w 5 -t mangle -D INPUT -i tailscale0 -j fpp-rb-tailnet 2>/dev/null; do :; done
    "$ipt" -w 5 -t mangle -F fpp-rb-tailnet 2>/dev/null; "$ipt" -w 5 -t mangle -X fpp-rb-tailnet 2>/dev/null
done

# Stop any Tailscale or Cloudflare step the settings page started (install, login, waiting for Funnel approval).
for job in fpp-remote-buttons-ts-install fpp-remote-buttons-ts-up fpp-remote-buttons-ts-funnel fpp-remote-buttons-cf-install; do
    systemctl stop "${job}.service" 2>/dev/null || true
done

# What a Reinstall (FPP 10.4+, FPP_PLUGIN_REINSTALL=1; FPP plugin guidelines 2.12) keeps: only the
# plugin's settings (config/plugin.fpp-remote-buttons) and data folder (plugindata/fpp-remote-buttons:
# buttons, links, log, tokens, and a copy of the Tailscale identity). Everything else is removed either
# way, Tailscale and cloudflared included if (and only if) this plugin installed them. After a
# Reinstall nothing that faces the network starts until the owner clicks "Turn back on" (apply.sh).
REINSTALL=0
if [ "${FPP_PLUGIN_REINSTALL:-0}" = "1" ]; then REINSTALL=1; fi
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${MEDIADIR}/plugindata/${REPO}"
TS_DIR="${DATA}/tailscale"
t() { if command -v timeout >/dev/null; then timeout "$@"; else shift; "$@"; fi; }   # bounded: a hung daemon can't hang the uninstall
PORT="$(sed -n 's/^RemoteButtonsPort[[:space:]]*=[[:space:]]*"\{0,1\}\([0-9]*\)"\{0,1\}.*/\1/p' "${MEDIADIR}/config/plugin.${REPO}" 2>/dev/null | tail -n 1)"
if command -v tailscale >/dev/null; then
    # Only the plugin's own Funnel entry: the one that forwards to the button page.
    ours="$( (cd "$HERE" && t 20 python3 -m remote_buttons.tsctl ours "${PORT:-8098}") 2>/dev/null) $(cat "${TS_DIR}/funnel.port" 2>/dev/null)"
    for https in $(echo $ours | tr ' ' '\n' | sort -u); do
        t 20 tailscale funnel --https="$https" off >/dev/null 2>&1 || true
    done
fi
say() { echo "$*"; printf '%s uninstall: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "${LOGDIR}/plugin-${REPO}.log" 2>/dev/null || true; }
# After removing a package: dpkg's own answer, not apt's exit code. Still installed: say so.
removed_or_say() {   # package, name
    local status
    status="$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null || true)"
    if [ "${status##* }" = installed ]; then
        say "Couldn't remove $2. Remove it yourself (apt purge $1, as root)."
    fi
}
# Even a Tailscale the plugin installed is left alone if something else now uses it, or if that
# can't be told: the Tailscale plugin (fpp-tailscale), or serve/Funnel entries that aren't ours.
ts_keep=""
if [ -f "${TS_DIR}/installed-by-plugin" ] && command -v tailscale >/dev/null; then
    why="$( (cd "$HERE" && t 20 python3 -m remote_buttons.tsctl sharing "$DATA" "${PORT:-8098}") 2>/dev/null)"
    case $? in
        0) ;;
        1) ts_keep="$why" ;;
        *) ts_keep="$why"; [ -n "$ts_keep" ] || ts_keep="it couldn't be told whether anything else uses it" ;;
    esac
fi
if [ -n "$ts_keep" ]; then
    say "Left Tailscale installed, because ${ts_keep}. Remove it yourself if nothing needs it (apt purge tailscale)."
elif [ -f "${TS_DIR}/installed-by-plugin" ]; then
    # The plugin installed Tailscale, so leave nothing of it behind: purge (package and its
    # configuration) rather than remove, and delete its saved state, which holds this player's
    # machine key. A Tailscale the owner installed is never touched (no marker: a second run of this
    # script, after the data folder is gone, leaves Tailscale alone too).
    STATE_DIR="${TS_STATE_DIR:-/var/lib/tailscale}"
    if [ "$REINSTALL" = "1" ]; then
        # Keep this player's identity (root-only, in the data folder) so the same device and address
        # come back when the owner clicks "Turn back on"; no logout.
        # Its folder is root's inside fpp's: never through a link.
        if [ -s "${STATE_DIR}/tailscaled.state" ] && [ ! -L "$TS_DIR" ] && [ ! -L "${TS_DIR}/identity" ]; then
            install -d -m 0700 -o root -g root "${TS_DIR}/identity"
            rm -f "${TS_DIR}/identity/tailscaled.state"
            install -m 0600 -o root -g root "${STATE_DIR}/tailscaled.state" "${TS_DIR}/identity/tailscaled.state"
        fi
    elif command -v tailscale >/dev/null; then
        t 20 tailscale logout >/dev/null 2>&1 || true
    fi
    systemctl disable --now tailscaled 2>/dev/null || true
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=60 purge -y -qq tailscale >/dev/null 2>&1 || true
    removed_or_say tailscale Tailscale
    rm -rf "$STATE_DIR"
    rm -f /etc/apt/keyrings/fpp-remote-buttons-tailscale.gpg \
          /etc/apt/sources.list.d/fpp-remote-buttons-tailscale.list \
          /etc/apt/preferences.d/fpp-remote-buttons-tailscale
    # The marker goes with the package, so a Tailscale the owner installs later is never taken for
    # ours. After a Reinstall, "Turn back on" installs it again (same identity): removed-by-reinstall.
    rm -f "${TS_DIR}/installed-by-plugin"
    if [ "$REINSTALL" = "1" ] && [ -d "$TS_DIR" ] && [ ! -L "$TS_DIR" ]; then
        touch "${TS_DIR}/removed-by-reinstall" && chown -h fpp:fpp "${TS_DIR}/removed-by-reinstall"
    fi
fi
# cloudflared, the same way: purged with its source only if the plugin installed it. The tunnel
# itself lives in the owner's Cloudflare account and stays there; its token, in the plugin's data
# folder, is kept by a Reinstall and deleted below by any other uninstall.
CF_DIR="${DATA}/cloudflare"
CF_ETC="${REMOTE_BUTTONS_CF_ETC:-/etc/cloudflared /usr/local/etc/cloudflared}"   # tests point this elsewhere
cf_settings() {   # true if one of cloudflared's settings folders holds anything of the owner's
    local d f
    for d in $CF_ETC; do
        [ -e "$d" ] || continue
        [ -d "$d" ] && [ ! -L "$d" ] || return 0
        # The package itself makes /usr/local/etc/cloudflared with an empty .installedFromPackageManager.
        for f in "$d"/* "$d"/.[!.]*; do
            [ -e "$f" ] || [ -L "$f" ] || continue
            [ "$(basename "$f")" = .installedFromPackageManager ] && [ ! -s "$f" ] && continue
            return 0
        done
    done
    return 1
}
cf_keep=""
if [ -f "${CF_DIR}/installed-by-plugin" ]; then
    # Something else uses cloudflared: its own service or settings, or a copy still running (ours is
    # stopped by now).
    if systemctl list-unit-files --no-legend 'cloudflared*' 2>/dev/null | grep -q .; then
        cf_keep="a cloudflared service of its own is set up"
    elif cf_settings; then
        cf_keep="cloudflared has settings of its own (in /etc/cloudflared or /usr/local/etc/cloudflared)"
    elif pgrep -x cloudflared >/dev/null 2>&1; then
        cf_keep="another cloudflared is running"
    fi
fi
if [ -n "$cf_keep" ]; then
    say "Left cloudflared installed, because ${cf_keep}. Remove it yourself if nothing needs it (apt purge cloudflared)."
elif [ -f "${CF_DIR}/installed-by-plugin" ]; then
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=60 purge -y -qq cloudflared >/dev/null 2>&1 || true
    removed_or_say cloudflared cloudflared
    # What the package's own scripts leave behind: its marker folder (only that marker in it) and
    # the /usr/local/bin link to the program, once the program is gone.
    for d in $CF_ETC; do
        if [ -d "$d" ] && [ ! -L "$d" ] && ! cf_settings; then
            rm -f "$d/.installedFromPackageManager"; rmdir "$d" 2>/dev/null || true
        fi
    done
    link="${REMOTE_BUTTONS_CF_LINK:-/usr/local/bin/cloudflared}"
    if [ -L "$link" ] && [ ! -e "$link" ]; then rm -f "$link"; fi
    rm -f /etc/apt/keyrings/fpp-remote-buttons-cloudflare.gpg \
          /etc/apt/sources.list.d/fpp-remote-buttons-cloudflare.list \
          /etc/apt/preferences.d/fpp-remote-buttons-cloudflare
    rm -f "${CF_DIR}/installed-by-plugin"
    if [ "$REINSTALL" = "1" ] && [ -d "$CF_DIR" ] && [ ! -L "$CF_DIR" ]; then
        touch "${CF_DIR}/removed-by-reinstall" && chown -h fpp:fpp "${CF_DIR}/removed-by-reinstall"
    fi
fi

if [ "$REINSTALL" = "1" ]; then
    if [ -d "$DATA" ]; then
        rm -f "$DATA/restore-pending" && touch "$DATA/restore-pending" && chown -h fpp:fpp "$DATA/restore-pending"
    fi
else
    # The sample clips install copied into the music folder: only those still exactly as copied.
    MUSIC="${MEDIADIR}/music"
    RECORD="${MEDIADIR}/plugindata/${REPO}/sample-audio.cksum"
    if [ -f "$RECORD" ]; then
        while read -r crc size name; do
            case "$name" in ""|*/*) continue ;; esac
            if [ -f "$MUSIC/$name" ] && [ "$(cksum < "$MUSIC/$name" | awk '{ print $1 " " $2 }')" = "$crc $size" ]; then
                rm -f "$MUSIC/$name"
            fi
        done < "$RECORD"
        rmdir "$MUSIC/RemoteButtons" 2>/dev/null || true      # an older version's folder, if empty
    fi
    # Port forwarding's name (DuckDNS or the owner's Cloudflare domain) stops pointing at this home.
    # (After a Reinstall, apply.sh does it: nothing faces the network until "Turn back on".)
    if [ -s "$DATA/portforward/dns.live" ]; then
        (cd "$HERE" && t 30 python3 -m remote_buttons.pfctl clear "$DATA") >/dev/null 2>&1 || true
    fi
    rm -rf "${MEDIADIR}/plugindata/${REPO}"
    rm -f "${MEDIADIR}/config/plugin.${REPO}"
    # The dark playlists the plugin made for its pause buttons, through FPP's playlist API (FPP
    # plugin guidelines 3.4). If FPP's web server doesn't answer, they stay: delete them in FPP.
    FPP_URL="${REMOTE_BUTTONS_FPP_URL:-http://127.0.0.1}"        # tests point this elsewhere
    for name in $(t 10 curl -s "$FPP_URL/api/playlists" 2>/dev/null | python3 -c '
import json, re, sys
try:
    names = json.load(sys.stdin)
except ValueError:
    names = []
print(" ".join(n for n in names if isinstance(n, str) and re.fullmatch(r"(fpp-remote-buttons|RemoteButtons)_Pause_[0-9]+", n)))
' 2>/dev/null); do
        # Only one still exactly as the plugin made it; one the owner edited stays.
        if (cd "$HERE" && REMOTE_BUTTONS_FPP_URL="$FPP_URL" t 10 python3 -m remote_buttons.migrate ours "$name") 2>/dev/null; then
            t 10 curl -s -X DELETE "$FPP_URL/api/playlist/$name" >/dev/null 2>&1 || true
        fi
    done
    # Last, the plugin's log and its rotated copies (a Reinstall keeps them). What this script said is
    # also in Plugin Manager's output.
    rm -f "${LOGDIR}/plugin-${REPO}.log" "${LOGDIR}/plugin-${REPO}.log".[0-9]*
fi
exit 0
