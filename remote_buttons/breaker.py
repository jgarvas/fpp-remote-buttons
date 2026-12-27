"""The safety switch: takes the button page off the internet when it is flooded, so the show keeps
the player's CPU. Counts only requests that arrive from the internet: through Tailscale Funnel
(Tailscale marks them with a Tailscale-Funnel-Request header) or a Cloudflare tunnel (Cloudflare adds
a Cf-Ray header), or straight from a public address through a port forwarded on the router, so
people on the home network can't trip it by just using their links.

Every SAMPLE seconds it looks at two numbers:
  - internet requests a minute (measured over the last SAMPLE seconds), counting misses too;
  - CPU used by tailscaled or cloudflared (which carry every internet request) plus the button
    page, as a share of the whole player.
If either stays over its limit for long enough, it writes breaker.json with "tripped": true.
scripts/apply.sh (root, started by a path unit watching that file) then removes the plugin's
Funnel entry, stops the Cloudflare tunnel, or closes the forwarded port, without changing the
owner's "public" setting. After retry_minutes it clears the
trip and Funnel comes back; a second trip within TRIP_MEMORY stays off until the owner clicks
"Make public" (which resets this file).
"""
import ipaddress
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

log = logging.getLogger("remote-buttons")

DEFAULTS = {
    "max_requests_per_minute": 300, "requests_seconds": 60,
    "max_cpu_percent": 50, "cpu_seconds": 90,
    "retry_minutes": 30,
    "miss_limit": 20, "block_minutes": 15,
}
RANGES = {
    "max_requests_per_minute": (30, 100000), "requests_seconds": (10, 3600),
    "max_cpu_percent": (5, 100), "cpu_seconds": (10, 3600),
    "retry_minutes": (0, 1440),
    "miss_limit": (3, 10000), "block_minutes": (1, 1440),
}
SAMPLE = 10                 # seconds between checks
TRIP_MEMORY = 12 * 3600     # a second trip within this many seconds stays off
FUNNEL_HEADER = "Tailscale-Funnel-Request"
CLOUDFLARE_HEADER = "Cf-Ray"
TUNNEL_PROCESSES = ("tailscaled", "cloudflared")


def limits(cfg):
    """The owner's limits from settings["protect"], with defaults; raises ValueError if out of range."""
    given = cfg.get("protect") or {}
    if not isinstance(given, dict):
        raise ValueError("protect: expected a set of limits")
    unknown = set(given) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"protect: unknown settings {sorted(unknown)}")
    out = dict(DEFAULTS)
    for key, value in given.items():
        lo, hi = RANGES[key]
        if not isinstance(value, int) or isinstance(value, bool) or not lo <= value <= hi:
            raise ValueError(f"protect.{key} is a whole number from {lo} to {hi}")
        out[key] = value
    return out


def is_public(addr):
    """True for an internet address: a visitor through a forwarded port, not the home network."""
    try:
        ip = ipaddress.ip_address(str(addr or "").split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global


def _proc_cpu_seconds(pid):
    """CPU seconds (user + system) used so far by one process, from /proc; 0 if unknown."""
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return 0.0


def _tunnel_pids():
    pids = []
    try:
        for entry in os.scandir("/proc"):
            if entry.name.isdigit():
                try:
                    if Path(entry.path, "comm").read_text().strip() in TUNNEL_PROCESSES:
                        pids.append(entry.name)
                except OSError:
                    pass
    except OSError:
        pass
    return pids


def cpu_used():
    """CPU seconds so far for this process plus tailscaled and cloudflared."""
    t = os.times()
    return t.user + t.system + sum(_proc_cpu_seconds(p) for p in _tunnel_pids())


class Breaker:
    def __init__(self, data_dir, get_limits, alert=None, clock=time.time, cpu=cpu_used, cpus=None):
        self.path = Path(data_dir) / "breaker.json"
        self.get_limits, self.alert, self.clock, self.cpu = get_limits, alert, clock, cpu
        self.cpus = cpus or os.cpu_count() or 1
        self.lock = threading.Lock()
        self.hits = deque(maxlen=200000)        # times of recent internet requests
        self.over_requests = self.over_cpu = None
        self.last_cpu = self.last_time = None
        self.port = None                        # the button page's port, set by serve.py: turns on the tunnel check
        self.tunnel_seen = None                 # the tunnel's last state, logged when it changes
        self.data_dir = Path(data_dir)

    # Counting

    def hit(self, headers, remote_addr=None):
        if headers.get(FUNNEL_HEADER) or headers.get(CLOUDFLARE_HEADER) or is_public(remote_addr):
            with self.lock:
                self.hits.append(self.clock())

    def rate(self, now):
        """Internet requests a minute, measured over the last SAMPLE seconds. A short window, so a
        brief burst stops counting as soon as it ends and "held for N seconds" means sustained."""
        with self.lock:
            while self.hits and self.hits[0] <= now - SAMPLE:
                self.hits.popleft()
            return len(self.hits) * 60 // SAMPLE

    # State file (read by apply.sh and the settings page)

    def state(self):
        try:
            data = json.loads(self.path.read_text())
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write(self, data):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.chmod(tmp, 0o600)
        tmp.replace(self.path)

    # Checking

    def sample(self):
        """One check. Returns "tripped", "restored" or None."""
        now, lim = self.clock(), self.get_limits()
        state = self.state()
        if state.get("tripped"):
            until = state.get("until")
            if until and now >= until:
                self._write({**state, "tripped": False, "until": None, "restored": now})
                log.warning("safety switch: back on the internet after %d minutes", lim["retry_minutes"])
                if self.alert:
                    self.alert("Buttons back on the internet",
                               f"The safety switch turned the button page back on after {lim['retry_minutes']} minutes.",
                               False)
                self.over_requests = self.over_cpu = None
                self.last_cpu = None
                return "restored"
            return None

        rate = self.rate(now)
        cpu_now = self.cpu()
        percent = None
        if self.last_cpu is not None and now > self.last_time:
            percent = 100.0 * (cpu_now - self.last_cpu) / ((now - self.last_time) * self.cpus)
        self.last_cpu, self.last_time = cpu_now, now

        if rate > lim["max_requests_per_minute"]:
            self.over_requests = self.over_requests or now
        else:
            self.over_requests = None
        # CPU counts only while internet traffic is arriving: the button page's own CPU on a quiet
        # night, or something else on the player, must not take the buttons offline.
        if percent is not None and percent > lim["max_cpu_percent"] and rate > 0:
            self.over_cpu = self.over_cpu or now
        else:
            self.over_cpu = None

        reason = None
        if self.over_requests and now - self.over_requests >= lim["requests_seconds"]:
            reason = f"About {rate} internet requests a minute (limit {lim['max_requests_per_minute']})"
        elif self.over_cpu and now - self.over_cpu >= lim["cpu_seconds"]:
            reason = f"{percent:.0f}% of the player's CPU (limit {lim['max_cpu_percent']}%)"
        if reason:
            self.trip(reason, now, lim, state)
            return "tripped"
        return None

    def trip(self, reason, now, lim, state):
        trips = [t for t in state.get("trips", []) if t > now - TRIP_MEMORY] + [now]
        retry = lim["retry_minutes"]
        until = now + retry * 60 if retry and len(trips) < 2 else None
        self._write({"tripped": True, "since": now, "reason": reason, "until": until, "trips": trips})
        self.over_requests = self.over_cpu = None
        with self.lock:
            self.hits.clear()
        then = (f"It comes back by itself at {datetime.fromtimestamp(until).strftime('%H:%M')}." if until
                else "It stays off until you click Make public on the Remote access tab.")
        log.warning("safety switch: taken off the internet: %s", reason)
        if self.alert:
            self.alert("Buttons taken off the internet", f"Heavy traffic. {reason}. {then}")

    def cut(self, reason):
        """The emergency button: off the internet until the owner clicks Make public. Recorded like
        a trip with no return time, so apply.sh takes every way in down and nothing brings it back."""
        state = self.state()
        self._write({"tripped": True, "since": self.clock(), "reason": reason, "until": None,
                     "trips": state.get("trips", []), "manual": True})
        log.warning("taken off the internet with the emergency button")

    def check_tunnel(self, live=None):
        """The Cloudflare tunnel's routes live in the owner's Cloudflare account and can change at any
        time. If the running tunnel publishes anything but the button page (FPP's pages, SSH, another
        device), take it off the internet until the owner fixes the routes and clicks Make public, and
        alert them. (Private network routes can't be seen from the player: the tunnel is blocked from
        the home network instead, by scripts/apply.sh.) Changes in its state go to the plugin's log."""
        from . import cfctl
        if self.port is None:
            return None
        connections, config = (live or cfctl.live)()
        url, others = cfctl.published(config, self.port) if config is not None else (None, [])
        seen = (connections > 0, url, tuple(sorted(f"{o['hostname']}{o['path']} -> {o['service']}" for o in others)))
        if seen != self.tunnel_seen and (connections or self.tunnel_seen):
            if connections:
                log.info("Cloudflare tunnel connected (%d connections)%s%s", connections,
                         f", button page at {url}" if url else ", no route to the button page yet",
                         f"; also publishes: {', '.join(seen[2])}" if others else "")
            else:
                log.info("Cloudflare tunnel not connected")
            self.tunnel_seen = seen
        if not others:
            return None
        state = self.state()
        if state.get("tripped"):
            return None
        what = "; ".join(seen[2])[:300]
        reason = f"The Cloudflare tunnel publishes more than the button page ({what})"
        self._write({"tripped": True, "since": self.clock(), "reason": reason, "until": None,
                     "trips": state.get("trips", []), "tunnel": True})
        log.warning("safety switch: took the Cloudflare tunnel off the internet: it publishes more than the button page: %s", what)
        if self.alert:
            self.alert("Cloudflare tunnel stopped",
                       f"Your Cloudflare tunnel published more than the button page ({what}), which could expose FPP "
                       "or your home network. Remote Buttons stopped it. Fix the routes in your Cloudflare dashboard, "
                       "then click Make public on the Remote access tab.")
        return "tripped"

    def copy_tunnel_warnings(self, new=None):
        """cloudflared's new warnings, into the plugin's log (and so FPP's Support Zip). Only while
        the tunnel check is on (the button page knows its port)."""
        from . import cfctl
        if self.port is None:
            return
        for line in (new or cfctl.new_warnings)(self.data_dir):
            log.warning("cloudflared: %s", line)

    def run(self, stop=None):
        n = 0
        while not (stop and stop.is_set()):
            time.sleep(SAMPLE)
            try:
                self.sample()
            except Exception:       # never let the safety switch take the button page down
                log.exception("safety switch check failed")
            n += 1
            if n % 3 == 0:          # the tunnel's routes, every 30 seconds
                try:
                    self.check_tunnel()
                except Exception:
                    log.exception("Cloudflare tunnel check failed")
                try:
                    self.copy_tunnel_warnings()
                except Exception:
                    log.exception("couldn't copy the Cloudflare tunnel's warnings")
