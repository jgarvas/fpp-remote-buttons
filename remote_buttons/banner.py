"""FPP's banner: what Remote Buttons shows across the top of FPP's pages.

scripts/apply.sh runs this (as fpp) every time it finishes, so the banner follows every change it
applies: a trip of the safety switch or the emergency button, one coming back by itself, Turn back on,
and a newer Tailscale or cloudflared (remote_buttons/updates.py, which also rewrites it after its check).
It writes /run/fpp-remote-buttons/banner.txt (in memory: fppd reads it on its main loop, never from
the SD card; scripts/fpp_install.sh makes the folder, for fpp), one message per line, and the banner relay that
fppd loads (banner/RemoteButtonsBanner.cpp) shows each line, with a button to the plugin's page.
An empty file means no banner. Writing it needs no network.

    python3 -m remote_buttons.banner <data dir> <way in> <enabled 0|1>
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

PUBLIC = ("tailscale", "cloudflare", "portforward")


def read(path, limit=400):
    try:
        return Path(path).read_text(errors="replace")[:limit].strip()
    except OSError:
        return ""


def messages(data, access, enabled):
    """The banner's lines, most important first."""
    data = Path(data)
    if (data / "restore-pending").exists():
        return ["Remote Buttons is off until you click Turn back on, after a Reinstall or an FPP OS upgrade. "
                "People's links don't work until then."]
    if not enabled:
        return []
    out = []
    try:
        state = json.loads((data / "breaker.json").read_text())
    except (OSError, ValueError):
        state = {}
    if state.get("tripped") and access in PUBLIC:
        if state.get("manual"):
            out.append("Remote Buttons: the button page was taken off the internet with the emergency button. "
                       "Links work only on your home network until you click Make public.")
        else:
            # FPP 10.0 puts banner text into its page unescaped, so the relay drops < > &: say them in words first.
            reason = str(state.get("reason") or "").replace("->", " to ").replace("&", " and ")
            reason = " ".join(reason.split())[:160].rstrip(".")
            until = state.get("until")
            then = (f"It comes back by itself at {datetime.fromtimestamp(until).strftime('%H:%M')}." if until
                    else "It stays off until you click Make public.")
            out.append("Remote Buttons: the safety switch took the button page off the internet"
                       + (f": {reason}" if reason else "") + f". {then}")
    if read(data / "cloudflare" / "stop.err") or read(data / "tailscale" / "funnel-off.err"):
        out.append("Remote Buttons couldn't take the button page off the internet, so it may still be public. "
                   "It's trying again every minute.")
    from remote_buttons import updates        # a newer Tailscale or cloudflared (checked once a day)
    line = updates.notice(data, access)
    if line:
        out.append(line)
    return out


def run_dir():
    return Path(os.environ.get("REMOTE_BUTTONS_RUN_DIR", "/run/fpp-remote-buttons"))   # tests point this elsewhere


def write(data, lines):
    """Replaces banner.txt in one step, so the relay never reads half a file. False if unchanged, or
    if the folder isn't there (no banner then, as without the relay)."""
    path = run_dir() / "banner.txt"
    text = "".join(line.replace("\n", " ") + "\n" for line in lines)
    if read(path, 4000) == text.strip() and path.exists():
        return False
    tmp = path.with_name(path.name + ".tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        return False
    return True


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    data, access, enabled = argv
    write(data, messages(data, access, enabled == "1"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
