#!/bin/bash
# Remote Buttons: make the player match the plugin's settings. Run as root by
# fpp-remote-buttons-apply.service whenever config/plugin.fpp-remote-buttons changes, so the
# plugin's page (which runs as fpp) never needs root. It reads only these settings, each from a
# fixed set of values, and does only these things:
#
#   RemoteButtonsEnabled / RemoteButtonsPort   start, restart or stop the button page
#   RemoteButtonsTailscaleInstall = <number>   install Tailscale (pinned source), if missing: once per click
#   RemoteButtonsTailscaleUpdate = <number>    update the Tailscale the plugin installed: once per click
#   RemoteButtonsTailscaleConnect = <number>   start a Tailscale login, when a new number appears
#   RemoteButtonsFunnel = 1 / 0                add or remove the plugin's own Funnel entry
#   RemoteButtonsCloudflareInstall = <number>  install cloudflared (pinned source), if missing: once per click
#   RemoteButtonsCloudflareUpdate = <number>   update the cloudflared the plugin installed: once per click
#   RemoteButtonsCloudflare = 1 / 0            run or stop the owner's Cloudflare tunnel
#   RemoteButtonsCloudflareToken = <number>    a new tunnel token was saved: restart the tunnel with it
#   RemoteButtonsPF = 1 / 0, RemoteButtonsPFPort   port forwarding: the button page serves HTTPS on that port
#   RemoteButtonsPFSetup = <number>            new port forwarding settings: check the address and certificate now
#   RemoteButtonsRestore = <number>            "Turn back on" after a Reinstall or FPP OS upgrade
#   RemoteButtonsHomeNetwork = open / closed  with a tunnel chosen: whether the page answers on the home network
#   RemoteButtonsTailnetFPP = block / allow    whether other Tailscale devices may open FPP on this player
#   RemoteButtonsTailscaleDisconnect = <number> disconnect this player from Tailscale (tailscale down)
#   RemoteButtonsTailscaleUse = buttons / remote   a Tailscale the plugin installed: only for Remote Buttons
#                                                  (the default: disconnected while not needed), or also
#                                                  to reach this player remotely (always left connected)
#   (and plugindata/.../breaker.json)          the safety switch: off while "tripped" is true
#   (and plugindata/.../restore-pending)       after a Reinstall or OS upgrade: everything that faces the
#                                              network stays off until the owner clicks "Turn back on"
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"

REPO=fpp-remote-buttons
SERVICE=fpp-remote-buttons.service
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CONF="${MEDIADIR}/config/plugin.${REPO}"
DATA="${MEDIADIR}/plugindata/${REPO}"
TS_DIR="${DATA}/tailscale"
CF_DIR="${DATA}/cloudflare"
CF_UNIT=fpp-remote-buttons-cloudflared.service
CF_BLOCK="${REMOTE_BUTTONS_UNITDIR:-/etc/systemd/system}/${CF_UNIT}.d/home-network-block.conf"   # tests point these elsewhere
RESOLVED_STUB="${REMOTE_BUTTONS_RESOLVED_STUB:-/run/systemd/resolve/stub-resolv.conf}"
PF_DIR="${DATA}/portforward"
PLUGIN_LOG="${LOGDIR}/plugin-${REPO}.log"
# The data folder and the log belong to fpp, and the button page (also fpp) can write there. A link
# planted there must never lead this script, running as root, to the system's own files: so it
# writes them as fpp, and never follows a link when it changes an owner.
as_fpp() {    # run as fpp (no PAM session, so nothing extra in the system log); tests run as a normal user
    if [ "$(id -u)" = 0 ]; then setpriv --reuid=fpp --regid=fpp --init-groups -- "$@"; else "$@"; fi
}
put() {       # put <file> <text>: replace a file in one of fpp's folders with one line, as fpp
    as_fpp /bin/sh -c 'mkdir -p -m 0700 "${1%/*}" && rm -f "$1" && umask 077 && printf "%s\n" "$2" > "$1"' put "$1" "$2"
}
fpp_dir() { as_fpp mkdir -p -m 0700 "$1"; }
log() { as_fpp /bin/sh -c 'printf "%s\n" "$2" >> "$1"' log "$PLUGIN_LOG" "$(date '+%Y-%m-%d %H:%M:%S') apply: $*"; }
# The log is shared with the button page, which runs as fpp: keep it owned by fpp, like FPP's own logs.
if [ -L "$PLUGIN_LOG" ]; then rm -f "$PLUGIN_LOG"; fi
if [ -e "$PLUGIN_LOG" ]; then chown -h fpp:fpp "$PLUGIN_LOG"; fi
as_fpp touch "$PLUGIN_LOG" && as_fpp chmod 0664 "$PLUGIN_LOG"

setting() {   # the value of one `key = "value"` line, quotes optional
    [ -f "$CONF" ] && sed -n "s/^$1[[:space:]]*=[[:space:]]*\"\{0,1\}\([^\"]*\)\"\{0,1\}[[:space:]]*\$/\1/p" "$CONF" | tail -n 1
}
PORT="$(setting RemoteButtonsPort)"
case "$PORT" in ''|*[!0-9]*) PORT=8098 ;; esac
# Only the way in the owner chose is ever on, even if a restored backup asks for more than one.
# (Settings from before the choice existed have none: then Cloudflare wins, as the settings page shows it.)
ACCESS="$(setting RemoteButtonsAccess)"
if [ -z "$ACCESS" ]; then
    if [ "$(setting RemoteButtonsCloudflare)" = "1" ]; then ACCESS=cloudflare; elif [ "$(setting RemoteButtonsFunnel)" = "1" ]; then ACCESS=tailscale; fi
fi

# After a Reinstall (fpp_uninstall.sh) or an FPP OS upgrade (scripts/postStart.sh), nothing that faces
# the network starts by itself: not the button page, a tunnel, a forwarded port or a tunnel install.
# The owner's settings are kept; clicking "Turn back on" on the Status tab removes the marker.
paused=""
if [ -f "$DATA/restore-pending" ]; then paused=1; fi
enabled() { if [ -z "$paused" ] && [ "$(setting RemoteButtonsEnabled)" = "1" ]; then echo 1; else echo 0; fi; }
# FPP's banner follows whatever this run leaves in place (remote_buttons/banner.py writes the messages,
# the banner relay in fppd shows them). On the way out, however this script ends; a pass that runs
# again (exec, below) writes it at its own end.
write_banner() { (cd "$HERE" && as_fpp $(command -v timeout >/dev/null && echo timeout 20) python3 -m remote_buttons.banner "$DATA" "${ACCESS:-home}" "$(enabled)") >/dev/null 2>&1 || true; }
trap write_banner EXIT
# The button page, its public ways in and the tunnel run only while FPP does: their units are part of
# fppd.service, so systemd stops them with it and starts them with it. This script never starts them
# while FPP is stopped (or stopping), and stops any still running once FPP is down for good (inactive
# or failed), in case systemd didn't. It never stops them while fppd is "activating": that lasts until
# every plugin's postStart script has finished (up to 90 s), and a page stopped then never came back.
fppd_state() { systemctl is-active fppd.service 2>/dev/null; }
fppd_stopped() { case "$(fppd_state)" in inactive|failed|deactivating|"") return 0 ;; esac; return 1; }
fppd_down() { case "$(fppd_state)" in inactive|failed|"") return 0 ;; esac; return 1; }
t() { if command -v timeout >/dev/null; then timeout "$@"; else shift; "$@"; fi; }   # bounded: a hung daemon can't hang this script

# systemd ignores a change to a watched file while this script runs, and doesn't start it again
# afterwards. So note what it read, and at the end run again if anything changed meanwhile: an
# emergency off pressed a second after a settings change still takes effect.
inputs() { cat "$CONF" "$DATA/breaker.json" "$DATA/page-started" 2>/dev/null | cksum; [ -f "$DATA/restore-pending" ] && echo paused; }
inputs_at_start="$(inputs)"
# A turn-off that failed is tried again in a minute, and the Remote access tab says so meanwhile.
# --no-block: the retry unit only queues the run and ends, so when that run fails too and asks again,
# the name is free (with a blocking start it was still running, systemd refused, and it never retried).
retry_later() {   # [seconds, default 60]
    systemctl is-active --quiet fpp-remote-buttons-apply-retry.timer 2>/dev/null && return 0   # one is on its way
    systemd-run --quiet --collect --unit=fpp-remote-buttons-apply-retry --on-active="${1:-60}" \
        systemctl --no-block start fpp-remote-buttons-apply.service 2>/dev/null \
        || log "couldn't schedule a retry (systemd-run refused); the 15-minute backstop runs this again"
}
# FPP's own ports are never published, whatever the settings say: its pages and SSH (1024 and
# below), its web terminal (4200) and fppd (32320-32329).
fpp_port() { [ "$1" -le 1024 ] || [ "$1" = 4200 ] || { [ "$1" -ge 32320 ] && [ "$1" -le 32329 ]; }; }
# The button page itself answers on this port, and not FPP or anything else: its /rb-owner/alive
# answers only on this player, with the key it writes at each start (read again each try).
button_page_answers() {
    local _ key
    for _ in 1 2 3 4 5 6 7 8; do
        key="$(cat "$DATA/owner.key" 2>/dev/null)"
        curl -s -m 3 -H "X-Remote-Buttons-Owner: $key" "http://127.0.0.1:$1/rb-owner/alive" 2>/dev/null | grep -qx ok && return 0
        sleep 1
    done
    return 1
}

# The safety switch (remote_buttons/breaker.py) takes the public address off while tripped, without
# changing the owner's setting; it comes back when the trip clears.
tripped="$(python3 -c 'import json,sys; print(1 if json.load(open(sys.argv[1])).get("tripped") else 0)' "$DATA/breaker.json" 2>/dev/null)"

# --- Port forwarding: decided first, because the button page itself serves the HTTPS port ----
pf_port=""
pf_why=""
if [ "$ACCESS" = "portforward" ] && [ "$(setting RemoteButtonsPF)" = "1" ]; then
    if [ "$tripped" = "1" ]; then
        pf_why=" by the safety switch"
    else
        pf_port="$(setting RemoteButtonsPFPort)"
        case "$pf_port" in ''|*[!0-9]*) pf_port=8443 ;; esac
        if [ "$pf_port" -le 1024 ] || [ "$pf_port" -gt 65535 ] || [ "$pf_port" = "$PORT" ]; then pf_port=8443; fi
    fi
fi
pf_changed=""        # the name follows the port: the address job runs at once (below)
if [ -n "$pf_port" ] && [ "$(enabled)" = "1" ]; then
    if [ "$(cat "$PF_DIR/listen" 2>/dev/null)" != "$pf_port" ]; then
        put "$PF_DIR/listen" "$pf_port"
        pf_changed=1
        log "port forwarding on: HTTPS on port $pf_port"
    fi
elif [ -f "$PF_DIR/listen" ]; then
    rm -f "$PF_DIR/listen"
    pf_changed=1
    log "port forwarding off${pf_why}"
fi

# --- The button page ---------------------------------------------------------------------
applied="${DATA}/.applied"          # what was last applied; fpp_install.sh removes it to force a restart
if [ "$(enabled)" = "1" ] && fppd_stopped; then
    # Waits for FPP: not started here, but left enabled, so it starts with fppd. systemd stops it with
    # fppd (PartOf); if FPP is down and it's somehow still running, it's stopped here.
    if fppd_down && systemctl is-active --quiet "$SERVICE"; then
        systemctl stop "$SERVICE" 2>/dev/null
        log "button page stopped while FPP is stopped; it starts again with FPP"
    fi
    systemctl enable "$SERVICE" 2>/dev/null
elif [ "$(enabled)" = "1" ]; then
    # Closed to the home network only with a tunnel chosen; it then listens on 127.0.0.1 (serve.py decides
    # the same way). In the "applied" state, so changing it restarts the page.
    closed=""
    case "$ACCESS" in tailscale|cloudflare) [ "$(setting RemoteButtonsHomeNetwork)" = closed ] && closed=" tunnel-only" ;; esac
    want="on $PORT${pf_port:+ https $pf_port}${closed}"
    if [ "$(cat "$applied" 2>/dev/null)" != "$want" ] || ! systemctl is-active --quiet "$SERVICE"; then
        systemctl enable "$SERVICE" 2>/dev/null
        if systemctl restart "$SERVICE"; then
            log "button page on (port $PORT${closed:+, closed to the home network})"
        else
            log "button page failed to start; see this log and: journalctl -u $SERVICE"
        fi
        [ -d "$DATA" ] && put "$applied" "$want"
    fi
else
    if systemctl is-enabled --quiet "$SERVICE" 2>/dev/null || systemctl is-active --quiet "$SERVICE"; then
        systemctl disable --now "$SERVICE" 2>/dev/null
        log "button page off"
    fi
    rm -f "$applied"
fi

# --- Shared by Tailscale and Cloudflare --------------------------------------------------------
out_file() {  # an output file in <dir> the settings page (user fpp) can read
    fpp_dir "$1"
    as_fpp /bin/sh -c 'rm -f "$1" && umask 077 && : > "$1"' out_file "$1/$2"
}
job() {       # run a long step as its own job, so it outlives this script; output to a file in <dir>
    local name="$1" dir="$2" out="$3"; shift 3
    out_file "$dir" "$out"
    systemctl reset-failed "$name.service" 2>/dev/null
    systemd-run --quiet --collect --unit="$name" -p StandardOutput="truncate:$dir/$out" \
        -p StandardError=inherit -p TimeoutStopSec=5 "$@"
}
clicked() {   # clicked <setting> <done file>: true once for each new number the settings page writes
    local want; want="$(setting "$1")"
    case "$want" in ""|*[!0-9]*) return 1 ;; esac
    [ "$want" != "$(cat "$2" 2>/dev/null)" ] || return 1
    put "$2" "$want"
}
update_job() {   # update_job tailscale|cloudflared <dir>: the owner's Update click (pkg-update.sh decides
    # whether it can: a copy the plugin installed, or one installed from the vendor's package source)
    local pkg="$1" dir="$2" setting="RemoteButtonsTailscaleUpdate"
    [ "$pkg" = cloudflared ] && setting="RemoteButtonsCloudflareUpdate"
    if clicked "$setting" "$dir/update.done" && command -v "$pkg" >/dev/null \
            && ! systemctl is-active --quiet "fpp-remote-buttons-$pkg-update.service"; then
        log "updating $pkg"
        job "fpp-remote-buttons-$pkg-update" "$dir" update.out /bin/bash "$HERE/scripts/pkg-update.sh" "$pkg" "$dir"
    fi
}
supported_debian() {   # the releases the plugin installs Tailscale or cloudflared on; sets DISTRO and WHY
    . "${REMOTE_BUTTONS_OS_RELEASE:-/etc/os-release}"   # tests point this elsewhere
    WHY="This player runs ${PRETTY_NAME:-an unknown system}. The plugin can install it on Debian or Raspberry Pi OS 12 or 13 only"
    case "${ID}:${VERSION_CODENAME}" in
        debian:bookworm|debian:trixie) DISTRO=debian ;;
        raspbian:bookworm|raspbian:trixie) DISTRO=raspbian ;;     # 32-bit Raspberry Pi OS
        *) return 1 ;;
    esac
    case "${REMOTE_BUTTONS_MACHINE:-$(uname -m)}" in
        armv6*) WHY="This player has an ARMv6 processor (Raspberry Pi Zero or 1), which Tailscale and cloudflared don't support well enough to publish the button page"
                return 1 ;;
    esac
}

# --- Tailscale ------------------------------------------------------------------------------
py() { (cd "$HERE" && python3 -m remote_buttons.tsctl "$@"); }
ts_state() { t 20 tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("BackendState",""))' 2>/dev/null; }
# Userspace networking (tailscaled --tun=userspace-networking): tailnet devices then reach FPP as if
# from the player itself, so FPP's UI password doesn't apply and no firewall rule can tell them apart.
ts_userspace() { [ "$(t 20 tailscale status --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("TUN"))' 2>/dev/null)" = "False" ]; }

# Other Tailscale devices and FPP. Tailscale's own rules accept everything from tailscale0 in the
# filter table, so the block sits earlier, in the mangle table's INPUT (which Tailscale leaves alone).
# It drops new connections from tailnet devices except SSH, ping and Funnel's HTTPS ports (Funnel's
# visitors arrive over tailscale0 to tailscaled itself, which serves only the button page there).
TS_FW=fpp-rb-tailnet
tailnet_fw() {   # tailnet_fw on|off|check
    local ipt icmp ok=0
    for ipt in iptables ip6tables; do
        command -v "$ipt" >/dev/null || continue
        icmp=icmp; [ "$ipt" = ip6tables ] && icmp=ipv6-icmp
        case "$1" in
            on)
                "$ipt" -w 5 -t mangle -N "$TS_FW" 2>/dev/null || "$ipt" -w 5 -t mangle -F "$TS_FW"
                "$ipt" -w 5 -t mangle -A "$TS_FW" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
                "$ipt" -w 5 -t mangle -A "$TS_FW" -p tcp -m multiport --dports 22,443,8443,10000 -j RETURN
                "$ipt" -w 5 -t mangle -A "$TS_FW" -p "$icmp" -j RETURN
                "$ipt" -w 5 -t mangle -A "$TS_FW" -j DROP
                "$ipt" -w 5 -t mangle -C INPUT -i tailscale0 -j "$TS_FW" 2>/dev/null \
                    || "$ipt" -w 5 -t mangle -I INPUT -i tailscale0 -j "$TS_FW" ;;
            off)
                while "$ipt" -w 5 -t mangle -D INPUT -i tailscale0 -j "$TS_FW" 2>/dev/null; do :; done
                "$ipt" -w 5 -t mangle -F "$TS_FW" 2>/dev/null; "$ipt" -w 5 -t mangle -X "$TS_FW" 2>/dev/null ;;
            check)
                "$ipt" -w 5 -t mangle -C INPUT -i tailscale0 -j "$TS_FW" 2>/dev/null || return 1 ;;
        esac
        ok=1
    done
    [ "$ok" = 1 ]
}

# Install, only when asked and only if missing: once per click on Install, so a Tailscale the owner
# removed later stays removed. Never part of fpp_install.sh (guidelines 4.4, 14.14).
# (removed-by-reinstall: a Reinstall took away the Tailscale the plugin had installed. It comes back,
# same identity, only while Tailscale is the chosen way in: now, or whenever the owner chooses it again.)
if [ -z "$paused" ] && { clicked RemoteButtonsTailscaleInstall "$TS_DIR/install.done" \
                         || { [ -f "$TS_DIR/removed-by-reinstall" ] && [ "$ACCESS" = tailscale ]; }; } \
        && ! command -v tailscale >/dev/null \
        && ! systemctl is-active --quiet fpp-remote-buttons-ts-install.service; then
    if supported_debian; then
        log "installing Tailscale from pkgs.tailscale.com"
        job fpp-remote-buttons-ts-install "$TS_DIR" install.out /bin/bash "$HERE/scripts/tailscale-install.sh" "$VERSION_CODENAME" "$TS_DIR" "$DISTRO"
    else
        put "$TS_DIR/install.out" "${WHY}. You can install Tailscale yourself from tailscale.com, then come back."
    fi
fi

if command -v tailscale >/dev/null && [ -f "$TS_DIR/installed-by-plugin" ]; then
    # A Tailscale the plugin installed runs with log upload to Tailscale turned off. A package update
    # can replace /etc/default/tailscaled; put the flag back if so. (One the owner installed is theirs.)
    if [ -f /etc/default/tailscaled ] && ! grep -q -- '--no-logs-no-support' /etc/default/tailscaled; then
        sed -i 's/^FLAGS=.*/FLAGS="--no-logs-no-support"/' /etc/default/tailscaled
        grep -q '^FLAGS=' /etc/default/tailscaled || echo 'FLAGS="--no-logs-no-support"' >> /etc/default/tailscaled
        systemctl try-restart tailscaled && log "Tailscale: log upload to Tailscale turned off"
    fi
    # Keep a copy of this player's Tailscale identity (root-only), so a Reinstall or an FPP OS upgrade,
    # which removes /var/lib/tailscale, can bring the same device and address back.
    state_file="${TS_STATE_DIR:-/var/lib/tailscale}/tailscaled.state"
    # Its folder is root's, inside fpp's: refuse links, and start from no file, so the copy lands only there.
    if [ -s "$state_file" ] && ! cmp -s "$state_file" "$TS_DIR/identity/tailscaled.state"; then
        if [ -L "$TS_DIR" ] || [ -L "$TS_DIR/identity" ]; then
            log "Tailscale: not keeping a copy of this player's identity: its folder is a link"
        else
            fpp_dir "$TS_DIR"
            install -d -m 0700 -o root -g root "$TS_DIR/identity"
            rm -f "$TS_DIR/identity/tailscaled.state"
            install -m 0600 -o root -g root "$state_file" "$TS_DIR/identity/tailscaled.state"
        fi
    fi
fi

# Other Tailscale devices and FPP: blocked by default on a Tailscale the plugin installed. On one the
# owner (or another plugin) set up, nothing changes until the owner chooses on the Remote access tab.
tailnet_choice="$(setting RemoteButtonsTailnetFPP)"
case "$tailnet_choice" in block|allow) ;; *) tailnet_choice="" ;; esac
if [ -z "$tailnet_choice" ] && [ -f "$TS_DIR/installed-by-plugin" ]; then tailnet_choice=block; fi
if command -v tailscale >/dev/null && [ "$tailnet_choice" = block ]; then
    if ! tailnet_fw check; then
        if tailnet_fw on && tailnet_fw check; then
            log "Tailscale: other Tailscale devices can no longer open FPP on this player (SSH still can)"
        fi
    fi
    if tailnet_fw check; then put "$TS_DIR/firewall.state" "block"; else put "$TS_DIR/firewall.state" "unavailable"; fi
elif tailnet_fw check 2>/dev/null; then
    tailnet_fw off && log "Tailscale: other Tailscale devices can open FPP on this player again"
    put "$TS_DIR/firewall.state" "${tailnet_choice:-ask}"
elif command -v tailscale >/dev/null; then
    put "$TS_DIR/firewall.state" "${tailnet_choice:-ask}"
fi

[ -z "$paused" ] && update_job tailscale "$TS_DIR"

if command -v tailscale >/dev/null; then
    # Disconnect: once per click. "tailscale down" keeps the sign-in, so Connect brings it back.
    want_down="$(setting RemoteButtonsTailscaleDisconnect)"
    case "$want_down" in *[!0-9]*) want_down="" ;; esac
    if [ -n "$want_down" ] && [ "$want_down" != "$(cat "$TS_DIR/disconnect.done" 2>/dev/null)" ]; then
        put "$TS_DIR/disconnect.done" "$want_down"
        t 20 tailscale down >/dev/null 2>&1 && log "Tailscale: disconnected this player"
    fi

    # Log in: each click on Connect writes a new number; act once per number, only if needed.
    want_connect="$(setting RemoteButtonsTailscaleConnect)"
    case "$want_connect" in *[!0-9]*) want_connect="" ;; esac
    if [ -n "$want_connect" ] && [ "$want_connect" != "$(cat "$TS_DIR/connect.done" 2>/dev/null)" ]; then
        put "$TS_DIR/connect.done" "$want_connect"
        case "$(ts_state)" in
            NeedsLogin|NoState|Stopped|"")
                systemctl stop fpp-remote-buttons-ts-up.service 2>/dev/null
                log "starting a Tailscale login"
                # No flags: a bare "up" keeps every setting the owner may have chosen before.
                # A Tailscale the plugin installed but a Reinstall left stopped: start it first.
                if [ -f "$TS_DIR/installed-by-plugin" ] && ! systemctl is-active --quiet tailscaled; then
                    systemctl enable --now tailscaled 2>/dev/null; sleep 2
                fi
                if [ "$(ts_state)" = "Running" ]; then
                    log "Tailscale already signed in"
                elif ts_userspace; then
                    put "$TS_DIR/up.out" "Not connecting: this player's Tailscale runs in userspace networking mode, where your other Tailscale devices reach FPP as if from the player itself, without FPP's password. Change tailscaled's settings first."
                    log "Tailscale: not connecting in userspace networking mode"
                else
                    job fpp-remote-buttons-ts-up "$TS_DIR" up.out /usr/bin/timeout 900 tailscale up
                fi
                ;;
        esac
    fi

    # A Tailscale the plugin installed, used only for Remote Buttons (the default, until the owner says
    # they also use it to reach this player): connected only while it's needed, that is while Remote
    # Buttons is on, Tailscale is the chosen way in and FPP is running. "tailscale down" keeps the
    # sign-in. Only a disconnect the plugin made (ts-down-by-plugin) is ever undone: never the owner's.
    # A Tailscale someone else installed is never touched.
    if [ -f "$TS_DIR/installed-by-plugin" ]; then
        ts_use="$(setting RemoteButtonsTailscaleUse)"
        [ "$ts_use" = remote ] || ts_use=buttons
        ts_why=""
        if [ "$ts_use" = buttons ]; then
            if [ "$(enabled)" != "1" ]; then ts_why="Remote Buttons is off"
            elif [ "$ACCESS" != tailscale ]; then ts_why="another way in is chosen"
            elif fppd_stopped; then ts_why="FPP is stopped"
            fi
        fi
        ts_now_state="$(ts_state)"
        if [ -n "$ts_why" ] && [ "$ts_now_state" = Running ]; then
            if t 20 tailscale down >/dev/null 2>&1; then
                put "$TS_DIR/down-by-plugin" "$ts_why"
                log "Tailscale: disconnected, because ${ts_why} (it's used only for Remote Buttons here)"
            fi
        elif [ -n "$ts_why" ] && [ -f "$TS_DIR/down-by-plugin" ]; then
            put "$TS_DIR/down-by-plugin" "$ts_why"            # still down: the reason shown follows
        elif [ -z "$ts_why" ] && [ -f "$TS_DIR/down-by-plugin" ]; then
            if [ "$ts_now_state" = Stopped ] && t 30 tailscale up >/dev/null 2>&1; then
                rm -f "$TS_DIR/down-by-plugin"
                log "Tailscale: connected again"
            elif [ "$ts_now_state" = Running ]; then
                rm -f "$TS_DIR/down-by-plugin"
            fi
        fi
    fi

    # Funnel: only the plugin's own entry (the one whose "/" forwards to the button page).
    want_funnel="$(setting RemoteButtonsFunnel)"
    if [ "$want_funnel" = "1" ] && [ "$ACCESS" != "tailscale" ]; then
        want_funnel=0
        safety=" because another way in is chosen"
    fi
    if [ "$want_funnel" = "1" ] && [ "$tripped" = "1" ]; then
        want_funnel=0
        safety=" by the safety switch"
    fi
    # Remote Buttons turned off: nothing to publish. The owner's "public" choice is kept, so turning
    # Remote Buttons back on also puts it back on the internet.
    if [ "$want_funnel" = "1" ] && [ "$(enabled)" != "1" ]; then
        want_funnel=0
        safety=" because Remote Buttons is off"
    fi
    if [ "$want_funnel" = "1" ] && fppd_stopped; then
        want_funnel=0
        safety=" while FPP is stopped"
    fi
    if [ "$want_funnel" = "1" ] && ts_userspace; then
        want_funnel=0
        safety=" (userspace networking mode)"
        put "$TS_DIR/funnel.out" "Funnel stays off: this player's Tailscale runs in userspace networking mode, where your other Tailscale devices reach FPP as if from the player itself, without FPP's password."
    fi
    # Tailscale just installed or restarted (Turn back on, a boot): it takes a few seconds to connect.
    # Wait for it here, and if it still isn't connected, look again in a minute, so Funnel isn't
    # left off just because this ran a moment too early.
    ts_now=""
    if [ "$want_funnel" = "1" ]; then
        ts_now="$(ts_state)"
        for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
            case "$ts_now" in ""|NoState|Starting) sleep "${REMOTE_BUTTONS_TS_WAIT:-2}"; ts_now="$(ts_state)" ;; *) break ;; esac
        done
        case "$ts_now" in
            ""|NoState|Starting)
                # Logged once, not every minute, if Tailscale stays down.
                [ -f "$TS_DIR/funnel.wait" ] || log "Tailscale is still connecting; turning Funnel on once it has (trying again every minute)"
                put "$TS_DIR/funnel.wait" "$ts_now"
                retry_later ;;
            *) rm -f "$TS_DIR/funnel.wait" ;;
        esac
    fi
    if [ "$want_funnel" = "1" ] && [ "$ts_now" = "Running" ]; then
        mine="$(py ours "$PORT")"
        rm -f "$TS_DIR/funnel-off.err"
        if [ -z "$mine" ] && ! systemctl is-active --quiet fpp-remote-buttons-ts-funnel.service; then
          # Publish only the button page: never one of FPP's ports, nor whatever else is on this one.
          if fpp_port "$PORT" || ! button_page_answers "$PORT"; then
            put "$TS_DIR/funnel.out" "Funnel stays off: the button page isn't answering on port $PORT, so turning Funnel on could publish something else. Check the port on the Status tab."
            log "Tailscale Funnel not turned on: the button page isn't answering on port $PORT"
          else
            # A changed button page port leaves an old entry behind: remove it first.
            for old in $(cat "$TS_DIR/funnel.port" 2>/dev/null); do t 20 tailscale funnel --https="$old" off >/dev/null 2>&1; done
            https="$(py funnel-port "$PORT")"
            if [ -n "$https" ]; then
                put "$TS_DIR/funnel.port" "$https"
                log "turning on Tailscale Funnel (https port $https)"
                # Waits, up to 15 minutes, if Funnel must first be allowed on the tailnet.
                job fpp-remote-buttons-ts-funnel "$TS_DIR" funnel.out /usr/bin/timeout 900 \
                    tailscale funnel --bg --https="$https" "http://127.0.0.1:$PORT"
            else
                put "$TS_DIR/funnel.out" "Funnel's ports (443, 8443, 10000) are all in use by other things on this player."
            fi
          fi
        fi
    elif [ "$want_funnel" = "0" ]; then
        systemctl stop fpp-remote-buttons-ts-funnel.service 2>/dev/null
        mine="$(py ours "$PORT") $(cat "$TS_DIR/funnel.port" 2>/dev/null)"
        for https in $(echo $mine | tr ' ' '\n' | sort -u); do
            for _ in 1 2 3; do
                if t 20 tailscale funnel --https="$https" off >/dev/null 2>&1; then
                    log "Tailscale Funnel off${safety:-} (https port $https)"; break
                fi
                sleep 2
            done
        done
        rm -f "$TS_DIR/funnel.port"
        if [ -n "$(py ours "$PORT")" ]; then
            put "$TS_DIR/funnel-off.err" "Tailscale didn't turn Funnel off, so the button page may still be on the internet. Trying again every minute."
            log "Tailscale Funnel could not be turned off${safety:-}; trying again in a minute"
            retry_later
        else
            rm -f "$TS_DIR/funnel-off.err"
        fi
    fi
fi

# --- Cloudflare Tunnel ----------------------------------------------------------------------
# Install, only when asked and only if missing: once per click. Never part of fpp_install.sh (guidelines 4.4, 14.14).
# After a Reinstall removed it (removed-by-reinstall), it comes back only while Cloudflare is the chosen way in.
if [ -z "$paused" ] && { clicked RemoteButtonsCloudflareInstall "$CF_DIR/install.done" \
                         || { [ -f "$CF_DIR/removed-by-reinstall" ] && [ "$ACCESS" = cloudflare ]; }; } \
        && ! command -v cloudflared >/dev/null \
        && ! systemctl is-active --quiet fpp-remote-buttons-cf-install.service; then
    if supported_debian; then
        log "installing cloudflared from pkg.cloudflare.com"
        job fpp-remote-buttons-cf-install "$CF_DIR" install.out /bin/bash "$HERE/scripts/cloudflared-install.sh" "$CF_DIR"
    else
        put "$CF_DIR/install.out" "${WHY}. You can install cloudflared yourself from Cloudflare's instructions, then come back."
    fi
fi

[ -z "$paused" ] && update_job cloudflared "$CF_DIR"

# The tunnel: runs the owner's tunnel with the token they pasted. Its routes are set in their
# Cloudflare account; the settings page shows them and warns about any that aren't the button page.
want_cf="$(setting RemoteButtonsCloudflare)"
cf_why=""
if [ "$want_cf" = "1" ] && [ "$ACCESS" != "cloudflare" ]; then want_cf=0; cf_why=" because another way in is chosen"; fi
if [ "$want_cf" = "1" ] && [ "$tripped" = "1" ]; then want_cf=0; cf_why=" by the safety switch"; fi
if [ "$want_cf" = "1" ] && [ "$(enabled)" != "1" ]; then want_cf=0; cf_why=" because Remote Buttons is off"; fi
cf_applied="$CF_DIR/.applied"       # the token last started with (its checksum), so a new one restarts it
# The tunnel may reach the button page (on this player) and Cloudflare, and nothing else on the home
# network, whatever routes the Cloudflare account has: private network routes and WARP can't be seen
# from the player, so they're blocked instead (systemd's IPAddressDeny). Its name lookups then go to
# systemd-resolved on this player, as the router's own DNS is blocked too. Without systemd-resolved
# there is no block (the tunnel couldn't find Cloudflare), and the Remote access tab says so.
# cf_home_block: true if the block changed, so a running tunnel restarts with it.
cf_home_block() {
    local want=""
    if [ -s "$RESOLVED_STUB" ]; then
        want="# Written by Remote Buttons (scripts/apply.sh): the tunnel can't reach the home network.
[Service]
IPAddressDeny=10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10
BindReadOnlyPaths=${RESOLVED_STUB}:/etc/resolv.conf"
    fi
    if [ "$(cat "$CF_BLOCK" 2>/dev/null)" = "$want" ] || { [ -z "$want" ] && [ ! -e "$CF_BLOCK" ]; }; then
        return 1
    fi
    if [ -n "$want" ]; then
        mkdir -p "${CF_BLOCK%/*}" && printf '%s\n' "$want" > "$CF_BLOCK" && chmod 0644 "$CF_BLOCK"
        log "Cloudflare tunnel: blocked from the home network"
    else
        rm -f "$CF_BLOCK"
        log "Cloudflare tunnel: not blocked from the home network (systemd-resolved isn't running)"
    fi
    systemctl daemon-reload
}
if [ "$want_cf" = "1" ] && fppd_stopped; then
    # Waits for FPP, like the button page: not started here; systemd starts it with fppd, and stops it
    # with fppd (PartOf). If FPP is down and it's somehow still running, it's stopped here.
    if fppd_down && systemctl is-active --quiet "$CF_UNIT"; then
        systemctl stop "$CF_UNIT" 2>/dev/null
        log "Cloudflare tunnel stopped while FPP is stopped; it starts again with FPP"
    fi
elif [ "$want_cf" = "1" ] && command -v cloudflared >/dev/null && [ -s "$CF_DIR/token.env" ]; then
    sum="$(cksum < "$CF_DIR/token.env")"
    block_changed=""; cf_home_block && block_changed=1
    if [ -n "$block_changed" ] || [ "$(cat "$cf_applied" 2>/dev/null)" != "$sum" ] || ! systemctl is-active --quiet "$CF_UNIT"; then
        systemctl enable "$CF_UNIT" 2>/dev/null
        if systemctl restart "$CF_UNIT"; then
            log "Cloudflare tunnel on"
        else
            log "Cloudflare tunnel failed to start; see the Remote access tab and: journalctl -u $CF_UNIT"
        fi
        put "$cf_applied" "$sum"
    fi
elif systemctl is-enabled --quiet "$CF_UNIT" 2>/dev/null || systemctl is-active --quiet "$CF_UNIT"; then
    systemctl disable --now "$CF_UNIT" 2>/dev/null
    rm -f "$cf_applied"
    if systemctl is-active --quiet "$CF_UNIT"; then
        put "$CF_DIR/stop.err" "The Cloudflare tunnel didn't stop, so the button page may still be on the internet. Trying again every minute."
        log "Cloudflare tunnel could not be stopped${cf_why}; trying again in a minute"
        retry_later
    else
        rm -f "$CF_DIR/stop.err"
        log "Cloudflare tunnel off${cf_why}"
    fi
else
    rm -f "$CF_DIR/stop.err"
fi

# --- A newer Tailscale or cloudflared: a check once a day -------------------------------------
# Only while Remote Buttons is on, Tailscale Funnel or Cloudflare Tunnel is the chosen way in, and its
# program is on this player, whoever installed it (remote_buttons/updates.py). A new choice, or the program appearing,
# checks straight away; otherwise the timer checks once a day.
UPD_TIMER=fpp-remote-buttons-updates.timer
# While it runs: cloudflared only while Remote Buttons is on (it's stopped otherwise); Tailscale while
# it's connected, even with Remote Buttons off (the owner may use it to reach this player). Never while
# waiting for Turn back on.
upd_pkg=""
if [ -z "$paused" ]; then
    case "$ACCESS" in
        tailscale) command -v tailscale >/dev/null && [ "$(ts_state)" = Running ] && upd_pkg=tailscale ;;
        cloudflare) command -v cloudflared >/dev/null && [ "$(enabled)" = "1" ] && upd_pkg=cloudflared ;;
    esac
fi
if [ -n "$upd_pkg" ]; then
    if [ "$upd_pkg" != "$(cat "$DATA/updates.watching" 2>/dev/null)" ]; then
        put "$DATA/updates.watching" "$upd_pkg"
        systemctl enable --now "$UPD_TIMER" 2>/dev/null && log "updates: checking once a day for a newer $upd_pkg"
        systemctl start --no-block fpp-remote-buttons-updates.service 2>/dev/null || true
    elif ! systemctl is-active --quiet "$UPD_TIMER"; then
        systemctl enable --now "$UPD_TIMER" 2>/dev/null || true
    fi
else
    if [ -e "$DATA/updates.watching" ] || systemctl is-enabled --quiet "$UPD_TIMER" 2>/dev/null; then
        systemctl disable --now "$UPD_TIMER" 2>/dev/null || true
        rm -f "$DATA/updates.watching"
        log "updates: stopped checking for a newer Tailscale or cloudflared"
    fi
fi

# --- Port forwarding: the address and certificate job ---------------------------------------
# Runs as fpp every 5 minutes (fpp-remote-buttons-pf.timer) while port forwarding is chosen and set up,
# and Remote Buttons is on. The name points at the home only while the port is open: closed, it
# points nowhere (remote_buttons/pfctl.py).
PF_TIMER=fpp-remote-buttons-pf.timer
if [ "$ACCESS" = "portforward" ] && [ -s "$PF_DIR/dns.json" ] && [ "$(enabled)" = "1" ]; then
    if ! systemctl is-active --quiet "$PF_TIMER"; then
        systemctl enable --now "$PF_TIMER" 2>/dev/null && log "port forwarding: keeping the address and certificate current"
    fi
    setup="$(setting RemoteButtonsPFSetup)"
    case "$setup" in *[!0-9]*) setup="" ;; esac
    if [ -n "$setup" ] && [ "$setup" != "$(cat "$PF_DIR/setup.done" 2>/dev/null)" ]; then
        put "$PF_DIR/setup.done" "$setup"
        pf_changed=1
    fi
    if [ -n "$pf_changed" ]; then systemctl start --no-block fpp-remote-buttons-pf.service; fi
else
    if systemctl is-enabled --quiet "$PF_TIMER" 2>/dev/null || systemctl is-active --quiet "$PF_TIMER"; then
        systemctl disable --now "$PF_TIMER" 2>/dev/null
        log "port forwarding: stopped keeping the address current"
    fi
    # Another way in, Remote Buttons off, or waiting for Turn back on: the name stops pointing here.
    if [ -s "$PF_DIR/dns.live" ]; then
        if err="$( (cd "$HERE" && as_fpp $(command -v timeout >/dev/null && echo timeout 60) python3 -m remote_buttons.pfctl clear "$DATA") 2>&1 >/dev/null)"; then
            log "port forwarding: the name no longer points at this home"
        else
            log "port forwarding: couldn't clear the name (${err:-no answer}); trying again in a minute"
            retry_later
        fi
    fi
fi

# FPP still starting or stopping: look again in 30 s, so the page and the way in follow however it
# ends, however long other plugins' start scripts take.
case "$(fppd_state)" in activating|deactivating) [ "$(enabled)" = "1" ] && retry_later 30 ;; esac
# The banner, before the last look for changes: a change made while it's written (a second or more)
# is then still seen. The EXIT trap stays only for a run that ends early.
write_banner
trap - EXIT
# Something changed while this ran (see inputs above): run again, a few times at most.
if [ "$(inputs)" != "$inputs_at_start" ] && [ "${RB_APPLY_PASS:-1}" -lt 5 ]; then
    log "settings changed while they were being applied; applying them again"
    RB_APPLY_PASS=$(( ${RB_APPLY_PASS:-1} + 1 )) exec /bin/bash "$0"
fi
exit 0
