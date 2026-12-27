"""Newer Tailscale or cloudflared: a check once a day, only for the one the owner uses.

Review item 19: both programs face the internet, so the owner should know when a newer version is
out. fpp-remote-buttons-updates.timer runs this (as fpp) once a day while Tailscale Funnel or
Cloudflare Tunnel is the chosen way in. It checks only that program, and only if it's on this
player, however it got there (the plugin's install, the owner's, another plugin's):

  - Tailscale: pkgs.tailscale.com/stable/?mode=json (a few KB), the version its package source serves;
  - cloudflared: pkg.cloudflare.com's package index for this player's architecture (about 550 bytes).

Nothing is sent but the request itself. The answer goes in <data>/tailscale/latest.json or
<data>/cloudflare/latest.json, then the banner is rewritten (remote_buttons/banner.py) and the
Remote access tab shows it, with an Update button: scripts/pkg-update.sh does the update, only when
the owner clicks.

    python3 -m remote_buttons.updates check <data dir>
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

TAILSCALE_URL = "https://pkgs.tailscale.com/stable/?mode=json"
CLOUDFLARED_URL = "https://pkg.cloudflare.com/cloudflared/dists/any/main/binary-{arch}/Packages"
SOURCES = {"tailscale": r"pkgs\.tailscale\.com", "cloudflared": r"pkg\.cloudflare\.com"}
DIRS = {"tailscale": "tailscale", "cloudflared": "cloudflare"}
NAMES = {"tailscale": "Tailscale", "cloudflared": "cloudflared"}
WAY_IN = {"tailscale": "tailscale", "cloudflare": "cloudflared"}
MAX_BYTES = 200_000


def conf(media):
    """The plugin's FPP settings (`key = "value"` lines), as a dict."""
    out = {}
    try:
        text = (Path(media) / "config" / "plugin.fpp-remote-buttons").read_text(errors="replace")
    except OSError:
        return out
    for line in text.splitlines():
        m = re.match(r'\s*([A-Za-z0-9_]+)\s*=\s*"?([^"]*)"?\s*$', line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def access(c):
    """The chosen way in, as scripts/apply.sh reads it (with the settings older versions saved)."""
    a = c.get("RemoteButtonsAccess", "")
    if not a:
        a = "cloudflare" if c.get("RemoteButtonsCloudflare") == "1" else "tailscale" if c.get("RemoteButtonsFunnel") == "1" else ""
    return a


def binary(pkg):
    exe = os.environ.get("REMOTE_BUTTONS_" + pkg.upper())      # tests point this at a fake
    if exe:
        return exe if os.access(exe, os.X_OK) else None
    return shutil.which(pkg)


def installed_version(pkg):
    """The version of the program on this player, or None."""
    exe = binary(pkg)
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "version" if pkg == "tailscale" else "--version"],
                             capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"(\d+(?:\.\d+)+)", out.splitlines()[0] if out.strip() else "")
    return m.group(1) if m else None


def known(pkg, data, what, ask):
    """A fact about the installed program (its version, whether dpkg has it), asked only when the
    program file has changed since it was last asked (kept in <data>/<dir>/installed.json): an
    update or reinstall by any means replaces the file. Asking costs 0.15 s or more on a
    BeagleBone Black, and the Remote access tab reads these every few seconds while busy."""
    exe = binary(pkg)
    if not exe:
        return None
    try:
        st = os.stat(exe)
        key = f"{os.path.realpath(exe)}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return ask(pkg)
    cache = Path(data) / DIRS[pkg] / "installed.json"
    try:
        kept = json.loads(cache.read_text())
        kept = kept if isinstance(kept, dict) and kept.get("key") == key else {"key": key}
    except (OSError, ValueError):
        kept = {"key": key}
    if what in kept:
        return kept[what]
    kept[what] = ask(pkg)
    try:
        save(cache, kept)
    except OSError:
        pass
    return kept[what]


def live_version(pkg, data):
    """The installed version now (see known())."""
    return known(pkg, data, "version", installed_version)


def parse(version):
    """'1.106.6' or '2026.12.2' as numbers, for comparing; () if it isn't one."""
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(version or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(latest, installed):
    a, b = parse(latest), parse(installed)
    return bool(a and b and a > b)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "fpp-remote-buttons"})
    with urllib.request.urlopen(req, timeout=20) as r:      # nosec: fixed https addresses
        return r.read(MAX_BYTES).decode("utf-8", "replace")


def arch():
    try:
        return subprocess.run(["dpkg", "--print-architecture"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except (OSError, subprocess.TimeoutExpired):
        return None


def latest_version(pkg, get=fetch):
    """The newest version its vendor's package source serves. Raises on any failure."""
    if pkg == "tailscale":
        answer = json.loads(get(TAILSCALE_URL))
        v = answer.get("Version") or answer.get("TarballsVersion")
    else:
        a = arch()
        if not a or not re.fullmatch(r"[a-z0-9]+", a):
            raise ValueError("couldn't tell this player's architecture")
        found = re.findall(r"(?m)^Version:\s*(\S+)", get(CLOUDFLARED_URL.format(arch=a)))
        v = max(found, key=parse) if found else None
    if not parse(v):
        raise ValueError("the answer had no version in it")
    return str(v)


def how_installed(pkg, data, sources_dir="/etc/apt"):
    """Who installed it and whether the Update button can update it:
      plugin  - the plugin installed it (from the vendor's package source);
      apt     - something else did, from the vendor's package source: apt can update it;
      other   - something else did, another way (a copied program, no package source): it can't be
                updated from here.
    """
    if (Path(data) / DIRS[pkg] / "installed-by-plugin").exists():
        return "plugin"
    if not binary(pkg):
        return "other"                       # not on this player: nothing to update, and no dpkg to ask
    managed = known(pkg, data, "dpkg", dpkg_installed)
    return "apt" if managed and vendor_source(pkg, sources_dir) else "other"


def dpkg_installed(pkg):
    if os.environ.get("REMOTE_BUTTONS_DPKG_INSTALLED") is not None:      # tests
        return pkg in os.environ["REMOTE_BUTTONS_DPKG_INSTALLED"].split(",")
    try:
        out = subprocess.run(["dpkg-query", "-W", "-f=${Status}", pkg], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return out.returncode == 0 and out.stdout.strip().endswith("installed")


def vendor_source(pkg, sources_dir="/etc/apt"):
    """The package source file that serves it, or None."""
    d = Path(os.environ.get("REMOTE_BUTTONS_APT_DIR", sources_dir))
    files = sorted((d / "sources.list.d").glob("*.list")) + sorted((d / "sources.list.d").glob("*.sources")) + [d / "sources.list"]
    for f in files:
        try:
            text = f.read_text(errors="replace")
        except OSError:
            continue
        if any(re.search(SOURCES[pkg], line) for line in text.splitlines() if not line.lstrip().startswith("#")):
            return str(f)
    return None


def connected():
    """True when this player's Tailscale is connected to its tailnet."""
    exe = binary("tailscale")
    if not exe:
        return False
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=20).stdout
        return json.loads(out).get("BackendState") == "Running"
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
        return False


def in_use(data, media):
    """The program to check: the one the chosen way in uses, if it's on this player and running (the
    privacy notice says "while it's your way in and running"): cloudflared while Remote Buttons is on,
    Tailscale while it's connected, even with Remote Buttons off. Never while waiting for Turn back on."""
    c = conf(media)
    if (Path(data) / "restore-pending").exists():
        return None
    pkg = WAY_IN.get(access(c))
    if not pkg or not binary(pkg):
        return None
    if pkg == "cloudflared":
        return pkg if c.get("RemoteButtonsEnabled") == "1" else None
    return pkg if connected() else None


def check(data, media=None, get=fetch, now=None):
    """Checks the program in use, saves the answer, and rewrites the banner. Returns the answer."""
    data = Path(data)
    media = Path(media) if media else data.parent.parent
    pkg = in_use(data, media)
    result = None
    if pkg:
        result = {"package": pkg, "checked": int(now or time.time()), "installed": live_version(pkg, data),
                  "latest": None, "error": None}
        try:
            result["latest"] = latest_version(pkg, get)
        except Exception as e:      # noqa: BLE001 - any failure is reported on the page, never raised
            result["error"] = f"Couldn't check for a newer {NAMES[pkg]}: {str(e)[:200] or type(e).__name__}"
        save(data / DIRS[pkg] / "latest.json", result)
    refresh_banner(data, media)
    return result


def saved(data, pkg):
    """The last answer for pkg, or None."""
    try:
        r = json.loads((Path(data) / DIRS[pkg] / "latest.json").read_text())
        return r if isinstance(r, dict) else None
    except (OSError, ValueError):
        return None


def notice(data, access_now):
    """The banner line for a newer version of the program the chosen way in uses, or None. Compared
    with the version installed now, so an update made outside the plugin counts straight away."""
    pkg = WAY_IN.get(access_now)
    r = saved(data, pkg) if pkg else None
    have = live_version(pkg, data) if r else None
    if not r or not newer(r.get("latest"), have):
        return None
    return (f"A newer {NAMES[pkg]} is available ({r['latest']}; this player has {have}). It connects to "
            f"the internet, so update it on Remote Buttons' Remote access tab.")


def status(data, pkg):
    """What the Remote access tab shows about updates for pkg. If the program changed since the last
    check (updated or reinstalled some other way), the saved answer and FPP's banner follow now."""
    r = saved(data, pkg) or {}
    have = live_version(pkg, data) if r else None
    if r and have and have != r.get("installed"):
        r["installed"] = have
        try:
            save(Path(data) / DIRS[pkg] / "latest.json", r)
            refresh_banner(Path(data), Path(data).parent.parent)
        except OSError:
            pass
    return {"latest": r.get("latest"), "latest_checked": r.get("checked"), "latest_error": r.get("error"),
            "newer": newer(r.get("latest"), have), "how_installed": how_installed(pkg, data)}


def save(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj))
    os.replace(tmp, path)


def refresh_banner(data, media):
    from remote_buttons import banner
    c = conf(media)
    enabled = c.get("RemoteButtonsEnabled", "0") == "1"
    banner.write(data, banner.messages(data, access(c), enabled))


def main(argv):
    if len(argv) == 3 and argv[1] == "check":
        r = check(argv[2])
        if r is None:
            print("Neither Tailscale nor cloudflared is in use here: nothing to check.")
        elif r["error"]:
            print(r["error"])
            return 1
        else:
            print(f"{NAMES[r['package']]}: installed {r['installed'] or 'unknown'}, newest {r['latest']}.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
