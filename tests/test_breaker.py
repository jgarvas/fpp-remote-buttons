"""The safety switch (remote_buttons/breaker.py): trips on internet floods, never on home traffic."""
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import alerts as alerts_mod  # noqa: E402
from remote_buttons.breaker import DEFAULTS, SAMPLE, Breaker, limits  # noqa: E402

FUNNEL = {"Tailscale-Funnel-Request": "?1"}


class World:
    """A fake clock and CPU meter, so minutes pass instantly."""
    def __init__(self, tmp_path, **lim):
        self.now, self.cpu_seconds, self.sent = 1_000_000.0, 0.0, []
        self.lim = {**DEFAULTS, **lim}
        self.b = Breaker(tmp_path, lambda: self.lim, alert=lambda t, m, urgent=True: self.sent.append((t, m, urgent)),
                         clock=lambda: self.now, cpu=lambda: self.cpu_seconds, cpus=4)
        self.path = tmp_path / "breaker.json"

    def run(self, seconds, per_minute=0, cpu_percent=0.0, headers=FUNNEL):
        """Advance time in SAMPLE steps with this much traffic and CPU; returns the sample results."""
        results = []
        for _ in range(int(seconds // SAMPLE)):
            n = int(per_minute * SAMPLE / 60)
            for _ in range(n):                         # spread through the interval, like real traffic
                self.now += SAMPLE / (n + 1)
                self.b.hit(headers)
            self.now += SAMPLE - n * SAMPLE / (n + 1)
            self.cpu_seconds += cpu_percent / 100 * SAMPLE * 4
            results.append(self.b.sample())
        return results

    def state(self):
        return json.loads(self.path.read_text()) if self.path.exists() else {}


def test_quiet_night_never_trips(tmp_path):
    w = World(tmp_path)
    assert set(w.run(3600, per_minute=10, cpu_percent=5)) == {None}
    assert not w.state().get("tripped") and w.sent == []


def test_flood_trips_after_the_hold_time(tmp_path):
    w = World(tmp_path)
    results = w.run(60, per_minute=1200)               # rate is over from about the first minute
    assert "tripped" not in results                    # not yet held for 60 s
    results = w.run(60, per_minute=1200)
    assert "tripped" in results
    s = w.state()
    assert s["tripped"] and "internet requests a minute" in s["reason"] and s["until"] == s["since"] + 30 * 60
    assert w.sent and w.sent[0][0] == "Buttons taken off the internet" and "comes back by itself" in w.sent[0][1]


def test_short_burst_does_not_trip(tmp_path):
    w = World(tmp_path)
    w.run(30, per_minute=3000)                         # a scanner's quick pass
    assert set(w.run(300, per_minute=5)) == {None}


def test_home_network_traffic_never_counts(tmp_path):
    w = World(tmp_path)
    assert set(w.run(600, per_minute=5000, cpu_percent=90, headers={})) == {None}


def test_cpu_trips_only_with_internet_traffic(tmp_path):
    w = World(tmp_path)
    assert "tripped" not in w.run(600, per_minute=0, cpu_percent=90)      # busy, but not from outside
    assert "tripped" in w.run(120, per_minute=30, cpu_percent=90)
    assert "CPU" in w.state()["reason"]


def test_comes_back_then_second_trip_stays_off(tmp_path):
    w = World(tmp_path)
    w.run(130, per_minute=1200)
    assert w.state()["tripped"]
    assert "restored" in w.run(31 * 60)                 # quiet while off; back after 30 min
    assert not w.state()["tripped"]
    assert w.sent[-1][0] == "Buttons back on the internet" and w.sent[-1][2] is False
    w.run(130, per_minute=1200)                         # floods again the same night
    s = w.state()
    assert s["tripped"] and s["until"] is None
    assert "until you click Make public" in w.sent[-1][1]
    assert None in w.run(3 * 3600) and w.state()["tripped"]


def test_retry_zero_means_wait_for_the_owner(tmp_path):
    w = World(tmp_path, retry_minutes=0)
    w.run(130, per_minute=1200)
    assert w.state()["until"] is None


def test_limits_are_editable_and_checked():
    assert limits({}) == DEFAULTS
    assert limits({"protect": {"max_requests_per_minute": 1000}})["max_requests_per_minute"] == 1000
    for bad in ({"max_cpu_percent": 0}, {"retry_minutes": "30"}, {"surprise": 1}, {"miss_limit": True}):
        with pytest.raises(ValueError):
            limits({"protect": bad})


def test_alert_message_for_system_events():
    from datetime import datetime
    entry = {"time": datetime.now().astimezone().isoformat(), "who": "Remote Buttons", "action": "safety",
             "result": "off", "title": "Buttons taken off the internet", "message": "Heavy traffic.", "alert": "high"}
    msg = alerts_mod.build(entry, {})
    assert msg["title"] == "Buttons taken off the internet" and msg["message"] == "Heavy traffic."
    assert msg["priority"] == 1 and msg["sound"] == "siren"


def test_settings_page_defaults_match():
    import re
    js = (Path(__file__).parents[1] / "assets/remote-buttons.js").read_text()
    block = re.search(r"PROTECT_DEFAULTS = \{(.*?)\};", js, re.S).group(1)
    assert dict((k, int(v)) for k, v in re.findall(r"(\w+): (\d+)", block)) == DEFAULTS


def test_advanced_tab_only_at_advanced_level(tmp_path):
    import shutil
    import subprocess
    if not shutil.which("php"):
        pytest.skip("PHP is not installed")
    page = Path(__file__).parents[1] / "content.php"
    for level, shown in ((0, False), (1, True), (3, True)):
        out = subprocess.run(["php", "-r", f"$uiLevel = {level}; include '{page}';"], capture_output=True, text=True).stdout
        assert ('id="rb-tab-advanced"' in out) is shown


def test_cloudflare_traffic_counts(tmp_path):
    w = World(tmp_path)
    assert "tripped" in w.run(600, per_minute=5000, headers={"Cf-Ray": "8f1a2b3c4d5e6f70-ORD"})
