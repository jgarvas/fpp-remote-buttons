"""What the plugin's service adds: settings reload, log retention, alerts, and the PHP helper tool."""
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from fake_fpp import FakeFPP  # noqa: E402
from test_builder import FAMILY, NEIGHBOR, OWNER, settings  # noqa: E402
from remote_buttons import create_app, tool  # noqa: E402
from remote_buttons.serve import read_plugin_config  # noqa: E402


@pytest.fixture
def fpp():
    fake = FakeFPP(announcement_seconds=1)
    yield fake
    fake.server.shutdown()


def write(path, data):
    path.write_text(json.dumps(data))
    # make sure the change is visible even on filesystems with coarse timestamps
    t = time.time() + 1
    import os
    os.utime(path, (t, t))


@pytest.fixture
def setup(fpp, tmp_path):
    cfg = settings(fpp.url)
    write(tmp_path / "settings.json", cfg)
    app = create_app(tmp_path / "settings.json", data_dir=tmp_path / "data", reload_seconds=0)
    return app, cfg, tmp_path


class Recorder:
    def __init__(self):
        self.sent, self.keys = [], None

    def configure(self, keys):
        self.keys = keys

    def send(self, entry):
        self.sent.append(entry)


def test_settings_reload_while_running(setup):
    app, cfg, tmp = setup
    c = app.test_client()
    assert "Snow effect" not in c.get(f"/{NEIGHBOR}/").text
    cfg["profiles"][2]["buttons"].append("effect")
    write(tmp / "settings.json", cfg)
    assert "Snow effect" in c.get(f"/{NEIGHBOR}/").text


def test_broken_settings_keep_the_old_ones(setup):
    app, cfg, tmp = setup
    before = app.relay
    cfg["buttons"][0]["color"] = "not a color"
    write(tmp / "settings.json", cfg)
    assert app.test_client().get(f"/{NEIGHBOR}/").status_code == 200
    assert app.relay is before
    (tmp / "settings.json").write_text("{ half a file")
    assert app.test_client().get(f"/{NEIGHBOR}/").status_code == 200


def test_reload_keeps_pin_lockouts(setup):
    app, cfg, tmp = setup
    c = app.test_client()
    for _ in range(5):
        c.post(f"/{FAMILY}/api/pin", json={"pin": "0000"})
    cfg["title"] = "Renamed"
    write(tmp / "settings.json", cfg)
    assert c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"}).status_code == 429


def test_a_removed_link_takes_its_lockout_with_it(setup):
    # A new person whose link gets the same id (ids come from names) must not start out locked.
    app, cfg, tmp = setup
    c = app.test_client()
    for _ in range(5):
        c.post(f"/{FAMILY}/api/pin", json={"pin": "0000"})
    assert "kim" in json.loads((tmp / "data/pin-lockouts.json").read_text())
    kim = next(link for link in cfg["links"] if link["id"] == "kim")
    cfg["links"].remove(kim)
    write(tmp / "settings.json", cfg)
    assert c.get(f"/{NEIGHBOR}/").status_code == 200                   # loads the new settings
    assert "kim" not in json.loads((tmp / "data/pin-lockouts.json").read_text())
    cfg["links"].append(kim)
    write(tmp / "settings.json", cfg)
    assert c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"}).status_code == 200


def test_revoked_link_stops_working(setup):
    app, cfg, tmp = setup
    cfg["links"] = [link for link in cfg["links"] if link["id"] != "lee"]
    write(tmp / "settings.json", cfg)
    assert app.test_client().get(f"/{NEIGHBOR}/").status_code == 404


def test_old_log_entries_are_purged(setup):
    app, cfg, tmp = setup
    log = tmp / "data" / "audit.log"
    old = (datetime.now().astimezone() - timedelta(days=31)).isoformat()
    new = datetime.now().astimezone().isoformat()
    log.write_text(json.dumps({"time": old, "who": "Lee"}) + "\n" + "not json\n" +
                   json.dumps({"time": new, "who": "Kim"}) + "\n")
    assert app.relay.purge_audit() == 2
    assert [json.loads(x)["who"] for x in log.read_text().splitlines()] == ["Kim"]


def test_log_days_is_checked(fpp, tmp_path):
    cfg = settings(fpp.url)
    cfg["log_days"] = 0
    write(tmp_path / "settings.json", cfg)
    with pytest.raises(ValueError, match="log_days"):
        create_app(tmp_path / "settings.json", data_dir=tmp_path / "data")


def test_presses_marked_for_alerts_are_sent(fpp, tmp_path):
    cfg = settings(fpp.url)
    write(tmp_path / "settings.json", cfg)
    (tmp_path / "secrets.json").write_text(json.dumps({"pushover": {"user_key": "u", "api_token": "t"}}))
    rec = Recorder()
    app = create_app(tmp_path / "settings.json", tmp_path / "secrets.json", data_dir=tmp_path / "d", alerts=rec)
    c = app.test_client()
    c.post(f"/{NEIGHBOR}/api/trigger/pause")      # neighbor profile: no alert
    c.post(f"/{OWNER}/api/trigger/white")         # owner is quiet
    c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"})
    c.post(f"/{FAMILY}/api/trigger/resume")       # family: alert on any press
    assert rec.keys == {"user_key": "u", "api_token": "t"}
    assert [(e["who"], e["action"]) for e in rec.sent] == [("Kim", "resume")]


def test_notice_on_guest_page(fpp, tmp_path):
    cfg = settings(fpp.url)
    cfg["notice"] = "Presses are logged for 30 days."
    write(tmp_path / "settings.json", cfg)
    app = create_app(tmp_path / "settings.json", data_dir=tmp_path / "d")
    assert "Presses are logged for 30 days." in app.test_client().get(f"/{NEIGHBOR}/").text


# The PHP pages' helper

def test_tool_validate():
    cfg = settings("http://127.0.0.1")
    tokens = {link["id"]: link.pop("token") for link in cfg["links"]}
    assert tool.validate({"settings": cfg, "secrets": {"tokens": tokens}}) == {"ok": True}
    assert "token" in tool.validate({"settings": cfg, "secrets": {}})["error"]
    cfg["buttons"][6]["action"]["command"] = "Run Script"
    result = tool.validate({"settings": cfg, "secrets": {"tokens": tokens}})
    assert not result["ok"] and "can't be used behind a link" in result["error"]
    assert "tokens" not in json.dumps(cfg)          # the caller's settings were not changed


def test_tool_qr():
    svg = tool.qr("https://example.test/abc/")
    assert svg.startswith("<?xml") or svg.startswith("<svg")
    assert "<path" in svg


def test_tool_rejects_unknown_commands(capsys, monkeypatch):
    import io
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    assert tool.main(["nope"]) == 2
    assert "unknown command" in capsys.readouterr().out


def test_plugin_config_format(tmp_path):
    f = tmp_path / "plugin.fpp-remote-buttons"
    f.write_text('RemoteButtonsEnabled = "1"\nRemoteButtonsPort = "8098"\n')
    assert read_plugin_config(f) == {"RemoteButtonsEnabled": "1", "RemoteButtonsPort": "8098"}
    assert read_plugin_config(tmp_path / "missing") == {}


def test_unwritable_log_falls_back(tmp_path, monkeypatch):
    import logging
    from remote_buttons import serve
    logdir = tmp_path / "logs"
    logdir.mkdir()
    (logdir / "plugin-fpp-remote-buttons.log").write_text("")
    (logdir / "plugin-fpp-remote-buttons.log").chmod(0o444)
    monkeypatch.setenv("LOGDIR", str(logdir))
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = []
    try:
        serve.setup_logging()       # must not raise
        assert type(root.handlers[0]) is logging.StreamHandler
    finally:
        root.handlers = saved


# Behind a tunnel on the player (Tailscale Funnel connects from 127.0.0.1)

def _serve_once(options, headers, source="127.0.0.1"):
    """Runs the real waitress server with our options and returns what the app saw."""
    import http.client
    import socket
    from waitress.server import create_server

    def app(environ, start_response):
        body = f"{environ.get('REMOTE_ADDR')} {environ['wsgi.url_scheme']}".encode()
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [body]
    opts = dict(options, listen=f"{source}:0" if source != "127.0.0.1" else "127.0.0.1:0")
    server = create_server(app, **opts)
    port = server.effective_port
    import threading
    def run():
        try:
            server.run()
        except (OSError, ValueError):     # closed under it at the end of the test
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/", headers=headers)
        return conn.getresponse().read().decode()
    finally:
        server.close()


def test_real_visitor_address_from_the_local_tunnel():
    from remote_buttons.serve import waitress_options
    seen = _serve_once(waitress_options(0), {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})
    assert seen == "203.0.113.7 https"


def test_forwarded_headers_from_elsewhere_are_ignored():
    from remote_buttons.serve import waitress_options
    opts = waitress_options(0)
    opts["trusted_proxy"] = "192.0.2.1"        # pretend the tunnel is elsewhere: we're now "a LAN phone"
    seen = _serve_once(opts, {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https"})
    assert seen == "127.0.0.1 http"


# Link guessing

def test_guessers_are_blocked_and_others_are_not(setup):
    from remote_buttons.web import MissGuard
    app, cfg, tmp = setup
    c = app.test_client()
    scanner = {"REMOTE_ADDR": "198.51.100.9"}
    for i in range(MissGuard.LIMIT - 1):
        assert c.get(f"/guess{i}/", environ_base=scanner).status_code == 404
    assert c.get("/favicon.ico", environ_base=scanner).status_code == 204       # not a miss
    assert c.get("/wp-login.php", environ_base=scanner).status_code == 404      # the 20th miss
    assert c.get(f"/{NEIGHBOR}/", environ_base=scanner).status_code == 429      # even a real link
    assert c.get(f"/{NEIGHBOR}/", environ_base={"REMOTE_ADDR": "198.51.100.10"}).status_code == 200


def test_block_ends_and_loopback_is_never_blocked():
    from remote_buttons.web import MissGuard
    now = [1000.0]
    g = MissGuard(clock=lambda: now[0])
    for _ in range(MissGuard.LIMIT):
        g.miss("198.51.100.9")
        g.miss("127.0.0.1")
    assert g.blocked("198.51.100.9") and not g.blocked("127.0.0.1")
    now[0] += MissGuard.BLOCK_SECONDS + 1
    assert not g.blocked("198.51.100.9")
    # misses spread out over time don't add up
    for _ in range(MissGuard.LIMIT * 2):
        now[0] += MissGuard.WINDOW / 10
        assert not g.miss("198.51.100.20")


def test_guard_memory_is_bounded():
    from remote_buttons.web import MissGuard
    g = MissGuard()
    for i in range(MissGuard.MAX_TRACKED * 2):
        g.miss(f"10.{i // 65536}.{(i // 256) % 256}.{i % 256}")
    assert len(g.misses) <= MissGuard.MAX_TRACKED


def test_misses_look_alike(setup):
    app, cfg, tmp = setup
    c = app.test_client()
    answers = {(r.status_code, r.data, r.content_type) for r in (
        c.get("/"), c.get("/wp-login.php"), c.get("/nope/"), c.get("/nope/api/status"),
        c.post("/nope/api/trigger/pause"), c.delete(f"/{NEIGHBOR}/"))}
    assert answers == {(404, b"Not found\n", "text/plain; charset=utf-8")}


# The safety switch inside the button page

def test_safety_switch_in_the_app(fpp, tmp_path):
    cfg = settings(fpp.url)
    cfg["protect"] = {"max_requests_per_minute": 30, "requests_seconds": 10, "miss_limit": 1000}
    write(tmp_path / "settings.json", cfg)
    now = [1_000_000.0]
    rec = Recorder()
    app = create_app(tmp_path / "settings.json", data_dir=tmp_path / "d", alerts=rec, safety=False,
                     breaker_clock=lambda: now[0], breaker_cpu=lambda: 0.0)
    c = app.test_client()
    for i in range(40):                                      # from home: never counts
        c.get(f"/nope{i}/", environ_base={"REMOTE_ADDR": "192.168.1.50"})
    assert app.breaker.sample() is None
    for i in range(40):                                      # from the internet, through Funnel
        c.get(f"/nope{i}/", headers={"Tailscale-Funnel-Request": "?1"}, environ_base={"REMOTE_ADDR": "203.0.113.9"})
    app.breaker.sample()
    now[0] += 11
    for i in range(40):
        c.get(f"/nope{i}/", headers={"Tailscale-Funnel-Request": "?1"}, environ_base={"REMOTE_ADDR": "203.0.113.9"})
    assert app.breaker.sample() == "tripped"
    assert json.loads((tmp_path / "d/breaker.json").read_text())["tripped"]
    assert rec.sent[-1]["title"] == "Buttons taken off the internet" and rec.sent[-1]["alert"] == "high"
    log = (tmp_path / "d/audit.log").read_text()
    assert '"who": "Safety switch"' in log and '"result": "off"' in log


def test_guess_limits_follow_settings(fpp, tmp_path):
    cfg = settings(fpp.url)
    cfg["protect"] = {"miss_limit": 3, "block_minutes": 2}
    write(tmp_path / "settings.json", cfg)
    app = create_app(tmp_path / "settings.json", data_dir=tmp_path / "d", safety=False)
    c = app.test_client()
    scanner = {"REMOTE_ADDR": "198.51.100.9"}
    for i in range(3):
        c.get(f"/g{i}/", environ_base=scanner)
    assert c.get(f"/{NEIGHBOR}/", environ_base=scanner).status_code == 429
    assert app.guard.block_seconds == 120


# The plugin-list review (FalconChristmas/fpp-data#335), item 6: small limits before anything is stored

def test_big_uploads_and_headers_are_refused_before_they_are_read():
    from remote_buttons.serve import waitress_options
    import http.client
    import threading
    from waitress.server import create_server
    seen = []

    def app(environ, start_response):
        seen.append(environ["PATH_INFO"])
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]
    server = create_server(app, **dict(waitress_options(0), listen="127.0.0.1:0"))
    threading.Thread(target=server.run, daemon=True).start()
    import socket

    def ask(raw):
        with socket.create_connection(("127.0.0.1", server.effective_port), timeout=5) as sock:
            try:
                sock.sendall(raw)
            except OSError:               # the server may close as soon as it has seen enough
                pass
            return sock.recv(200).decode(errors="replace")
    try:
        # A 100 MB upload announced: refused at once, nothing spooled to a temporary file.
        assert " 413 " in ask(b"POST /x/ HTTP/1.1\r\nHost: a\r\nContent-Length: 104857600\r\n\r\n" + b"a" * 1000)
        assert " 431 " in ask(b"GET /y/ HTTP/1.1\r\nHost: a\r\nX-Big: " + b"a" * (64 * 1024) + b"\r\n\r\n") or \
            " 400 " in ask(b"GET /y/ HTTP/1.1\r\nHost: a\r\nX-Big: " + b"a" * (64 * 1024) + b"\r\n\r\n")
        assert seen == []
    finally:
        server.close()


# Review item 26: with a tunnel, the button page can be closed to the home network.

def test_the_page_closes_to_the_home_network_only_with_a_tunnel():
    from remote_buttons.serve import listen_host, waitress_options
    assert listen_host({}) == "0.0.0.0"
    assert listen_host({"RemoteButtonsHomeNetwork": "closed", "RemoteButtonsAccess": "cloudflare"}) == "127.0.0.1"
    assert listen_host({"RemoteButtonsHomeNetwork": "closed", "RemoteButtonsAccess": "tailscale"}) == "127.0.0.1"
    for access in ("home", "portforward", ""):        # those need the home network listener
        assert listen_host({"RemoteButtonsHomeNetwork": "closed", "RemoteButtonsAccess": access}) == "0.0.0.0"
    assert waitress_options(8098, "127.0.0.1")["listen"] == "127.0.0.1:8098"


# Review item 13: the plugin's own visitors' note follows the days setting; the owner's own is left alone.

def test_the_default_notice_follows_the_days_setting():
    from remote_buttons.relay import default_notice
    old = "Button presses are logged with your name and kept for 30 days."
    assert default_notice(old, 14) == "Page openings, button presses and PIN attempts are logged with your name and kept for 14 days."
    assert default_notice(default_notice(old, 14), 1).endswith("kept for 1 day.")
    mine = "We keep a log of presses. Be nice!"
    assert default_notice(mine, 14) == mine and default_notice("", 14) == ""


# Review item 6: connections the server turns away before the app count for the safety switch.

class _CountingBreaker:
    def __init__(self):
        self.addrs = []

    def hit(self, headers, remote_addr=None):      # the real one keeps only internet addresses
        self.addrs.append(remote_addr)


def _wait_for(cond, seconds=5):
    import time
    end = time.time() + seconds
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


def test_connections_refused_before_the_app_count_for_the_safety_switch():
    import http.client
    import socket
    import threading
    from remote_buttons.serve import counting_server, mark_served, waitress_options

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]
    breaker = _CountingBreaker()
    opts = dict(waitress_options(0), listen="127.0.0.1:0")
    server = counting_server(breaker)(mark_served(app), **opts)
    port = server.effective_port
    def run():
        try:
            server.run()
        except (OSError, ValueError):     # closed under it at the end of the test
            pass
    threading.Thread(target=run, daemon=True).start()
    try:
        for _ in range(3):                                  # normal requests: never counted
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/")
            assert c.getresponse().read() == b"ok"
            c.close()
        assert not _wait_for(lambda: breaker.addrs, 1)
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)   # a header over the limit
        c.request("GET", "/", headers={"X-Big": "x" * (32 * 1024)})
        assert c.getresponse().status == 431
        c.close()
        assert _wait_for(lambda: len(breaker.addrs) == 1)
        socket.create_connection(("127.0.0.1", port)).close()           # connects, says nothing
        assert _wait_for(lambda: len(breaker.addrs) == 2)
        assert breaker.addrs == ["127.0.0.1", "127.0.0.1"]
    finally:
        server.close()
