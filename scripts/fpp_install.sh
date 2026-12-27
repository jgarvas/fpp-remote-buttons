#!/bin/bash
# Remote Buttons: install. FPP's Plugin Manager runs this as root.
# Safe to run again (Reinstall All, updates). It installs, but does not start, the button page:
# the owner turns that on from the plugin's page (FPP plugin guidelines 4.4).
set -e
: "${FPPDIR:=/opt/fpp}"
. "${FPPDIR}/scripts/common"            # MEDIADIR, LOGDIR

REPO=fpp-remote-buttons
UNITDIR="${REMOTE_BUTTONS_UNITDIR:-/etc/systemd/system}"   # tests point this elsewhere
HERE="$(cd "$(dirname "$0")/.." && pwd)"
DATA="${MEDIADIR}/plugindata/${REPO}"
PLUGIN_LOG="${LOGDIR}/plugin-${REPO}.log"
log() { echo "$*"; echo "$(date '+%Y-%m-%d %H:%M:%S') install: $*" >> "$PLUGIN_LOG"; }
# The log is shared with the button page, which runs as fpp: keep it owned by fpp, like FPP's own logs.
# Never through a link someone planted there (the folder is fpp's): remove one, and change owners with -h.
if [ -L "$PLUGIN_LOG" ]; then rm -f "$PLUGIN_LOG"; fi
touch "$PLUGIN_LOG" && chown -h fpp:fpp "$PLUGIN_LOG" && chmod 0664 "$PLUGIN_LOG"

# FPP 10 installs the packages declared in pluginInfo.json before running this. Only check.
if ! python3 -c 'import flask, waitress, requests, qrcode' 2>/dev/null; then
    log "Missing Python packages (python3-flask, python3-waitress, python3-requests, python3-qrcode)."
    log "They are installed by FPP 10's Plugin Manager; this plugin needs FPP 10 or later."
    exit 1
fi

# Settings, secrets and the press log live outside the plugin folder, private to fpp.
install -d -m 0700 -o fpp -g fpp "$DATA"
if [ ! -f "$DATA/settings.json" ]; then
    rm -f "$DATA/settings.json"         # a link left there, never followed
    install -m 0600 -o fpp -g fpp "$HERE/sample-settings.json" "$DATA/settings.json"
    log "Created sample settings."
fi
if [ ! -f "$DATA/secrets.json" ]; then
    rm -f "$DATA/secrets.json"
    (set -C; printf '{}\n' > "$DATA/secrets.json")
    chown -h fpp:fpp "$DATA/secrets.json"
    chmod 0600 "$DATA/secrets.json"
fi

# Sample announcement clips (audio/, own license: audio/LICENSE) go into FPP's music folder, where
# announcement buttons find their files. A clip is copied only where no file of that name exists, or
# where the file is still the copy this script made (so an update can bring a newer clip). A file the
# owner put there or changed is never overwritten. The record lets uninstall remove only our copies.
# They go straight into the music folder (FPP has no subfolders there), named fpp-remote-buttons-<clip>.
MUSIC="${MEDIADIR}/music"
RECORD="$DATA/sample-audio.cksum"
# Older versions used music/RemoteButtons/<clip>: move the copies still as installed; a clip the owner
# changed stays where it is (theirs now), and their buttons keep pointing at it.
OLD="${MUSIC}/RemoteButtons"
if [ -f "$RECORD" ] && [ -d "$OLD" ] && [ ! -L "$OLD" ]; then
    while read -r crc size name; do
        case "$name" in ""|*/*) continue ;; fpp-remote-buttons-*) echo "$crc $size $name"; continue ;; esac
        new="${MUSIC}/fpp-remote-buttons-$name"
        if [ -f "$OLD/$name" ] && [ ! -L "$OLD/$name" ] && [ ! -e "$new" ] \
                && [ "$(cksum < "$OLD/$name" | awk '{ print $1 " " $2 }')" = "$crc $size" ]; then
            mv "$OLD/$name" "$new"
            log "Moved the sample clip to music/fpp-remote-buttons-$name." >&2    # stdout is the new record
            echo "$crc $size fpp-remote-buttons-$name"
        fi
    done < "$RECORD" > "$RECORD.new"
    mv "$RECORD.new" "$RECORD"
    rmdir "$OLD" 2>/dev/null || true      # only if nothing else is in it
fi
for src in "$HERE"/audio/*.mp3; do
    [ -f "$src" ] || continue
    name="fpp-remote-buttons-$(basename "$src")"
    dest="$MUSIC/$name"
    ours="$(awk -v n="$name" '$3 == n { print $1 " " $2 }' "$RECORD" 2>/dev/null || true)"
    now="$(cksum < "$dest" 2>/dev/null | awk '{ print $1 " " $2 }')"
    new="$(cksum < "$src" | awk '{ print $1 " " $2 }')"
    if [ "$now" = "$new" ]; then
        : # already there
    elif [ ! -e "$dest" ] || { [ -n "$ours" ] && [ "$now" = "$ours" ]; }; then
        [ -d "$MUSIC" ] || install -d -m 0755 -o fpp -g fpp "$MUSIC"     # always there on FPP
        install -m 0644 -o fpp -g fpp "$src" "$dest"
        log "Added the sample clip music/$name."
    else
        log "Kept your own music/$name."
        continue
    fi
    { awk -v n="$name" '$3 != n' "$RECORD" 2>/dev/null || true; echo "$new $name"; } > "$RECORD.new"
    mv "$RECORD.new" "$RECORD"
done
if [ -f "$RECORD" ]; then chown fpp:fpp "$RECORD"; fi
# Buttons that used the old clip names or pause playlist names: point them at the new ones (as fpp).
if [ -f "$DATA/settings.json" ]; then
    if [ "$(id -u)" = 0 ]; then run_as_fpp=(setpriv --reuid=fpp --regid=fpp --init-groups --); else run_as_fpp=(); fi
    (cd "$HERE" && "${run_as_fpp[@]}" python3 -m remote_buttons.migrate "$DATA/settings.json" "$MUSIC") \
        | while read -r line; do log "$line"; done || true
fi

for unit in fpp-remote-buttons.service fpp-remote-buttons-apply.service fpp-remote-buttons-apply.path \
            fpp-remote-buttons-apply.timer fpp-remote-buttons-cloudflared.service fpp-remote-buttons-pf.service fpp-remote-buttons-pf.timer \
            fpp-remote-buttons-updates.service fpp-remote-buttons-updates.timer; do
    sed -e "s|@PLUGINDIR@|${HERE}|g" -e "s|@MEDIADIR@|${MEDIADIR}|g" \
        -e "s|@LOGDIR@|${LOGDIR}|g" -e "s|@FPPDIR@|${FPPDIR}|g" \
        "$HERE/systemd/${unit}.in" > "${UNITDIR}/${unit}"
    chmod 0644 "${UNITDIR}/${unit}"
done
systemctl daemon-reload
# A player whose watcher already failed (systemd's start limit, before it was turned off) recovers here.
systemctl reset-failed fpp-remote-buttons-apply.service fpp-remote-buttons-apply.path 2>/dev/null || true
systemctl enable --now fpp-remote-buttons-apply.path
systemctl enable fpp-remote-buttons-apply.service 2>/dev/null   # also once at boot
systemctl enable --now fpp-remote-buttons-apply.timer 2>/dev/null || true   # the backstop
# Port forwarding's port became the owner's choice, and new setups get a random one. A setup from
# before keeps the 8443 it always used, so people's links don't change.
CONF="${MEDIADIR}/config/plugin.${REPO}"
if [ -s "$DATA/portforward/dns.json" ] && ! grep -q '^RemoteButtonsPFPort *=' "$CONF" 2>/dev/null; then
    printf 'RemoteButtonsPFPort = "8443"\n' >> "$CONF"
    log "Port forwarding keeps port 8443 (it can now be changed on the Remote access tab)."
fi
# Install became once per click: older versions saved "1". Count that click as done, so an update
# doesn't reinstall a Tailscale or cloudflared the owner has since removed.
for pair in tailscale:RemoteButtonsTailscaleInstall cloudflare:RemoteButtonsCloudflareInstall; do
    d="$DATA/${pair%%:*}"; v="$(sed -n "s/^${pair#*:} *= *\"\{0,1\}\([0-9]*\)\"\{0,1\}.*/\1/p" "${MEDIADIR}/config/plugin.${REPO}" 2>/dev/null | tail -n 1)"
    if [ -n "$v" ] && [ -d "$d" ] && [ ! -e "$d/install.done" ]; then
        printf '%s\n' "$v" > "$d/install.done"; chown -h fpp:fpp "$d/install.done" 2>/dev/null || true
    fi
done
rm -f "$DATA/cloudflare/tunnel.log"    # older versions' tunnel log: its status now comes from cloudflared itself
# Tape stop was called "record stop" in early versions: its old scratch folder (two WAV files).
if [ -d "$DATA/recordstop" ] && [ ! -L "$DATA/recordstop" ]; then rm -rf "$DATA/recordstop"; fi
# Since 2026-12 the button page and the tunnel start with fppd (WantedBy=fppd.service), not at boot
# by themselves: move an older install's links.
for unit in fpp-remote-buttons.service fpp-remote-buttons-cloudflared.service; do
    if systemctl is-enabled --quiet "$unit" 2>/dev/null; then systemctl reenable "$unit" 2>/dev/null; fi
done

# The banner's file lives in memory, in a folder of fpp's that systemd makes again at every boot.
TMPFILES="${REMOTE_BUTTONS_TMPFILES_DIR:-/etc/tmpfiles.d}"
RUN_DIR="${REMOTE_BUTTONS_RUN_DIR:-/run/fpp-remote-buttons}"
if mkdir -p "$TMPFILES" && printf 'd %s 0755 fpp fpp -\n' "$RUN_DIR" > "$TMPFILES/fpp-remote-buttons.conf"; then
    chmod 0644 "$TMPFILES/fpp-remote-buttons.conf"
    systemd-tmpfiles --create "$TMPFILES/fpp-remote-buttons.conf" 2>/dev/null \
        || { mkdir -p "$RUN_DIR" && chown fpp:fpp "$RUN_DIR" && chmod 0755 "$RUN_DIR"; } || true
fi
rm -f "$DATA/banner.txt" "$DATA/banner.txt.tmp"      # where older versions kept it, on the SD card

# The banner relay (banner/RemoteButtonsBanner.cpp): a small library fppd loads, so the plugin can show
# its messages in FPP's banner. Built here, as fpp, against the FPP on this player (FPP rebuilds it when
# FPP itself is updated). Optional: if it can't be built, the plugin works the same without banners,
# and callbacks.sh doesn't ask fppd to load it.
SRC="${SRCDIR:-${FPPDIR}/src}"
if [ -f "$SRC/makefiles/common/setup.mk" ] && command -v make >/dev/null; then
    if [ "$(id -u)" = 0 ]; then as_fpp=(setpriv --reuid=fpp --regid=fpp --init-groups --); else as_fpp=(); fi
    rm -f "$HERE/libfpp-remote-buttons.so"
    if out="$(cd "$HERE" && "${as_fpp[@]}" make -s "SRCDIR=$SRC" 2>&1)"; then
        log "Built the banner relay."
    else
        rm -f "$HERE/libfpp-remote-buttons.so"
        log "Couldn't build the banner relay, so FPP's banner won't show Remote Buttons messages: $(printf '%s' "$out" | tail -n 3 | tr '\n' ' ')"
    fi
fi

# Starts the button page again only if the owner had already turned it on (an update), so it runs
# the new code. On a fresh install the setting is off and nothing starts; after a Reinstall or an FPP
# OS upgrade (plugindata/.../restore-pending) it waits for the owner's "Turn back on" (apply.sh).
rm -f "$DATA/.applied"     # so apply.sh restarts a running button page with the new code
systemctl start fpp-remote-buttons-apply.service || log "Could not apply the on/off setting; see the log."
log "Installed."
