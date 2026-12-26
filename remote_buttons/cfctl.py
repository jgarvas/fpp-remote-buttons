"""Cloudflare Tunnel, for the plugin's Remote access tab: reads state as the fpp user (no root needed).

    python3 -m remote_buttons.cfctl status <data dir> <button page port>   -> JSON for the page

The owner creates a tunnel in their Cloudflare dashboard and pastes its token; the plugin runs
cloudflared with it (fpp-remote-buttons-cloudflared.service, started by scripts/apply.sh as root).
The tunnel's routes ("public hostnames") live in the owner's Cloudflare account. cloudflared logs
them, as JSON, each time they change, so this module reads the public address from that log
instead of asking for it, and warns about any route that leads somewhere other than the button page.

This module never changes anything and never returns the token.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

UNIT = "fpp-remote-buttons-cloudflared.service"
INSTALL_JOB = "fpp-remote-buttons-cf-install.service"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
TOKEN = re.compile(r"eyJ[A-Za-z0-9+/_=-]{40,}")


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


def routes(config, port):
    """From one tunnel configuration: our public URL (or None) and every other published route."""
    url, others = None, []
    for rule in (config or {}).get("ingress") or []:
        service, host, path = rule.get("service", ""), rule.get("hostname") or "", rule.get("path") or ""
        if str(service).startswith("http_status:"):
            continue                                   # the catch-all "404" rule: publishes nothing
        if is_ours(service, port) and host and not path and url is None:
            url = f"https://{host}/"
        else:
            others.append({"hostname": host or "(any)", "path": path, "service": str(service)})
    return url, others


def parse_log(text):
    """cloudflared's JSON log (one object a line) -> connections, the last configuration, last error."""
    connected, config, error = 0, None, None
    for line in text.splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            if line.strip():
                error = line.strip()[-300:]     # e.g. a fatal message printed before logging starts
            continue
        if not isinstance(entry, dict):
            continue
        msg, level = entry.get("message", ""), entry.get("level", "")
        if msg == "Registered tunnel connection":
            connected += 1
            error = None
        elif msg in ("Unregistered tunnel connection", "Connection terminated") and connected:
            connected -= 1
        elif msg == "Updated to new configuration":
            try:
                config = json.loads(entry.get("config") or "{}")
            except ValueError:
                pass
        elif level in ("error", "fatal"):
            error = (msg + (": " + entry["error"] if entry.get("error") else ""))[-300:]
    return max(connected, 0), config, error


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
        "version": None, "stop_error": read(cf_dir / "stop.err", 400).strip() or None,
        "token": {"saved": tid is not None, "tunnel": tid},
        "running": False, "connections": 0, "error": None,
        "url": None, "others": [], "configured": False, "on": False,
    }
    if not result["installed"]:
        return result
    result["version"] = version(cf_dir / "version.json" if cf_dir.is_dir() else None)
    result["running"] = job_active(UNIT)
    if not result["running"]:
        return result
    connected, config, error = parse_log(read(cf_dir / "tunnel.log", 200000))
    url, others = routes(config, port)
    result.update(connections=connected, error=error if not connected else None,
                  configured=config is not None, url=url, others=others,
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
