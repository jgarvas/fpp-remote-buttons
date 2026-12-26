"""Everything the Remote access tab shows, in one Python process.

    python3 -m remote_buttons.remotestatus status <data dir> <button page port> <outside port for port forwarding>

Prints {"ts": ..., "cf": ..., "pf": ...}, each the module's own status (or null if it failed).
One process instead of three: on a single-core player (BeagleBone) each Python start costs about a
second, and the checks themselves take well under that (FPP plugin-list review, item 23).
"""
import json
import logging
import sys

from . import cfctl, pfctl, tsctl


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 4 or argv[0] != "status":
        print(__doc__, file=sys.stderr)
        return 2
    data, port, outside = argv[1:]
    out = {}
    for key, fn in (("ts", lambda: tsctl.status(data, int(port))),
                    ("cf", lambda: cfctl.status(data, int(port))),
                    ("pf", lambda: pfctl.status(data, outside))):
        try:
            out[key] = fn()
        except Exception as e:          # one failing check mustn't hide the other two
            logging.getLogger("remote-buttons").warning("remote status: %s check failed: %s", key, type(e).__name__)
            print(f"{key} check failed: {type(e).__name__}: {e}", file=sys.stderr)
            out[key] = None
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
