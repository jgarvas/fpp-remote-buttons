"""Cloudflare Tunnel, for the plugin's Remote access tab: reads state as the fpp user (no root needed).

    python3 -m remote_buttons.cfctl status <data dir> <button page port>   -> JSON for the page

The owner creates a tunnel in their Cloudflare dashboard and pastes its token; the plugin runs
cloudflared with it (fpp-remote-buttons-cloudflared.service, started by scripts/apply.sh as root).
The tunnel's routes ("public hostnames") live in the owner's Cloudflare account. cloudflared reports
its connections and its current routes on a local address only this player can reach (--metrics,
below), so this module reads the public address from there, and reports any route that leads
somewhere other than the button page. The button page's safety switch (breaker.py) reads the same,
every 30 seconds, and stops the tunnel if it publishes anything else.

This module never changes anything and never returns the token.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import time
import sys
from pathlib import Path

from remote_buttons import updates

UNIT = "fpp-remote-buttons-cloudflared.service"
INSTALL_JOB = "fpp-remote-buttons-cf-install.service"
TOKEN = re.compile(r"eyJ[A-Za-z0-9+/_=-]{40,}")
# cloudflared's local status address (its --metrics flag in the unit): 127.0.0.1 only, outside the
# 20241-20245 range a cloudflared of the owner's own picks by default.
METRICS = os.environ.get("REMOTE_BUTTONS_CF_METRICS", "127.0.0.1:20249")


def cloudflared_bin():
    exe = os.environ.get("REMOTE_BUTTONS_CLOUDFLARED")      # tests point this at a fake
    if exe:
        return exe if os.access(exe, os.X_OK) else None
    return shutil.which("cloudflared")


def read(path, limit=4000):
    try:
        return Path(path).read_text(errors="replace")[-limit:]
    except OSError:
        return ""


def job_active(name):
    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", name], timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def version(cache=None):
    """cloudflared's version. Asking it takes ~0.65 s on a Pi, so the answer is kept in cache (a
    file) until the program file itself changes (an update replaces it)."""
    exe = cloudflared_bin()
    if not exe:
        return None
    try:
        st = os.stat(exe)
        key = f"{os.path.realpath(exe)}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        key = None
    if cache and key:
        try:
            kept = json.loads(Path(cache).read_text())
            if kept.get("key") == key:
                return kept.get("version")
        except (OSError, ValueError, AttributeError):
            pass
    try:
        out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"version (\S+)", out)
    found = m.group(1) if m else None
    if cache and key and found:
        try:
            tmp = Path(f"{cache}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"key": key, "version": found}))
            os.replace(tmp, cache)
        except OSError:
            pass
    return found


def is_ours(service, port):
    """True if a route's service is the button page, e.g. http://127.0.0.1:8098 or http://localhost:8098/."""
    m = re.fullmatch(r"https?://(\[::1\]|127\.0\.0\.1|localhost):(\d+)/?", str(service or "").strip())
    return bool(m) and int(m.group(2)) == int(port)


def scan(config, port):
    """From one tunnel configuration: our public URL (or None), every route that leads somewhere
    else, and the other routes that lead only to the button page (a second name, or part of it by
    path: harmless, shown on the tab). The first name without a path builds the links."""
    url, others, also = None, [], []
    for rule in (config or {}).get("ingress") or []:
        service, host, path = rule.get("service", ""), rule.get("hostname") or "", rule.get("path") or ""
        if str(service).startswith("http_status:"):
            continue                                   # the catch-all "404" rule: publishes nothing
        if is_ours(service, port) and host:
            if not path and url is None:
                url = f"https://{host}/"
            else:
                also.append(host + (f" {path}" if path else ""))
        else:
            others.append({"hostname": host or "(any)", "path": path, "service": str(service)})
    return url, others, also


def routes(config, port):
    """Our public URL (or None) and every route that leads anywhere but the button page."""
    url, others, _ = scan(config, port)
    return url, others


def metrics(path):
    """One JSON answer from cloudflared's local status address, or None (not running, not ready)."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{METRICS}{path}", timeout=3) as r:
            return json.loads(r.read(500000))
    except Exception:
        return None


def live():
    """(connections, configuration) from the running tunnel: its /ready and /config answers."""
    ready = metrics("/ready") or {}
    conf = metrics("/config")
    if isinstance(conf, dict) and isinstance(conf.get("config"), dict):
        conf = conf["config"]                  # {"version": n, "config": {"ingress": [...], ...}}
    try:
        connections = int(ready.get("readyConnections") or 0) if isinstance(ready, dict) else 0
    except (TypeError, ValueError):
        connections = 0
    return connections, (conf if isinstance(conf, dict) else None)


def published(config, port):
    """Our public URL (or None) and everything else the tunnel publishes. Private network routes
    (WARP) aren't in the tunnel's configuration on the player since cloudflared 2023.9, so they can't
    be seen here: the tunnel is blocked from the home network instead (home_blocked)."""
    return routes(config, port)


def home_blocked():
    """True if the tunnel runs with the home network block (scripts/apply.sh writes it)."""
    unitdir = os.environ.get("REMOTE_BUTTONS_UNITDIR", "/etc/systemd/system")
    return (Path(unitdir) / f"{UNIT}.d" / "home-network-block.conf").is_file()


def last_problem():
    """cloudflared's last warning or error, from the system journal (fpp may read it: group adm)."""
    try:
        out = subprocess.run(["journalctl", "-u", UNIT, "-n", "30", "-o", "cat", "-p", "warning", "--no-pager"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = [line.strip() for line in out.splitlines() if line.strip() and not line.startswith("-- ")]
    return lines[-1][-300:] if lines else None


def new_warnings(data_dir, limit=20):
    """cloudflared's warnings and errors since the last call, from the system journal, so they can be
    copied to the plugin's log (FPP's Support Zip has that, not the journal). The place reached is
    kept in <data>/cloudflare/journal.cursor; the first call only notes where the journal ends (or,
    with nothing in it yet, the time: FPP keeps the journal in memory, so it's empty after a boot). At most
    `limit` lines, so a tunnel that keeps failing can't flood the log; the rest are counted."""
    cursor_file = Path(data_dir) / "cloudflare" / "journal.cursor"
    try:
        cursor = cursor_file.read_text().strip()
    except OSError:
        cursor = ""
    args = ["journalctl", "-u", UNIT, "-o", "json", "--no-pager"]
    if cursor.startswith("since:"):
        args += ["--since", "@" + cursor[6:]]
    elif cursor:
        args += ["--after-cursor", cursor]
    else:
        args += ["-n", "1"]
    started = int(time.time())
    try:
        out = subprocess.run(args, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    found, last = [], None
    for line in out.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        last = entry.get("__CURSOR") or last
        msg = entry.get("MESSAGE")
        if cursor and isinstance(msg, str) and msg.strip() and str(entry.get("PRIORITY", "6")) in "01234":
            found.append(msg.strip()[:300])
    keep = last or (cursor or f"since:{started}")
    if keep != cursor:
        try:
            cursor_file.parent.mkdir(parents=True, exist_ok=True)
            cursor_file.write_text(keep + "\n")
        except OSError:
            pass
    if len(found) > limit:
        found = found[:limit] + [f"(and {len(found) - limit} more; see: journalctl -u {UNIT})"]
    return found


def decode_token(raw):
    """A tunnel token is base64 JSON: {"a": account, "t": tunnel id, "s": secret}. None if it isn't."""
    for decode in (base64.b64decode, base64.urlsafe_b64decode):
        try:
            info = json.loads(decode(raw + "=" * (-len(raw) % 4)))
        except (ValueError, TypeError):
            continue
        if isinstance(info, dict) and all(isinstance(info.get(k), str) and info[k] for k in "ats"):
            return info
    return None


def tunnel_id(data_dir):
    """The saved token's tunnel id, for display. The token itself never leaves its file."""
    m = TOKEN.search(read(Path(data_dir) / "cloudflare" / "token.env", 2000))
    info = decode_token(m.group(0)) if m else None
    return info["t"] if info else None


def status(data_dir, port):
    """Everything the Cloudflare card shows. Never includes the token."""
    cf_dir = Path(data_dir) / "cloudflare"
    tid = tunnel_id(data_dir)
    result = {
        "installed": bool(cloudflared_bin()),
        "installed_by_plugin": (cf_dir / "installed-by-plugin").exists(),
        "installing": job_active(INSTALL_JOB),
        "install_output": read(cf_dir / "install.out", 1500),
        "updating": job_active("fpp-remote-buttons-cloudflared-update.service"),
        "update_output": read(cf_dir / "update.out", 1500),
        **updates.status(data_dir, "cloudflared"),   # the daily check: newest version, who installed it
        "version": None, "stop_error": read(cf_dir / "stop.err", 400).strip() or None,
        "token": {"saved": tid is not None, "tunnel": tid},
        "running": False, "connections": 0, "error": None,
        "url": None, "others": [], "also": [], "configured": False, "on": False,
        "home_blocked": home_blocked(),
    }
    if not result["installed"]:
        return result
    result["version"] = version(cf_dir / "version.json" if cf_dir.is_dir() else None)
    result["running"] = job_active(UNIT)
    if not result["running"]:
        return result
    connected, config = live()
    url, others = published(config, port)
    result.update(connections=connected, error=last_problem() if not connected else None,
                  configured=config is not None, url=url, others=others, also=scan(config, port)[2],
                  on=bool(connected and url))
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["status"] and len(argv) == 3:
        print(json.dumps(status(argv[1], int(argv[2]))))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
