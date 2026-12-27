"""Tailscale, for the plugin's Remote access tab: reads state as the fpp user (no root needed).

    python3 -m remote_buttons.tsctl status <data dir> <button page port>   -> JSON for the page
    python3 -m remote_buttons.tsctl funnel-port <button page port>          -> HTTPS port to use
    python3 -m remote_buttons.tsctl ours <button page port>                 -> our Funnel's HTTPS port(s)
    python3 -m remote_buttons.tsctl sharing <data dir> <button page port>   -> why it isn't ours alone
        (exit 0: only the plugin uses it; 1: shared, reason printed; 3: can't tell, reason printed)

Changes (install, log in, Funnel on/off) are made by scripts/apply.sh as root. This module never
changes anything, and it only ever calls the plugin's own Funnel entry "ours": the one whose "/"
forwards to the button page. Anything else in someone's Tailscale setup is theirs.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from remote_buttons import updates

FUNNEL_PORTS = (443, 8443, 10000)      # the only HTTPS ports Funnel offers
LINK = re.compile(r"https://login\.tailscale\.com/\S+")


def tailscale_bin():
    exe = os.environ.get("REMOTE_BUTTONS_TAILSCALE")      # tests point this at a fake
    if exe:
        return exe if os.access(exe, os.X_OK) else None
    return shutil.which("tailscale")


def run_json(*args):
    exe = tailscale_bin()
    if not exe:
        return None
    try:
        out = subprocess.run([exe, *args], capture_output=True, text=True, timeout=10)
        return json.loads(out.stdout) if out.returncode == 0 and out.stdout.strip() else None
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None


def target(port):
    return f"http://127.0.0.1:{int(port)}"


def ours(serve, port):
    """HTTPS ports whose "/" forwards to the button page."""
    found = []
    for hostport, web in ((serve or {}).get("Web") or {}).items():
        handler = (web.get("Handlers") or {}).get("/") or {}
        if handler.get("Proxy", "").rstrip("/") == target(port):
            found.append(int(hostport.rsplit(":", 1)[1]))
    return sorted(found)


def others(serve, port):
    """HTTPS/TCP ports in Tailscale's serve and Funnel setup that aren't the plugin's own entry."""
    mine = set(ours(serve, port))
    return sorted(int(p) for p in ((serve or {}).get("TCP") or {}) if int(p) not in mine)


def sharing(data_dir, port):
    """(shared, reason). shared is True, False, or None when it can't tell. Something else uses this
    player's Tailscale if the Tailscale plugin is installed, if the owner (or another plugin)
    installed it, or if its serve/Funnel setup has entries that aren't the button page's."""
    data_dir = Path(data_dir)
    if (data_dir.parent.parent / "plugins" / "fpp-tailscale").is_dir():
        return True, "the Tailscale plugin (fpp-tailscale) uses it too"
    if not (data_dir / "tailscale" / "installed-by-plugin").exists():
        return True, "it wasn't installed by Remote Buttons"
    serve = run_json("serve", "status", "--json")
    if serve is None:
        return None, "Tailscale didn't say what else it publishes"
    if others(serve, port):
        return True, "it also publishes something else (port " + ", ".join(map(str, others(serve, port))) + ")"
    return False, ""


def funnel_port(serve, port):
    """Our existing port, else the first Funnel port nothing else uses; None if all are taken."""
    mine = ours(serve, port)
    if mine:
        return mine[0]
    used = {int(p) for p in ((serve or {}).get("TCP") or {})}
    return next((p for p in FUNNEL_PORTS if p not in used), None)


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


def logs_off(defaults="/etc/default/tailscaled"):
    """True when tailscaled runs with --no-logs-no-support (no log upload to Tailscale)."""
    try:
        return "--no-logs-no-support" in Path(defaults).read_text()
    except OSError:
        return False


def status(data_dir, port):
    """Everything the Remote access tab shows. Never includes keys or tokens."""
    ts_dir = Path(data_dir) / "tailscale"
    result = {
        "installed": bool(tailscale_bin()),
        "installed_by_plugin": (ts_dir / "installed-by-plugin").exists(),
        "installing": job_active("fpp-remote-buttons-ts-install.service"),
        "install_output": read(ts_dir / "install.out", 1500),
        "updating": job_active("fpp-remote-buttons-tailscale-update.service"),
        "update_output": read(ts_dir / "update.out", 1500),
        **updates.status(data_dir, "tailscale"),     # the daily check: newest version, who installed it
        "state": None, "auth_url": None, "dns_name": None, "tailnet": None, "version": None,
        "account": None, "tags": [], "logs_off": logs_off(),
        "fpp_tailscale_plugin": (Path(data_dir).parent.parent / "plugins" / "fpp-tailscale").is_dir(),
        # Other Tailscale devices and FPP (apply.sh): block, allow, ask (owner's choice pending), unavailable.
        "firewall": read(ts_dir / "firewall.state", 40).strip() or None, "userspace": False,
        # A Tailscale the plugin installed: used only for Remote Buttons ("buttons", the default: apply.sh
        # disconnects it while it isn't needed, and says why in down-by-plugin) or also to reach this
        # player ("remote": always left connected).
        "use": "remote" if updates.conf(Path(data_dir).parent.parent).get("RemoteButtonsTailscaleUse") == "remote" else "buttons",
        "down_by_plugin": read(ts_dir / "down-by-plugin", 200).strip() or None,
        "funnel": {"on": False, "https_port": None, "url": None, "pending": False,
                   "enable_url": None, "output": "", "off_error": read(ts_dir / "funnel-off.err", 400).strip() or None},
    }
    try:
        breaker = json.loads((Path(data_dir) / "breaker.json").read_text())
    except (OSError, ValueError):
        breaker = {}
    result["safety"] = {k: breaker.get(k) for k in ("tripped", "since", "reason", "until", "manual")}
    if not result["installed"]:
        return result
    st = run_json("status", "--json") or {}
    me = st.get("Self") or {}
    result.update(state=st.get("BackendState"), auth_url=st.get("AuthURL") or None,
                  dns_name=(me.get("DNSName") or "").rstrip(".") or None,
                  tailnet=(st.get("CurrentTailnet") or {}).get("Name"), version=st.get("Version"),
                  tags=[t for t in me.get("Tags") or [] if isinstance(t, str)],
                  userspace=st.get("TUN") is False)
    # Who signed this player in, so the owner can tell it joined their own tailnet. A tagged
    # player belongs to no one ("tagged-devices"), which the page shows as tagged instead.
    if not result["tags"]:
        user = (st.get("User") or {}).get(str(me.get("UserID"))) or {}
        result["account"] = user.get("LoginName") or None
    if result["state"] != "Running":
        connecting = job_active("fpp-remote-buttons-ts-up.service")
        result["connecting"] = connecting
        if not result["auth_url"] and connecting:
            m = LINK.search(read(ts_dir / "up.out"))
            result["auth_url"] = m.group(0) if m else None
        return result
    serve = run_json("serve", "status", "--json") or {}
    allowed = serve.get("AllowFunnel") or {}
    f = result["funnel"]
    for p in ours(serve, port):
        if allowed.get(f"{result['dns_name']}:{p}"):
            f.update(on=True, https_port=p,
                     url=f"https://{result['dns_name']}" + ("" if p == 443 else f":{p}") + "/")
            break
    f["pending"] = not f["on"] and job_active("fpp-remote-buttons-ts-funnel.service")
    out = read(ts_dir / "funnel.out")
    f["output"] = out[-600:] if not f["on"] else ""
    m = LINK.search(out)
    f["enable_url"] = m.group(0) if (m and f["pending"]) else None
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["status"] and len(argv) == 3:
        print(json.dumps(status(argv[1], int(argv[2]))))
    elif argv[:1] == ["funnel-port"] and len(argv) == 2:
        p = funnel_port(run_json("serve", "status", "--json"), int(argv[1]))
        print(p if p else "")
    elif argv[:1] == ["ours"] and len(argv) == 2:
        print(" ".join(str(p) for p in ours(run_json("serve", "status", "--json"), int(argv[1]))))
    elif argv[:1] == ["sharing"] and len(argv) == 3:
        shared, reason = sharing(argv[1], int(argv[2]))
        print(reason)
        return {False: 0, True: 1, None: 3}[shared]
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
