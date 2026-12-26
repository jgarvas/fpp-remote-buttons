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
MUSIC="${MEDIADIR}/music/RemoteButtons"
RECORD="$DATA/sample-audio.cksum"
for src in "$HERE"/audio/*.mp3; do
    [ -f "$src" ] || continue
    name="$(basename "$src")"
    dest="$MUSIC/$name"
    ours="$(awk -v n="$name" '$3 == n { print $1 " " $2 }' "$RECORD" 2>/dev/null || true)"
    now="$(cksum < "$dest" 2>/dev/null | awk '{ print $1 " " $2 }')"
    new="$(cksum < "$src" | awk '{ print $1 " " $2 }')"
    if [ "$now" = "$new" ]; then
        : # already there
    elif [ ! -e "$dest" ] || { [ -n "$ours" ] && [ "$now" = "$ours" ]; }; then
        install -d -m 0755 -o fpp -g fpp "$MUSIC"
        install -m 0644 -o fpp -g fpp "$src" "$dest"
        log "Added the sample clip music/RemoteButtons/$name."
    else
        log "Kept your own music/RemoteButtons/$name."
        continue
    fi
    { awk -v n="$name" '$3 != n' "$RECORD" 2>/dev/null || true; echo "$new $name"; } > "$RECORD.new"
    mv "$RECORD.new" "$RECORD"
done
if [ -f "$RECORD" ]; then chown fpp:fpp "$RECORD"; fi

for unit in fpp-remote-buttons.service fpp-remote-buttons-apply.service fpp-remote-buttons-apply.path \
            fpp-remote-buttons-cloudflared.service fpp-remote-buttons-pf.service fpp-remote-buttons-pf.timer; do
    sed -e "s|@PLUGINDIR@|${HERE}|g" -e "s|@MEDIADIR@|${MEDIADIR}|g" \
        -e "s|@LOGDIR@|${LOGDIR}|g" -e "s|@FPPDIR@|${FPPDIR}|g" \
        "$HERE/systemd/${unit}.in" > "${UNITDIR}/${unit}"
    chmod 0644 "${UNITDIR}/${unit}"
done
systemctl daemon-reload
systemctl enable --now fpp-remote-buttons-apply.path
systemctl enable fpp-remote-buttons-apply.service 2>/dev/null   # also once at boot
rm -f "$DATA/cloudflare/tunnel.log"    # older versions' tunnel log: its status now comes from cloudflared itself
# Since 2026-12 the button page and the tunnel start with fppd (WantedBy=fppd.service), not at boot
# by themselves: move an older install's links.
for unit in fpp-remote-buttons.service fpp-remote-buttons-cloudflared.service; do
    if systemctl is-enabled --quiet "$unit" 2>/dev/null; then systemctl reenable "$unit" 2>/dev/null; fi
done

# Starts the button page again only if the owner had already turned it on (an update), so it runs
# the new code. On a fresh install the setting is off and nothing starts; after a Reinstall or an FPP
# OS upgrade (plugindata/.../restore-pending) it waits for the owner's "Turn back on" (apply.sh).
rm -f "$DATA/.applied"     # so apply.sh restarts a running button page with the new code
systemctl start fpp-remote-buttons-apply.service || log "Could not apply the on/off setting; see the log."
log "Installed."
