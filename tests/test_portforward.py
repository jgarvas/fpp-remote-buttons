"""Port forwarding: pfctl (the DNS name and certificate job, as fpp), the HTTPS listener in serve.py,
and apply.sh (root). Fake DNS services and a self-signed certificate; nothing here reaches the internet."""
import json
import os
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import breaker, pfctl, serve  # noqa: E402
from test_scripts import fpp  # noqa: E402,F401  (the fake FPP fixture)

DUCK = {"provider": "duckdns", "name": "myshow", "token": "a7c4d0ad-114e-40ef-ba1d-d217904a50f2"}
CF = {"provider": "cloudflare", "name": "lights.example.com", "token": "x" * 40}


def make_cert(data_dir, host="myshow.duckdns.org", days=80):
    cert, key = pfctl.cert_paths(data_dir)
    cert.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
                    "-days", str(days), "-subj", f"/CN={host}", "-addext", f"subjectAltName=DNS:{host}",
                    "-keyout", str(key), "-out", str(cert)], check=True, capture_output=True)


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    (d / "portforward").mkdir(parents=True)
    return d


def configure(data, cfg):
    (data / "portforward/dns.json").write_text(json.dumps(cfg))


def state(data):
    return json.loads((data / "portforward/state.json").read_text())


# Fake DNS services

class Reply:
    def __init__(self, text="", body=None, status=200):
        self.text, self.status_code, self._body = text, status, body

    def json(self):
        if self._body is None:
            raise ValueError
        return self._body


class FakeDuck:
    def __init__(self, answer="OK\n203.0.113.7\n\nUPDATED"):
        self.answer, self.calls, self.headers = answer, [], {}

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        return Reply(self.answer)


class FakeCloudflare:
    """Just enough of Cloudflare's API: one zone, its DNS records, and the address trace."""
    def __init__(self, records=(), token_ok=True):
        self.records, self.token_ok, self.headers, self.calls = [dict(r) for r in records], token_ok, {}, []

    def get(self, url, timeout=None):
        return Reply("fl=1\nip=203.0.113.9\nts=1\n")

    def request(self, method, url, params=None, json=None, timeout=None):
        path = url.split("/client/v4", 1)[1]
        self.calls.append((method, path, params, json))
        if not self.token_ok:
            return Reply(body={"success": False, "errors": [{"message": "Invalid API Token"}]}, status=403)
        if path == "/zones":
            return Reply(body={"success": True, "result": [{"id": "z1"}] if params["name"] == "example.com" else []})
        if method == "GET":
            found = [r for r in self.records if r["name"] == params["name"] and r["type"] == params.get("type", r["type"])]
            return Reply(body={"success": True, "result": found})
        if method == "POST":
            self.records.append(dict(json, id=f"r{len(self.records)}"))
            return Reply(body={"success": True, "result": self.records[-1]})
        if method == "PUT":
            rid = path.rsplit("/", 1)[1]
            self.records = [dict(json, id=rid) if r["id"] == rid else r for r in self.records]
        if method == "DELETE":
            self.records = [r for r in self.records if r["id"] != path.rsplit("/", 1)[1]]
        return Reply(body={"success": True, "result": {}})


def use(monkeypatch, fake):
    monkeypatch.setattr(pfctl, "http", lambda: fake)
    return fake


# Settings

@pytest.mark.parametrize("cfg, ok", [
    (DUCK, True), (CF, True),
    (dict(DUCK, name="my.show"), False), (dict(DUCK, token="nope"), False),
    (dict(CF, name="example"), False), (dict(CF, token="short"), False),
    (dict(CF, provider="noip"), False), (None, False),
])
def test_valid_config(cfg, ok):
    assert pfctl.valid_config(cfg) is ok


# DNS services

def test_duckdns_update_and_txt(monkeypatch):
    fake = use(monkeypatch, FakeDuck())
    p = pfctl.provider(DUCK)
    assert p.host == "myshow.duckdns.org"
    assert p.update() == ("203.0.113.7", True)
    assert fake.calls[0] == {"domains": "myshow", "token": DUCK["token"], "verbose": "true", "ip": ""}
    p.set_txt("abc")
    assert fake.calls[-1]["txt"] == "abc"
    p.clear()
    assert fake.calls[-1] == {"domains": "myshow", "token": DUCK["token"], "verbose": "true", "clear": "true"}
    fake.answer = "KO"
    with pytest.raises(pfctl.ProviderError, match="DuckDNS refused"):
        p.update()


def test_cloudflare_creates_then_follows_the_address(monkeypatch):
    fake = use(monkeypatch, FakeCloudflare())
    p = pfctl.provider(CF)
    assert p.update() == ("203.0.113.9", True)
    a = [r for r in fake.records if r["type"] == "A"]
    assert len(a) == 1 and a[0]["content"] == "203.0.113.9" and a[0]["proxied"] is False
    n = len(fake.calls)
    assert p.update() == ("203.0.113.9", False)                   # unchanged: nothing written
    assert not [c for c in fake.calls[n:] if c[0] in ("POST", "PUT")]
    fake.get = lambda url, timeout=None: Reply("ip=198.51.100.4\n")
    assert p.update() == ("198.51.100.4", True)
    assert [r["content"] for r in fake.records if r["type"] == "A"] == ["198.51.100.4"]


def test_cloudflare_wont_take_over_a_name_in_use(monkeypatch):
    use(monkeypatch, FakeCloudflare([{"id": "t", "type": "CNAME", "name": "lights.example.com", "content": "x.cfargotunnel.com"}]))
    with pytest.raises(pfctl.ProviderError, match="already has a CNAME record"):
        pfctl.provider(CF).update()


def test_cloudflare_says_what_is_wrong(monkeypatch):
    use(monkeypatch, FakeCloudflare(token_ok=False))
    with pytest.raises(pfctl.ProviderError, match="Invalid API Token.*Zone > DNS > Edit"):
        pfctl.provider(CF).update()
    use(monkeypatch, FakeCloudflare())
    with pytest.raises(pfctl.ProviderError, match="None of your Cloudflare domains"):
        pfctl.provider(dict(CF, name="lights.other.org")).update()


def test_cloudflare_clear_deletes_only_the_address_record(monkeypatch):
    other = {"id": "m", "type": "MX", "name": "lights.example.com", "content": "mail"}
    fake = use(monkeypatch, FakeCloudflare([other]))
    p = pfctl.provider(CF)
    fake.records = [r for r in fake.records if r["type"] != "MX"]
    p.update()
    fake.records.append(other)
    p.clear()
    assert fake.records == [other]
    p.clear()                                                     # nothing left to delete: fine


SITE = {"id": "site", "type": "A", "name": "lights.example.com", "content": "192.0.2.80", "proxied": True}


@pytest.mark.parametrize("theirs", [
    SITE,                                                                          # a website's address
    {"id": "v6", "type": "AAAA", "name": "lights.example.com", "content": "2001:db8::80"},
    {"id": "c", "type": "CNAME", "name": "lights.example.com", "content": "x.cfargotunnel.com"},
])
def test_cloudflare_never_changes_or_deletes_a_record_it_didnt_make(monkeypatch, tmp_path, theirs):
    fake = use(monkeypatch, FakeCloudflare([theirs]))
    p = pfctl.provider(CF, tmp_path)
    with pytest.raises(pfctl.NameInUse, match="didn't make. It was left as it is"):
        p.update()                                                   # port open: not overwritten
    assert p.clear() == [theirs]                                     # port closed: not deleted
    assert fake.records == [theirs] and not [c for c in fake.calls if c[0] in ("POST", "PUT", "DELETE")]


def test_a_txt_record_on_the_name_is_no_conflict(monkeypatch, tmp_path):
    spf = {"id": "spf", "type": "TXT", "name": "lights.example.com", "content": "v=spf1 -all"}
    fake = use(monkeypatch, FakeCloudflare([spf]))
    p = pfctl.provider(CF, tmp_path)
    p.update()
    assert p.clear() == [] and fake.records == [spf]


def test_cloudflare_knows_its_records_by_id_and_after_a_reinstall_by_comment(monkeypatch, tmp_path):
    fake = use(monkeypatch, FakeCloudflare())
    pfctl.provider(CF, tmp_path).update()
    rid = fake.records[0]["id"]
    assert json.loads((tmp_path / "portforward/records.json").read_text()) == {"ids": [rid]}
    fake.records[0]["comment"] = "edited by the owner"                # still ours: its id was saved
    fake.get = lambda url, timeout=None: Reply("ip=198.51.100.4\n")
    assert pfctl.provider(CF, tmp_path).update() == ("198.51.100.4", True)
    assert fake.records[0]["comment"] == pfctl.Cloudflare.COMMENT
    (tmp_path / "portforward/records.json").unlink()                 # a reinstall: only the comment is left
    assert pfctl.provider(CF, tmp_path).clear() == [] and fake.records == []
    assert json.loads((tmp_path / "portforward/records.json").read_text()) == {"ids": []}


def test_cloudflare_tidies_its_own_duplicates(monkeypatch, tmp_path):
    mine = {"type": "A", "name": "lights.example.com", "content": "198.51.100.1", "proxied": False, "comment": pfctl.Cloudflare.COMMENT}
    fake = use(monkeypatch, FakeCloudflare([dict(mine, id="a"), dict(mine, id="b")]))
    assert pfctl.provider(CF, tmp_path).update() == ("203.0.113.9", True)
    assert [(r["id"], r["content"]) for r in fake.records] == [("a", "203.0.113.9")]


def test_a_name_in_use_is_said_on_the_tab_before_the_port_opens(monkeypatch, tmp_path):
    fake = use(monkeypatch, FakeCloudflare([SITE]))
    d = tmp_path / "portforward"
    d.mkdir()
    (d / "dns.json").write_text(json.dumps(CF))
    monkeypatch.setattr(pfctl, "port_open", lambda data_dir: False)
    monkeypatch.setattr(pfctl, "cert_info", lambda data_dir: None)
    monkeypatch.setattr(pfctl, "renew_cert", lambda *a, **k: None, raising=False)
    try:
        pfctl.tick(tmp_path)
    except Exception:
        pass                                                          # the certificate step needs a player
    state = json.loads((d / "state.json").read_text())
    assert state["dns"]["ok"] is False and "already has an address record" in state["dns"]["error"]
    assert fake.records == [SITE]
    assert pfctl.clear_live(tmp_path) is None                         # switching away: nothing to retry


def test_cloudflare_txt_record_is_added_and_removed(monkeypatch):
    fake = use(monkeypatch, FakeCloudflare())
    p = pfctl.provider(CF)
    p.set_txt("v4lue")
    assert [r["name"] for r in fake.records] == ["_acme-challenge.lights.example.com"]
    p.clear_txt("v4lue")
    assert fake.records == []


# The timer's job

def open_port(data):
    (data / "portforward/listen").write_text("8443\n")


def test_tick_updates_the_name_and_gets_a_certificate(data, monkeypatch):
    use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    open_port(data)
    asked = []

    def get_cert(d, host):
        asked.append(host)
        make_cert(d, host)
    pfctl.tick(data, get_cert=get_cert)
    s = state(data)
    assert asked == ["myshow.duckdns.org"] and s["dns"]["ok"] and s["dns"]["ip"] == "203.0.113.7"
    assert s["cert"]["ok"] and s["cert"]["not_after"] > time.time() + 70 * 86400
    pfctl.tick(data, get_cert=get_cert)                          # still valid: not asked again
    assert len(asked) == 1


def test_tick_renews_30_days_before_expiry(data, monkeypatch):
    use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    make_cert(data, days=20)
    asked = []
    pfctl.tick(data, get_cert=lambda d, h: asked.append(h))
    assert asked == ["myshow.duckdns.org"]


def test_tick_waits_an_hour_after_a_failed_certificate(data, monkeypatch):
    use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    asked = []

    def fail(d, host):
        asked.append(host)
        return "too many certificates already issued"
    now = time.time() + 5
    pfctl.tick(data, now=now, get_cert=fail)
    assert state(data)["cert"] == {"at": now, "error": "too many certificates already issued", "ok": False}
    pfctl.tick(data, now=now + 600, get_cert=fail)
    assert len(asked) == 1
    pfctl.tick(data, now=now + pfctl.RETRY_SECONDS + 1, get_cert=fail)
    assert len(asked) == 2


def test_tick_retries_at_once_after_new_settings(data, monkeypatch):
    use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    asked = []
    pfctl.tick(data, now=time.time() - 60, get_cert=lambda d, h: asked.append(h) or "failed")
    configure(data, DUCK)                                          # saved again: dns.json is newer
    pfctl.tick(data, get_cert=lambda d, h: asked.append(h) or "failed")
    assert len(asked) == 2


def test_tick_needs_the_name_before_a_certificate(data, monkeypatch):
    use(monkeypatch, FakeDuck("KO"))
    configure(data, DUCK)
    pfctl.tick(data, get_cert=lambda d, h: pytest.fail("no certificate without the name"))
    assert not state(data)["dns"]["ok"] and "DuckDNS refused" in state(data)["dns"]["error"]


def test_the_name_points_home_only_while_the_port_is_open(data, monkeypatch):
    fake = use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    live = data / "portforward/dns.live"
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))      # setting up: not opened yet
    assert fake.calls[-1].get("clear") == "true" and "ip" not in fake.calls[-1]
    assert state(data)["dns"] == {"ok": True, "parked": True, "at": state(data)["dns"]["at"]}
    assert state(data)["cert"]["ok"] and not live.exists()        # the certificate needs only the TXT record
    open_port(data)
    pfctl.tick(data)
    assert fake.calls[-1]["ip"] == "" and json.loads(live.read_text()) == DUCK
    assert state(data)["dns"]["ip"] == "203.0.113.7"
    (data / "portforward/listen").unlink()                        # closed by the owner or the safety switch
    pfctl.tick(data)
    assert fake.calls[-1].get("clear") == "true" and not live.exists() and state(data)["dns"]["parked"]


def test_clear_stops_the_last_name_even_after_it_is_forgotten(data, monkeypatch):
    fake = use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    open_port(data)
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    (data / "portforward/dns.json").unlink()                      # Change: the name and token are forgotten
    assert pfctl.main(["clear", str(data)]) == 0
    assert fake.calls[-1] == {"domains": "myshow", "token": DUCK["token"], "verbose": "true", "clear": "true"}
    assert not (data / "portforward/dns.live").exists()
    n = len(fake.calls)
    assert pfctl.main(["clear", str(data)]) == 0 and len(fake.calls) == n   # nothing to clear: no call


def test_clear_failure_keeps_the_record_to_try_again(data, monkeypatch, capsys):
    fake = use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    open_port(data)
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    fake.answer = "KO"
    assert pfctl.main(["clear", str(data)]) == 1
    assert "DuckDNS refused" in capsys.readouterr().err and DUCK["token"] not in capsys.readouterr().err
    assert (data / "portforward/dns.live").exists()


def test_a_changed_name_stops_the_old_one_pointing_here(data, monkeypatch):
    fake = use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    open_port(data)
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    configure(data, dict(DUCK, name="newshow"))
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    domains = [(c["domains"], "clear" in c) for c in fake.calls if "ip" in c or c.get("clear")]
    assert domains[-2:] == [("myshow", True), ("newshow", False)]
    assert json.loads((data / "portforward/dns.live").read_text())["name"] == "newshow"


def test_tick_without_settings(data):
    pfctl.tick(data, get_cert=lambda d, h: pytest.fail("not set up"))
    assert state(data) == {"configured": False}


def test_auth_hook_sets_the_txt_record(data, monkeypatch):
    fake = use(monkeypatch, FakeDuck())
    configure(data, DUCK)
    monkeypatch.setenv("RB_PF_DATA", str(data))
    monkeypatch.setenv("CERTBOT_VALIDATION", "tok3n")
    monkeypatch.setenv("REMOTE_BUTTONS_DNS_WAIT", "0")
    assert pfctl.hook("auth-hook") == 0 and fake.calls[-1]["txt"] == "tok3n"
    assert pfctl.hook("cleanup-hook") == 0 and fake.calls[-1]["clear"] == "true"


def test_certbot_runs_unprivileged_in_the_data_folder(data):
    cmd = pfctl.certbot_command(data, "myshow.duckdns.org")
    assert "--config-dir" in cmd and str(data / "portforward/le") in cmd
    assert "--register-unsafely-without-email" in cmd and "--preferred-challenges" in cmd and "dns" in cmd
    assert not any("sudo" in c for c in cmd)


# The settings page

def test_status(data, monkeypatch):
    configure(data, DUCK)
    use(monkeypatch, FakeDuck())
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    s = pfctl.status(data, 8443)
    assert s["host"] == "myshow.duckdns.org" and s["url"] == "https://myshow.duckdns.org:8443/"
    assert not s["listening"]                                     # apply.sh hasn't opened the port
    (data / "portforward/listen").write_text("8443\n")
    assert pfctl.status(data, 443)["listening"] and pfctl.status(data, 443)["url"] == "https://myshow.duckdns.org/"
    assert DUCK["token"] not in json.dumps(pfctl.status(data, 8443))


def test_status_ignores_the_old_names_state(data, monkeypatch):
    configure(data, DUCK)
    use(monkeypatch, FakeDuck())
    pfctl.tick(data, get_cert=lambda d, h: make_cert(d, h))
    configure(data, dict(DUCK, name="othershow"))
    s = pfctl.status(data, 8443)
    assert s["host"] == "othershow.duckdns.org" and s["dns"] is None and s["cert"] is None


# The HTTPS listener (serve.py)

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_https_listener_serves_the_app_with_the_certificate(data):
    pytest.importorskip("cheroot")
    make_cert(data, "myshow.duckdns.org")
    port = free_port()
    (data / "portforward/listen").write_text(f"{port}\n")

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [f"hello {environ['wsgi.url_scheme']} {environ['REMOTE_ADDR']}".encode()]
    import logging
    threading.Thread(target=serve.https_listener, args=(app, data, logging.getLogger("t"), 0.1), daemon=True).start()
    ctx = ssl.create_default_context(cafile=str(pfctl.cert_paths(data)[0]))
    ctx.check_hostname = False
    for _ in range(50):
        try:
            body = urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=2).read().decode()
            break
        except OSError:
            time.sleep(0.1)
    assert body == "hello https 127.0.0.1"
    with pytest.raises(OSError):                                   # never plain HTTP
        urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read()


def test_https_listener_stays_off_without_the_setting(data):
    import logging
    assert serve.https_listener(None, data, logging.getLogger("t")) is None


# The safety switch and the visitor test

@pytest.mark.parametrize("addr, public", [("203.0.113.7", False), ("8.8.8.8", True), ("192.168.1.20", False),
                                          ("127.0.0.1", False), ("100.101.102.103", False),
                                          ("::ffff:8.8.4.4", True), ("2606:4700::1111", True), ("fe80::1%eth0", False),
                                          (None, False), ("junk", False)])
def test_public_addresses(addr, public):
    assert breaker.is_public(addr) is public


# apply.sh as root

@pytest.fixture
def pf(fpp):
    def conf(**kv):
        (fpp.media / "config/plugin.fpp-remote-buttons").write_text("".join(f'{k} = "{v}"\n' for k, v in kv.items()))
    fpp.conf = conf
    fpp.pf_dir = fpp.data / "portforward"
    fpp.pf_dir.mkdir(parents=True)
    fpp.log = lambda: (fpp.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    return fpp


def test_apply_opens_the_port_and_restarts_the_button_page(pf):
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward", RemoteButtonsPF="1", RemoteButtonsPFPort="9443")
    pf.run("apply.sh")
    assert (pf.pf_dir / "listen").read_text().strip() == "9443"
    assert "systemctl restart fpp-remote-buttons.service" in pf.systemctl()
    assert "port forwarding on: HTTPS on port 9443" in pf.log()


def test_apply_never_writes_through_a_planted_link(pf, tmp_path):
    """The data folder and the log are fpp's, and the button page (fpp) can write there. A link
    planted there must not lead apply.sh (root) to another file: it replaces the link instead."""
    victim = tmp_path / "system-file"
    victim.write_text("keep me\n")
    (pf.pf_dir / "listen").symlink_to(victim)
    log = pf.media / "logs/plugin-fpp-remote-buttons.log"
    log.unlink(missing_ok=True)
    log.symlink_to(victim)
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward", RemoteButtonsPF="1", RemoteButtonsPFPort="9443")
    assert pf.run("apply.sh").returncode == 0
    assert victim.read_text() == "keep me\n"
    assert not (pf.pf_dir / "listen").is_symlink() and (pf.pf_dir / "listen").read_text().strip() == "9443"
    assert not log.is_symlink() and "port forwarding on" in log.read_text()


@pytest.mark.parametrize("port", ["80", "8098", "junk", "70000"])
def test_apply_refuses_odd_ports(pf, port):
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward", RemoteButtonsPF="1", RemoteButtonsPFPort=port)
    pf.run("apply.sh")
    assert (pf.pf_dir / "listen").read_text().strip() == "8443"


@pytest.mark.parametrize("why, settings, tripped", [
    ("turned off", {"RemoteButtonsPF": "0"}, False),
    ("another way in", {"RemoteButtonsAccess": "tailscale"}, False),
    ("safety switch", {}, True),
])
def test_apply_closes_the_port(pf, why, settings, tripped):
    base = dict(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward", RemoteButtonsPF="1")
    pf.conf(**base)
    pf.run("apply.sh")
    (pf.data / "breaker.json").write_text(json.dumps({"tripped": tripped}))
    pf.conf(**{**base, **settings})
    pf.run("apply.sh")
    assert not (pf.pf_dir / "listen").exists(), why
    assert pf.systemctl().count("systemctl restart fpp-remote-buttons.service") == 2, why
    if tripped:
        assert "port forwarding off by the safety switch" in pf.log()


def test_apply_runs_the_timer_only_while_chosen_and_set_up(pf):
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")
    pf.run("apply.sh")
    assert "systemctl enable --now fpp-remote-buttons-pf.timer" not in pf.systemctl()      # no name yet
    configure(pf.data, DUCK)
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward", RemoteButtonsPFSetup="100")
    pf.run("apply.sh")
    assert "systemctl enable --now fpp-remote-buttons-pf.timer" in pf.systemctl()
    assert "systemctl start --no-block fpp-remote-buttons-pf.service" in pf.systemctl()
    pf.active.touch()
    pf.run("apply.sh")                                                # same setup stamp: not run again
    assert pf.systemctl().count("systemctl start --no-block fpp-remote-buttons-pf.service") == 1
    pf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="home")
    pf.run("apply.sh")
    assert "systemctl disable --now fpp-remote-buttons-pf.timer" in pf.systemctl()


def test_apply_follows_the_port_and_clears_the_name_when_left(pf):
    configure(pf.data, DUCK)
    on = dict(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")
    pf.conf(**on)
    pf.run("apply.sh")
    n = pf.systemctl().count("systemctl start --no-block fpp-remote-buttons-pf.service")
    pf.conf(**on, RemoteButtonsPF="1")                               # Open the port: the name points home at once
    pf.run("apply.sh")
    assert pf.systemctl().count("systemctl start --no-block fpp-remote-buttons-pf.service") == n + 1
    pf.conf(**on, RemoteButtonsPF="0")                               # Close it: the name is cleared at once
    pf.run("apply.sh")
    assert pf.systemctl().count("systemctl start --no-block fpp-remote-buttons-pf.service") == n + 2
    # Turned off (or another way in): the timer stops and the name last pointed here is cleared.
    # (An unusable record: pfctl drops it without calling a DNS service, so nothing reaches the internet.)
    (pf.data / "portforward/dns.live").write_text('{"provider": "none"}')
    pf.active.touch()
    pf.conf(RemoteButtonsEnabled="0", RemoteButtonsAccess="portforward", RemoteButtonsPF="1")
    pf.run("apply.sh")
    assert "systemctl disable --now fpp-remote-buttons-pf.timer" in pf.systemctl()
    assert not (pf.data / "portforward/dns.live").exists()
    assert "the name no longer points at this home" in pf.log()


def test_units_are_sandboxed_to_the_data_folder():
    root = Path(__file__).parents[1] / "systemd"
    service = (root / "fpp-remote-buttons-pf.service.in").read_text()
    assert "User=fpp" in service and "ProtectSystem=strict" in service and "NoNewPrivileges=yes" in service
    assert "ReadWritePaths=@MEDIADIR@/plugindata/fpp-remote-buttons\n" in service
    assert "OnUnitActiveSec=5min" in (root / "fpp-remote-buttons-pf.timer.in").read_text()
    assert os.path.exists(root / "fpp-remote-buttons-pf.timer.in")


# The plugin-list review (FalconChristmas/fpp-data#335), items 7 and 21

class BrokenDuck(FakeDuck):
    """Fails the way requests does: its error text holds the whole URL, token included."""
    def __init__(self, kind="ConnectionError"):
        super().__init__()
        self.kind = kind

    def get(self, url, params=None, timeout=None):
        raise type(self.kind, (Exception,), {})(f"HTTPSConnectionPool: {url}?domains=x&token={params['token']}")


def test_duckdns_errors_never_carry_the_token(data, monkeypatch, capsys):
    use(monkeypatch, BrokenDuck())
    configure(data, DUCK)
    pfctl.tick(data, get_cert=lambda d, h: pytest.fail("no certificate without the name"))
    assert state(data)["dns"]["error"] == "Couldn't reach DuckDNS (ConnectionError)."
    monkeypatch.setenv("RB_PF_DATA", str(data))
    monkeypatch.setenv("CERTBOT_VALIDATION", "v")
    assert pfctl.hook("auth-hook") == 1
    assert pfctl.hook("cleanup-hook") == 0
    printed = capsys.readouterr()
    assert DUCK["token"] not in printed.out + printed.err + json.dumps(state(data))
    assert "Couldn't reach DuckDNS" in printed.err


def test_certificate_error_text_never_carries_the_token(data, monkeypatch):
    configure(data, DUCK)
    out = type("R", (), {"returncode": 1, "stdout": "", "stderr": f"failed at token={DUCK['token']}\n"})
    monkeypatch.setattr(pfctl.subprocess, "run", lambda *a, **k: out)
    error = pfctl.get_certificate(data, "myshow.duckdns.org")
    assert DUCK["token"] not in error and "<token>" in error


def test_a_wrong_clock_says_to_check_the_date(data, monkeypatch):
    use(monkeypatch, BrokenDuck("SSLError"))
    configure(data, DUCK)
    pfctl.tick(data, get_cert=lambda d, h: None)
    assert "date and time" in state(data)["dns"]["error"]


def test_https_listener_isnt_held_up_by_connections_that_never_start_tls(data):
    # The plugin-list review (FalconChristmas/fpp-data#335), item 6.
    import logging
    import socket
    pytest.importorskip("cheroot")
    make_cert(data, "myshow.duckdns.org")
    port = free_port()
    (data / "portforward/listen").write_text(f"{port}\n")

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"hello"]

    class Breaker:
        addrs = []

        def hit(self, headers, remote_addr=None):
            self.addrs.append(remote_addr)
    app.breaker = Breaker()
    threading.Thread(target=serve.https_listener, args=(app, data, logging.getLogger("t"), 0.1), daemon=True).start()
    ctx = ssl.create_default_context(cafile=str(pfctl.cert_paths(data)[0]))
    ctx.check_hostname = False
    for _ in range(50):
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=2).read()
            break
        except OSError:
            time.sleep(0.1)
    idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(2)]   # never say anything
    start = time.time()
    assert urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=10).read() == b"hello"
    assert time.time() - start < 4                     # was about 20 seconds (2 x the 10 s socket timeout)
    for s in idle:
        s.close()
    socket.create_connection(("127.0.0.1", port)).close()        # hangs up at once
    try:                                                         # a header over the limit
        urllib.request.urlopen(urllib.request.Request(f"https://127.0.0.1:{port}/", headers={"X-Big": "x" * 20000}),
                               context=ctx, timeout=5)
    except urllib.error.HTTPError as e:
        assert e.code in (413, 431)
    # They all count for the safety switch; the requests that reached the app don't.
    for _ in range(50):
        if len(app.breaker.addrs) >= 4:
            break
        time.sleep(0.1)
    assert app.breaker.addrs == ["127.0.0.1"] * 4


def start_https(data, breaker=None):
    """The HTTPS listener on a free port with a test certificate and a tiny app. (port, TLS context)"""
    import logging
    pytest.importorskip("cheroot")
    make_cert(data, "myshow.duckdns.org")
    port = free_port()
    (data / "portforward/listen").write_text(f"{port}\n")

    def app(environ, start_response):
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"hello"]
    app.breaker = breaker
    threading.Thread(target=serve.https_listener, args=(app, data, logging.getLogger("t"), 0.1), daemon=True).start()
    ctx = ssl.create_default_context(cafile=str(pfctl.cert_paths(data)[0]))
    ctx.check_hostname = False
    for _ in range(50):
        try:
            urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=2).read()
            return port, ctx
        except OSError:
            time.sleep(0.1)
    pytest.fail("the listener didn't start")


def timed_get(port, ctx, timeout=15):
    start = time.time()
    body = urllib.request.urlopen(f"https://127.0.0.1:{port}/", context=ctx, timeout=timeout).read()
    return body, time.time() - start


def test_a_handshake_that_never_finishes_holds_up_nobody_else(data):
    # Item 6: cheroot did handshakes in its one accepting thread, so this one held everyone up for
    # the 3-second handshake limit. Now it waits in its own worker thread.
    import socket
    port, ctx = start_https(data)
    stuck = []
    for _ in range(3):
        s = socket.create_connection(("127.0.0.1", port))
        s.sendall(b"\x16\x03\x01\x00\xc8\x01")        # the start of a ClientHello, then nothing
        stuck.append(s)
    body, took = timed_get(port, ctx)
    assert body == b"hello" and took < 1.0
    for s in stuck:
        s.close()


def test_a_request_trickled_in_is_cut_off_at_the_time_limit(data, monkeypatch):
    import socket
    monkeypatch.setattr(serve, "REQUEST_SECONDS", 2.0)
    port, ctx = start_https(data)
    raw = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port)), server_hostname="myshow.duckdns.org")
    raw.settimeout(10)
    start, closed_at = time.time(), None
    for ch in b"GET / HTTP/1.1\r\nHost: x\r\nX-Slow: " + b"a" * 20:
        try:
            raw.sendall(bytes([ch]))
        except OSError:
            closed_at = time.time()
            break
        time.sleep(0.3)                  # each byte well inside the 10 s per-read timeout
    if closed_at is None:
        try:
            closed_at = time.time() if raw.recv(100) in (b"",) else None
        except OSError:
            closed_at = time.time()
    assert closed_at is not None and closed_at - start < 4    # cut at about 2 s, not left to trickle on
    raw.close()


def test_eight_slow_visitors_dont_keep_a_ninth_out_past_the_limit(data, monkeypatch):
    import socket
    monkeypatch.setattr(serve, "REQUEST_SECONDS", 2.0)
    port, ctx = start_https(data)
    slow = []
    for _ in range(8):                   # one per worker thread: each starts a request and stalls
        s = ctx.wrap_socket(socket.create_connection(("127.0.0.1", port)), server_hostname="myshow.duckdns.org")
        s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n")
        slow.append(s)
    time.sleep(0.3)
    body, took = timed_get(port, ctx)
    assert body == b"hello" and took < 3.5          # served once the stalled ones hit the 2 s limit
    for s in slow:
        s.close()


def test_certbots_own_logs_are_not_kept(data, monkeypatch):
    # Item 9: one log file for the plugin.
    configure(data, DUCK)
    logs = data / "portforward/le-logs"

    def certbot(*a, **k):
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "letsencrypt.log").write_text("debug")
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})
    monkeypatch.setattr(pfctl.subprocess, "run", certbot)
    assert pfctl.get_certificate(data, "myshow.duckdns.org") is None and not logs.exists()


def test_install_keeps_8443_for_a_setup_from_before_the_port_could_change(fpp):
    conf = fpp.media / "config/plugin.fpp-remote-buttons"
    fpp.run("fpp_install.sh")                                  # never set up: nothing saved, a new setup picks one
    assert "RemoteButtonsPFPort" not in (conf.read_text() if conf.exists() else "")
    (fpp.data / "portforward").mkdir(parents=True, exist_ok=True)
    (fpp.data / "portforward/dns.json").write_text('{"provider": "duckdns", "name": "myshow", "token": "x"}\n')
    conf.write_text('RemoteButtonsEnabled = "1"\n')
    fpp.run("fpp_install.sh")
    assert 'RemoteButtonsPFPort = "8443"' in conf.read_text()
    conf.write_text('RemoteButtonsPFPort = "45123"\n')         # an owner's choice is never touched
    fpp.run("fpp_install.sh")
    assert conf.read_text() == 'RemoteButtonsPFPort = "45123"\n'
