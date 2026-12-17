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
touch "$PLUGIN_LOG" && chown fpp:fpp "$PLUGIN_LOG" && chmod 0664 "$PLUGIN_LOG"

# FPP 10 installs the packages declared in pluginInfo.json before running this. Only check.
if ! python3 -c 'import flask, waitress, requests, qrcode' 2>/dev/null; then
    log "Missing Python packages (python3-flask, python3-waitress, python3-requests, python3-qrcode)."
    log "They are installed by FPP 10's Plugin Manager; this plugin needs FPP 10 or later."
    exit 1
fi

# Settings, secrets and the press log live outside the plugin folder, private to fpp.
install -d -m 0700 -o fpp -g fpp "$DATA"
if [ ! -f "$DATA/settings.json" ]; then
    install -m 0600 -o fpp -g fpp "$HERE/sample-settings.json" "$DATA/settings.json"
    log "Created sample settings."
fi
if [ ! -f "$DATA/secrets.json" ]; then
    printf '{}\n' > "$DATA/secrets.json"
    chown fpp:fpp "$DATA/secrets.json"
    chmod 0600 "$DATA/secrets.json"
fi

for unit in fpp-remote-buttons.service fpp-remote-buttons-apply.service fpp-remote-buttons-apply.path; do
    sed -e "s|@PLUGINDIR@|${HERE}|g" -e "s|@MEDIADIR@|${MEDIADIR}|g" \
        -e "s|@LOGDIR@|${LOGDIR}|g" -e "s|@FPPDIR@|${FPPDIR}|g" \
        "$HERE/systemd/${unit}.in" > "${UNITDIR}/${unit}"
    chmod 0644 "${UNITDIR}/${unit}"
done
systemctl daemon-reload
systemctl enable --now fpp-remote-buttons-apply.path

# Starts the button page again only if the owner had already turned it on (an update or a
# Reinstall), so it runs the new code. On a fresh install the setting is off and nothing starts.
rm -f "$DATA/.applied"     # so apply.sh restarts a running button page with the new code
systemctl start fpp-remote-buttons-apply.service || log "Could not apply the on/off setting; see the log."
log "Installed."
