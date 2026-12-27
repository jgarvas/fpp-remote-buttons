#!/bin/bash
# Remote Buttons: runs as root each time fppd stops (FPP plugin guidelines 2.5: fast, nothing waits).
# Asks apply.sh to look again now, without waiting for it: with FPP stopped it leaves the button page,
# the tunnel and Funnel off, and disconnects a Tailscale used only for Remote Buttons. Otherwise a stop
# is noticed by systemd (the page and tunnel stop with fppd) and by the 15-minute backstop timer.
systemctl start --no-block fpp-remote-buttons-apply.service 2>/dev/null
exit 0
