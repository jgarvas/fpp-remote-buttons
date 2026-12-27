#!/bin/sh
# Remote Buttons for FPP: tells fppd what this plugin offers when fppd starts. It answers "c++" (load
# the banner relay, libfpp-remote-buttons.so) only if that library was built: otherwise fppd would
# show its own "Could not load plugin" warning. The plugin works without it; only FPP's banner
# messages are missing.
case "$1" in
    -l|--list)
        [ -f "$(dirname "$0")/libfpp-remote-buttons.so" ] && echo "c++"
        exit 0
        ;;
esac
exit 0
