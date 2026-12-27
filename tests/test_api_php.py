"""The owner's API (api.php), run under PHP with FPP's helpers stubbed (tests/php/harness.php)."""
import json
import os
import time
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path[:0] = [str(ROOT), str(Path(__file__).parent)]
from remote_buttons import create_app  # noqa: E402
from remote_buttons.pins import check_pin  # noqa: E402

pytestmark = pytest.mark.skipif(shutil.which("php") is None, reason="PHP is not installed")


@pytest.fixture
def media(tmp_path):
    data = tmp_path / "plugindata" / "fpp-remote-buttons"
    data.mkdir(parents=True)
    (tmp_path / "logs").mkdir()
    (tmp_path / "config").mkdir()
    (tmp_path / "playlists").mkdir()
    shutil.copy(ROOT / "sample-settings.json", data / "settings.json")
    (tmp_path / "music").mkdir()     # the sample announcements' audio
    for name in ("radio-down.mp3", "driveways.mp3"):
        (tmp_path / "music" / f"fpp-remote-buttons-{name}").write_bytes(b"")
    (data / "secrets.json").write_text("{}")
    return tmp_path


def call(media, callback, body=None, server=None, env=None):
    out = subprocess.run(
        ["php", str(ROOT / "tests/php/harness.php"), str(media), str(ROOT), sys.executable,
         callback, json.dumps(body) if body is not None else "", json.dumps(server or {})],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "REMOTE_BUTTONS_TEST_DNS": "", **(env or {})})      # no real DNS lookups
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def data(media, name):
    return json.loads((media / "plugindata/fpp-remote-buttons" / name).read_text())


def add_person(media, link):
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["links"].append(link)
    return call(media, "fppremotebuttonsSaveSettings", {"settings": settings})


def test_fresh_install_state(media):
    s = call(media, "fppremotebuttonsState")
    assert s["ok"] and s["links"] == [] and not s["enabled"] and s["port"] == 8098
    assert not s["pushover"] and s["settings"]["title"] == "Remote Buttons"


def test_state_says_fpps_mode(media):
    assert call(media, "fppremotebuttonsState")["fpp_mode"] == "player"          # FPP didn't say: a player
    assert call(media, "fppremotebuttonsState", env={"TEST_FPP_MODE": "remote"})["fpp_mode"] == "remote"


def test_new_people_get_tokens_made_on_the_server(media):
    s = add_person(media, {"id": "lee", "name": "Lee", "profile": "neighbor", "token": "chosen-by-browser"})
    assert s["ok"], s
    token = s["links"][0]["token"]
    assert len(token) == 43 and token != "chosen-by-browser"
    assert "token" not in json.dumps(data(media, "settings.json"))
    secrets = media / "plugindata/fpp-remote-buttons/secrets.json"
    assert stat.S_IMODE(secrets.stat().st_mode) == 0o600
    # The guest service accepts the link the owner just made.
    d = media / "plugindata/fpp-remote-buttons"
    app = create_app(d / "settings.json", d / "secrets.json", data_dir=d, purge_every=0)
    page = app.test_client().get(f"/{token}/")
    assert page.status_code == 200 and "Please turn your radio down" in page.text


def test_a_page_loaded_before_another_save_cannot_undo_it(media):
    # Two tabs (or two people) load the settings; the first saves, then the second tries to.
    first, second = call(media, "fppremotebuttonsState"), call(media, "fppremotebuttonsState")
    assert first["rev"] and first["rev"] == second["rev"]
    first["settings"]["title"] = "Saved first"
    saved = call(media, "fppremotebuttonsSaveSettings", {"settings": first["settings"], "rev": first["rev"]})
    assert saved["ok"] and saved["rev"] != first["rev"]
    second["settings"]["title"] = "Stale copy"
    r = call(media, "fppremotebuttonsSaveSettings", {"settings": second["settings"], "rev": second["rev"]})
    assert not r["ok"] and r["conflict"] and "changed somewhere else" in r["error"]
    assert data(media, "settings.json")["title"] == "Saved first"
    # After a reload (the new rev), the same change saves; a save without rev (a script) isn't checked.
    again = call(media, "fppremotebuttonsSaveSettings", {"settings": second["settings"], "rev": saved["rev"]})
    assert again["ok"] and data(media, "settings.json")["title"] == "Stale copy"
    assert call(media, "fppremotebuttonsSaveSettings", {"settings": first["settings"]})["ok"]


def test_bad_settings_are_refused_and_nothing_changes(media):
    before = (media / "plugindata/fpp-remote-buttons/settings.json").read_text()
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["buttons"][0]["color"] = "red"
    r = call(media, "fppremotebuttonsSaveSettings", {"settings": settings})
    assert not r["ok"] and "color" in r["error"]
    settings["buttons"][0]["color"] = "#ff0000"
    settings["buttons"].append({"id": "boom", "label": "Boom", "action": {"type": "command", "command": "Reboot"}})
    r = call(media, "fppremotebuttonsSaveSettings", {"settings": settings})
    assert not r["ok"] and "can't be used behind a link" in r["error"]
    assert (media / "plugindata/fpp-remote-buttons/settings.json").read_text() == before


def test_removing_a_person_removes_their_token(media):
    add_person(media, {"id": "lee", "name": "Lee", "profile": "neighbor"})
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["links"] = []
    assert call(media, "fppremotebuttonsSaveSettings", {"settings": settings})["ok"]
    assert data(media, "secrets.json")["tokens"] == {}


def test_new_link_replaces_the_old_one(media):
    old = add_person(media, {"id": "lee", "name": "Lee", "profile": "neighbor"})["links"][0]["token"]
    new = call(media, "fppremotebuttonsResetLink", {"id": "lee"})["links"][0]["token"]
    assert new != old and len(new) == 43
    assert not call(media, "fppremotebuttonsResetLink", {"id": "nobody"})["ok"]


def test_pin_made_in_php_works_in_python(media):
    assert not call(media, "fppremotebuttonsSetPin", {"profile": "family", "pin": "12a4"})["ok"]
    assert not call(media, "fppremotebuttonsSetPin", {"profile": "ghost", "pin": "1234"})["ok"]
    s = call(media, "fppremotebuttonsSetPin", {"profile": "family", "pin": "1234"})
    assert s["pins"] == {"family": True}
    stored = data(media, "secrets.json")["pins"]["family"]
    assert check_pin("1234", stored) and not check_pin("4321", stored)
    assert call(media, "fppremotebuttonsSetPin", {"profile": "family", "pin": ""})["pins"] == {}


def test_pins_survive_saving_settings(media):
    call(media, "fppremotebuttonsSetPin", {"profile": "family", "pin": "1234"})
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["title"] = "Our Show"
    assert call(media, "fppremotebuttonsSaveSettings", {"settings": settings})["pins"] == {"family": True}


def test_pushover_keys(media):
    assert not call(media, "fppremotebuttonsSetPushover", {"user_key": "x", "api_token": "y"})["ok"]
    s = call(media, "fppremotebuttonsSetPushover", {"user_key": "u" * 26 + "ab12", "api_token": "a" * 26 + "9f3c"})
    assert s["pushover"] == {"user": "ab12", "token": "9f3c"}         # only the last 4 characters
    assert not call(media, "fppremotebuttonsSetPushover", {"clear": True})["pushover"]


def test_turning_the_page_on_writes_fpp_plugin_config(media):
    assert not call(media, "fppremotebuttonsSetService", {"enabled": True, "port": 80})["ok"]
    s = call(media, "fppremotebuttonsSetService", {"enabled": True, "port": 8099})
    assert s["enabled"] and s["port"] == 8099
    conf = (media / "config/plugin.fpp-remote-buttons").read_text()
    assert 'RemoteButtonsEnabled = "1"' in conf and 'RemoteButtonsPort = "8099"' in conf


def test_activity_newest_first_and_delete(media):
    log = media / "plugindata/fpp-remote-buttons/audit.log"
    log.write_text('{"time": "2026-12-17T18:00:00-05:00", "who": "Lee"}\n'
                   '{"time": "2026-12-17T19:00:00-05:00", "who": "Kim"}\n')
    assert [e["who"] for e in call(media, "fppremotebuttonsActivity")["entries"]] == ["Kim", "Lee"]
    assert call(media, "fppremotebuttonsClearActivity")["ok"]
    assert call(media, "fppremotebuttonsActivity")["entries"] == []


def test_qr_code(media):
    r = call(media, "fppremotebuttonsQr", {"text": "http://fpp.local:8098/abc/"})
    assert r["ok"] and "<svg" in r["svg"]


def test_log_has_no_secrets(media):
    token = add_person(media, {"id": "lee", "name": "Lee", "profile": "neighbor"})["links"][0]["token"]
    call(media, "fppremotebuttonsSetPin", {"profile": "family", "pin": "1234"})
    call(media, "fppremotebuttonsSetPushover", {"user_key": "u" * 30, "api_token": "a" * 30})
    log = (media / "logs/plugin-fpp-remote-buttons.log").read_text()
    assert token not in log and "1234" not in log and "u" * 30 not in log and "Lee" not in log


def test_pause_playlists_are_made_through_fpps_api_when_missing(media, monkeypatch):
    from fake_fpp import FakeFPP
    fpp = FakeFPP()
    monkeypatch.setenv("TEST_FPP_URL", fpp.url)
    fpp.saved_playlists["fpp-remote-buttons_Pause_10"] = {"name": "kept"}
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["buttons"].append({"id": "pause5", "label": "Pause 5", "action": {
        "type": "pause", "minutes": 5, "playlist": "fpp-remote-buttons_Pause_5"}})
    settings["buttons"].append({"id": "mine", "label": "Mine", "action": {
        "type": "pause", "minutes": 3, "playlist": "My_Own_Dark"}})
    assert call(media, "fppremotebuttonsSaveSettings", {"settings": settings})["ok"]
    made = fpp.saved_playlists["fpp-remote-buttons_Pause_5"]
    assert made["mainPlaylist"][0] == {"type": "pause", "enabled": 1, "playOnce": 0, "duration": 300}
    assert fpp.saved_playlists["fpp-remote-buttons_Pause_10"] == {"name": "kept"}
    assert "My_Own_Dark" not in fpp.saved_playlists
    assert not list((media / "playlists").iterdir())    # never written as files
    fpp.server.shutdown()


# FPP's own /api/plugin/:RepoName/... routes are matched before a plugin's (www/api/index.php).
FPP_RESERVED = {"icon", "page", "privacy", "releaseNotes", "settings", "updates", "upgrade"}


def test_endpoints_avoid_fpp_reserved_names():
    import re
    text = (ROOT / "api.php").read_text()
    endpoints = re.findall(r"array\('(?:GET|POST|PUT|DELETE)', '([^']+)'", text)
    assert endpoints and not {e.split("/")[0] for e in endpoints} & FPP_RESERVED
    js = (ROOT / "assets/remote-buttons.js").read_text()
    used = set(re.findall(r"call\('(?:GET|POST)', '([^']+)'", js))
    assert used <= set(endpoints), used - set(endpoints)


def test_test_alert_without_keys(media):
    r = call(media, "fppremotebuttonsTestPushover")
    assert not r["ok"] and "keys first" in r["error"]
    assert "Traceback" not in (media / "logs/plugin-fpp-remote-buttons.log").read_text() if (media / "logs/plugin-fpp-remote-buttons.log").exists() else True


def test_remote_status_without_tailscale(media, monkeypatch):
    monkeypatch.setenv("REMOTE_BUTTONS_TAILSCALE", str(media / "no-such-tailscale"))
    r = call(media, "fppremotebuttonsRemote")
    assert r["ok"] and r["installed"] in (True, False) and r["funnel"]["on"] is False
    assert r["want"] == {"install": False, "funnel": False, "cf_install": False, "cloudflare": False,
                         "portforward": False, "access": "", "home": "open"}
    assert r["portforward"]["configured"] is False and r["portforward"]["port"] == 8443
    assert r["cloudflare"]["on"] is False and r["cloudflare"]["token"]["saved"] is False


def test_remote_actions_write_only_known_settings(media):
    for action, line in (("home-close", 'RemoteButtonsHomeNetwork = "closed"'),
                         ("home-open", 'RemoteButtonsHomeNetwork = "open"'),
                         ("funnel-on", 'RemoteButtonsFunnel = "1"'),
                         ("funnel-off", 'RemoteButtonsFunnel = "0"'),
                         ("ts-use-remote", 'RemoteButtonsTailscaleUse = "remote"'),
                         ("ts-use-buttons", 'RemoteButtonsTailscaleUse = "buttons"')):
        assert call(media, "fppremotebuttonsRemoteAction", {"action": action})["ok"]
        assert line in (media / "config/plugin.fpp-remote-buttons").read_text()
    import re
    for action, name in (("connect", "TailscaleConnect"), ("install", "TailscaleInstall"), ("cf-install", "CloudflareInstall"),
                         ("ts-update", "TailscaleUpdate"), ("cf-update", "CloudflareUpdate")):
        call(media, "fppremotebuttonsRemoteAction", {"action": action})       # once per click: a new number each time
        assert re.search(rf'RemoteButtons{name} = "\d{{9,}}"', (media / "config/plugin.fpp-remote-buttons").read_text()), action
    visit = media / "plugindata/fpp-remote-buttons/portforward/last-visit"
    visit.parent.mkdir(parents=True, exist_ok=True)
    visit.write_text("1798267350\n")
    assert call(media, "fppremotebuttonsRemoteAction", {"action": "pf-retest"})["ok"] and not visit.exists()   # Test again
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "rm -rf /"})
    assert not r["ok"] and r["error"] == "Unknown action."


def test_make_public_resets_the_safety_switch(media):
    d = media / "plugindata/fpp-remote-buttons"
    (d / "breaker.json").write_text('{"tripped": true, "until": null, "trips": [1, 2]}')
    assert call(media, "fppremotebuttonsRemoteAction", {"action": "funnel-on"})["ok"]
    assert json.loads((d / "breaker.json").read_text()) == {"tripped": False, "trips": []}


def test_choosing_the_way_in(media):
    conf = media / "config/plugin.fpp-remote-buttons"
    call(media, "fppremotebuttonsRemoteAction", {"action": "funnel-on"})
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "use-home"})
    assert r["ok"] and r["want"]["access"] == "home" and r["want"]["funnel"] is False
    assert 'RemoteButtonsFunnel = "0"' in conf.read_text()
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "use-tailscale"})
    assert r["want"]["access"] == "tailscale" and r["want"]["funnel"] is False      # nothing published by choosing


def test_state_says_the_way_in_and_whether_the_safety_switch_tripped(media):
    # The settings page picks its first tab from these, without waiting for the slow remote status.
    s = call(media, "fppremotebuttonsState")
    assert s["access"] == "home" and s["tripped"] is False
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-tailscale"})
    (media / "plugindata/fpp-remote-buttons/breaker.json").write_text('{"tripped": true}')
    s = call(media, "fppremotebuttonsState")
    assert s["access"] == "tailscale" and s["tripped"] is True


def test_examples_note_can_be_dismissed_for_good(media):
    assert call(media, "fppremotebuttonsState")["dismissed"] == {}
    assert call(media, "fppremotebuttonsDismiss", {"what": "examples"})["ok"]
    assert call(media, "fppremotebuttonsState")["dismissed"] == {"examples": True}
    assert not call(media, "fppremotebuttonsDismiss", {"what": "../settings"})["ok"]
    assert data(media, "ui.json") == {"examples": True}
    assert call(media, "fppremotebuttonsDismiss", {"what": "profiles"})["ok"]
    assert call(media, "fppremotebuttonsState")["dismissed"] == {"examples": True, "profiles": True}


# Cloudflare Tunnel on the Remote access tab

CF_TOKEN = __import__("base64").b64encode(json.dumps(
    {"a": "0123abcd", "t": "6ff42ae2-765d-4adf-8112-31c55c1551ef", "s": "c2VjcmV0c2VjcmV0"}).encode()).decode()


def conf(media):
    text = (media / "config/plugin.fpp-remote-buttons").read_text()
    return dict(line.replace('"', "").split(" = ", 1) for line in text.splitlines() if " = " in line)


def test_cloudflare_token_is_taken_from_the_pasted_command_and_never_returned(media):
    r = call(media, "fppremotebuttonsRemoteAction",
             {"action": "cf-token", "token": f"sudo cloudflared service install {CF_TOKEN}"})
    assert r["ok"] and r["cloudflare"]["token"] == {"saved": True, "tunnel": "6ff42ae2-765d-4adf-8112-31c55c1551ef"}
    assert CF_TOKEN not in json.dumps(r)
    token = media / "plugindata/fpp-remote-buttons/cloudflare/token.env"
    assert token.read_text() == f"TUNNEL_TOKEN={CF_TOKEN}\n"
    assert stat.S_IMODE(token.stat().st_mode) == 0o600
    assert "RemoteButtonsCloudflareToken" in conf(media)                 # wakes apply.sh to restart the tunnel


@pytest.mark.parametrize("pasted", ["", "hello", "eyJub3QiOiJhIHRva2VuIn0xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
                                    "TUNNEL_TOKEN=x\nevil=1", CF_TOKEN[:30]])
def test_cloudflare_bad_tokens_are_refused(media, pasted):
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "cf-token", "token": pasted})
    assert not r["ok"] and "tunnel token" in r["error"]
    assert not (media / "plugindata/fpp-remote-buttons/cloudflare/token.env").exists()


def test_one_way_in_at_a_time(media):
    call(media, "fppremotebuttonsRemoteAction", {"action": "funnel-on"})
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-cloudflare"})
    assert conf(media)["RemoteButtonsFunnel"] == "0" and conf(media)["RemoteButtonsAccess"] == "cloudflare"
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-on"})
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-tailscale"})
    assert conf(media)["RemoteButtonsCloudflare"] == "0"
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-on"})
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "use-home"})
    assert conf(media)["RemoteButtonsCloudflare"] == "0" and conf(media)["RemoteButtonsFunnel"] == "0"
    assert r["want"]["access"] == "home"


def test_forgetting_the_token_stops_the_tunnel(media):
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-token", "token": CF_TOKEN})
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-on"})
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "cf-forget"})
    assert not r["cloudflare"]["token"]["saved"] and conf(media)["RemoteButtonsCloudflare"] == "0"


# Port forwarding on the Remote access tab

DUCK_TOKEN = "a7c4d0ad-114e-40ef-ba1d-d217904a50f2"


def test_port_forwarding_name_and_token_are_saved_privately(media):
    r = call(media, "fppremotebuttonsRemoteAction",
             {"action": "pf-dns", "provider": "duckdns", "name": "MyShow.duckdns.org", "token": DUCK_TOKEN})
    assert r["ok"] and r["portforward"]["host"] == "myshow.duckdns.org" and r["portforward"]["configured"]
    assert DUCK_TOKEN not in json.dumps(r)
    saved = media / "plugindata/fpp-remote-buttons/portforward/dns.json"
    assert json.loads(saved.read_text()) == {"provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN}
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    assert "RemoteButtonsPFSetup" in conf(media)                      # wakes apply.sh to check it now
    port = r["portforward"]["port"]                                      # a new setup: a random port, in the address
    assert port != 8443 and r["portforward"]["url"] == f"https://myshow.duckdns.org:{port}/"


@pytest.mark.parametrize("body, error", [
    ({"provider": "duckdns", "name": "my show", "token": DUCK_TOKEN}, "DuckDNS subdomain"),
    ({"provider": "duckdns", "name": "myshow", "token": "secret"}, "token shown at the top"),
    ({"provider": "cloudflare", "name": "example", "token": "x" * 40}, "full name"),
    ({"provider": "cloudflare", "name": "lights.example.com", "token": "x\ny" * 20}, "API token"),
    ({"provider": "../../etc", "name": "a", "token": "b"}, "Choose DuckDNS or Cloudflare"),
])
def test_port_forwarding_bad_settings_are_refused(media, body, error):
    r = call(media, "fppremotebuttonsRemoteAction", dict(body, action="pf-dns"))
    assert not r["ok"] and error in r["error"]
    assert not (media / "plugindata/fpp-remote-buttons/portforward/dns.json").exists()


def test_port_forwarding_is_one_way_in_too(media):
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-portforward"})
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-on"})
    assert conf(media)["RemoteButtonsPF"] == "1" and conf(media)["RemoteButtonsAccess"] == "portforward"
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "use-cloudflare"})
    assert conf(media)["RemoteButtonsPF"] == "0" and not r["want"]["portforward"]
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-portforward"})
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-on"})
    call(media, "fppremotebuttonsRemoteAction", {"action": "use-home"})
    assert conf(media)["RemoteButtonsPF"] == "0"


def test_port_forwarding_forget_closes_the_port(media):
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN})
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-on"})
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-forget"})
    assert not r["portforward"]["configured"] and conf(media)["RemoteButtonsPF"] == "0"
    assert not (media / "plugindata/fpp-remote-buttons/portforward/dns.json").exists()


def fake_ss(tmp_path, ports):
    """A fake `ss -Hltn` listing these TCP ports as in use (PATH for call(env=...))."""
    bin_ = tmp_path / "ss-bin"
    bin_.mkdir(exist_ok=True)
    lines = "".join(f"LISTEN 0 128 0.0.0.0:{p} 0.0.0.0:*\\n" for p in ports)
    (bin_ / "ss").write_text(f"#!/bin/sh\nprintf '{lines}'\n")
    (bin_ / "ss").chmod(0o755)
    return {"PATH": f"{bin_}:{os.environ['PATH']}"}


def test_a_new_port_forwarding_setup_gets_a_random_port(media):
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN})
    port = int(conf(media)["RemoteButtonsPFPort"])
    assert 20000 <= port <= 60000 and not 32320 <= port <= 32330
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "other", "token": DUCK_TOKEN})
    assert int(conf(media)["RemoteButtonsPFPort"]) == port                 # saving the name again keeps it


def test_an_existing_setups_port_is_kept(media):
    (media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsPFPort = "8443"\n')
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN})
    assert conf(media)["RemoteButtonsPFPort"] == "8443" and r["portforward"]["port"] == 8443


def test_changing_the_port(media, tmp_path):
    (media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsPFPort = "8443"\n')
    pf = media / "plugindata/fpp-remote-buttons/portforward"
    pf.mkdir(parents=True)
    (pf / "last-visit").write_text("1700000000\n")
    env = fake_ss(tmp_path, [22, 80, 8098, 8443, 41000])
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-port", "port": 45123}, env=env)
    assert r["ok"] and r["portforward"]["port"] == 45123 and conf(media)["RemoteButtonsPFPort"] == "45123"
    changed = r["portforward"]["port_changed"]
    assert changed["port"] == 45123 and changed["from"] == 8443 and changed["at"] > 1700000000
    assert not (pf / "last-visit").exists()                               # the router test starts over
    for port, error in ((41000, "already uses port 41000"), (8098, "home network port"), (32322, "FPP uses ports"),
                        (443, "from 1025 to 65535"), (0, "from 1025 to 65535"), (70000, "from 1025 to 65535")):
        r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-port", "port": port}, env=env)
        assert not r["ok"] and error in r["error"], (port, r)
    assert conf(media)["RemoteButtonsPFPort"] == "45123"


def test_a_duckdns_name_that_already_points_somewhere_is_confirmed_first(media):
    body = {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN}
    in_use = {"REMOTE_BUTTONS_TEST_DNS": "198.51.100.20"}
    r = call(media, "fppremotebuttonsRemoteAction", body, env=in_use)
    assert r["ok"] is False and "myshow.duckdns.org already points at an address (198.51.100.20)" in r["confirm"]
    assert not (media / "plugindata/fpp-remote-buttons/portforward/dns.json").exists()       # nothing saved yet
    assert call(media, "fppremotebuttonsRemoteAction", dict(body, confirmed=True), env=in_use)["ok"]
    assert call(media, "fppremotebuttonsRemoteAction", body, env=in_use)["ok"]                # this player's own name: no question
    r = call(media, "fppremotebuttonsRemoteAction", dict(body, name="other"), env=in_use)
    assert "confirm" in r


def test_saving_the_same_port_changes_nothing(media):
    (media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsPFPort = "8443"\n')
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-port", "port": 8443})
    assert r["ok"] and r["portforward"]["port_changed"] is None


# Export and import (the plugin's own backup)

PERSON = {"id": "sam", "name": "Sam", "profile": "family", "quiet": False}


def secrets(media):
    return data(media, "secrets.json")


def test_export_leaves_private_data_out_by_default(media):
    add_person(media, PERSON)
    call(media, "fppremotebuttonsSetPin", {"profile": "neighbor", "pin": "4321"})
    call(media, "fppremotebuttonsSetPushover", {"user_key": "u" * 30, "api_token": "t" * 30})
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-token", "token": CF_TOKEN})
    r = call(media, "fppremotebuttonsExport", {})
    text = json.dumps(r["file"])
    assert r["file"]["format"] == "fpp-remote-buttons-export" and r["file"]["private"] is False
    assert "secrets" not in r["file"] and "remote" not in r["file"] and "PRIVATE" not in r["name"]
    assert [p["name"] for p in r["file"]["settings"]["links"]] == ["Sam"]
    for secret in [secrets(media)["tokens"]["sam"], "u" * 30, "pbkdf2_sha256", CF_TOKEN]:
        assert secret not in text


def test_export_with_private_data(media):
    add_person(media, PERSON)
    call(media, "fppremotebuttonsSetPushover", {"user_key": "u" * 30, "api_token": "t" * 30})
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-token", "token": CF_TOKEN})
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN})
    r = call(media, "fppremotebuttonsExport", {"private": True})
    f = r["file"]
    assert f["private"] and r["name"].endswith("-PRIVATE.json")
    assert f["secrets"]["tokens"]["sam"] == secrets(media)["tokens"]["sam"]
    assert f["secrets"]["pushover"]["user_key"] == "u" * 30
    assert f["remote"] == {"cloudflare_token": CF_TOKEN, "dns": {"provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN}}
    assert "exported, with private" in (media / "logs/plugin-fpp-remote-buttons.log").read_text()
    assert CF_TOKEN not in (media / "logs/plugin-fpp-remote-buttons.log").read_text()


def fresh(tmp_path, name):
    """A second player, as freshly installed."""
    other = tmp_path / name
    d = other / "plugindata" / "fpp-remote-buttons"
    d.mkdir(parents=True)
    for sub in ("logs", "config", "playlists", "music"):
        (other / sub).mkdir()
    shutil.copy(ROOT / "sample-settings.json", d / "settings.json")
    (d / "secrets.json").write_text("{}")
    return other


def test_private_import_on_another_player_keeps_every_link(media, tmp_path):
    add_person(media, PERSON)
    call(media, "fppremotebuttonsSetPin", {"profile": "neighbor", "pin": "4321"})
    call(media, "fppremotebuttonsSetPushover", {"user_key": "u" * 30, "api_token": "t" * 30})
    call(media, "fppremotebuttonsRemoteAction", {"action": "cf-token", "token": CF_TOKEN})
    call(media, "fppremotebuttonsRemoteAction", {"action": "pf-dns", "provider": "duckdns", "name": "myshow", "token": DUCK_TOKEN})
    f = call(media, "fppremotebuttonsExport", {"private": True})["file"]
    other = fresh(tmp_path, "other")
    r = call(other, "fppremotebuttonsImport", {"file": f})
    im = r["imported"]
    assert im["people"] == 1 and im["kept"] == 1 and im["new"] == 0 and im["pins"] == 1
    assert im["pushover"] and im["cloudflare"] and im["dns"]
    assert secrets(other)["tokens"] == secrets(media)["tokens"] and secrets(other)["pins"] == secrets(media)["pins"]
    assert (other / "plugindata/fpp-remote-buttons/cloudflare/token.env").read_text() == f"TUNNEL_TOKEN={CF_TOKEN}\n"
    assert json.loads((other / "plugindata/fpp-remote-buttons/portforward/dns.json").read_text())["name"] == "myshow"
    c = conf(other)
    assert c.get("RemoteButtonsCloudflare") != "1" and c.get("RemoteButtonsPF") != "1" and c.get("RemoteButtonsEnabled") != "1"
    assert sorted(im["missing_audio"]) == ["fpp-remote-buttons-driveways.mp3", "fpp-remote-buttons-radio-down.mp3", "fpp-remote-buttons-show-break.mp3"]
    # The imported link opens the same buttons on the new player.
    app = create_app(other / "plugindata/fpp-remote-buttons/settings.json", other / "plugindata/fpp-remote-buttons/secrets.json",
                     safety=False)
    assert app.test_client().get(f"/{secrets(media)['tokens']['sam']}/").status_code == 200


def test_plain_import_keeps_links_this_player_knows_and_makes_the_rest(media, tmp_path):
    add_person(media, PERSON)
    before = secrets(media)["tokens"]["sam"]
    f = call(media, "fppremotebuttonsExport", {})["file"]
    f["settings"]["links"].append({"id": "lee", "name": "Lee", "profile": "neighbor", "quiet": False})
    r = call(media, "fppremotebuttonsImport", {"file": f})            # the same player
    assert r["imported"]["kept"] == 1 and r["imported"]["new"] == 1
    assert secrets(media)["tokens"]["sam"] == before and len(secrets(media)["tokens"]["lee"]) >= 32
    other = fresh(tmp_path, "other")
    r = call(other, "fppremotebuttonsImport", {"file": f})            # a new player: everyone gets a new link
    assert r["imported"]["new"] == 2 and secrets(other)["tokens"]["sam"] != before
    assert not r["imported"]["pushover"] and not r["imported"]["cloudflare"]


@pytest.mark.parametrize("change, error", [
    (lambda f: f.update(format="something-else"), "isn't a Remote Buttons export"),
    (lambda f: f.update(version=2), "newer version"),
    (lambda f: f.pop("settings"), "no settings"),
    (lambda f: f["settings"]["buttons"].append({"id": "x"}), "Nothing was imported"),
])
def test_bad_import_files_change_nothing(media, change, error):
    add_person(media, PERSON)
    f = call(media, "fppremotebuttonsExport", {})["file"]
    settings_before = (media / "plugindata/fpp-remote-buttons/settings.json").read_text()
    secrets_before = secrets(media)
    change(f)
    r = call(media, "fppremotebuttonsImport", {"file": f})
    assert not r["ok"] and error in r["error"]
    assert (media / "plugindata/fpp-remote-buttons/settings.json").read_text() == settings_before
    assert secrets(media) == secrets_before


def test_import_ignores_malformed_private_data(media, tmp_path):
    add_person(media, PERSON)
    f = call(media, "fppremotebuttonsExport", {"private": True})["file"]
    f["secrets"] = {"tokens": {"sam": "short"}, "pins": {"neighbor": "1234"}, "pushover": {"user_key": "x", "api_token": "y"}}
    f["remote"] = {"cloudflare_token": "TUNNEL_TOKEN=x\nevil=1", "dns": {"provider": "duckdns", "name": "../x", "token": "t"}}
    other = fresh(tmp_path, "other")
    im = call(other, "fppremotebuttonsImport", {"file": f})["imported"]
    assert im["new"] == 1 and im["pins"] == 0 and not im["pushover"] and not im["cloudflare"] and not im["dns"]
    assert secrets(other)["tokens"]["sam"] != "short" and "pushover" not in secrets(other)
    assert not (other / "plugindata/fpp-remote-buttons/cloudflare/token.env").exists()


def test_trigger_needs_the_page_on(media):
    r = call(media, "fppremotebuttonsTrigger", {"id": "stop"})
    assert not r["ok"] and "Status tab" in r["error"]
    assert not call(media, "fppremotebuttonsTrigger", {"id": "../x"})["ok"]


def test_trigger_reaches_the_running_service(media):
    """The Trigger button end to end: api.php reads the key the service wrote and the press runs."""
    import socket
    import threading
    from werkzeug.serving import make_server
    from fake_fpp import FakeFPP
    fake = FakeFPP(announcement_seconds=1)
    d = media / "plugindata/fpp-remote-buttons"
    cfg = data(media, "settings.json")
    cfg["fpp"] = {"url": fake.url}
    cfg["media_dir"] = str(media)
    cfg["buttons"].append({"id": "soft", "label": "Soft stop", "action": {"type": "stop", "mode": "graceful"}})
    (d / "settings.json").write_text(json.dumps(cfg))
    app = create_app(d / "settings.json", d / "secrets.json", data_dir=d, safety=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        call(media, "fppremotebuttonsSetService", {"enabled": True, "port": port})
        r = call(media, "fppremotebuttonsTrigger", {"id": "soft"})
        assert r["ok"], r
        assert ("Stop Gracefully", []) in fake.commands
        # From the button editor: an announcement at the slider's level, before it is saved.
        assert call(media, "fppremotebuttonsTrigger", {"id": "radio", "volume": 60})["ok"]
        assert ("Set Slot Volume", ["2", "60"]) in fake.commands
        assert not call(media, "fppremotebuttonsTrigger", {"id": "missing"})["ok"]
        (d / "owner.key").write_text("wrong")
        assert not call(media, "fppremotebuttonsTrigger", {"id": "soft"})["ok"]
    finally:
        server.shutdown()
        fake.server.shutdown()
    log = (media / "logs/plugin-fpp-remote-buttons.log").read_text()
    assert app.owner_key not in log


def test_clip_volume_changes_a_playing_announcement_only(media, monkeypatch):
    """The editor's slider while its test plays: slot 2's level changes at once. With nothing
    playing there, nothing is sent: FPP would keep the level for that slot's next stream."""
    from fake_fpp import FakeFPP
    fake = FakeFPP(announcement_seconds=5)
    monkeypatch.setenv("TEST_FPP_URL", fake.url)
    try:
        r = call(media, "fppremotebuttonsClipVolume", {"volume": 40})
        assert r["ok"] and r["live"] is False and not fake.commands
        fake.run("Play Media", ["fpp-remote-buttons-radio-down.mp3", "1", "0", "2"])
        time.sleep(0.5)
        r = call(media, "fppremotebuttonsClipVolume", {"volume": 40})
        assert r["ok"] and r["live"] is True
        assert fake.commands[-1] == ("Set Slot Volume", ["2", "40"])
        for bad in (-1, 101, "50", True, None):
            assert not call(media, "fppremotebuttonsClipVolume", {"volume": bad})["ok"], bad
    finally:
        fake.server.shutdown()


# Cross-site request forgery

def test_changes_need_the_pages_header(media):
    uri = {"REQUEST_URI": "/api/plugin/fpp-remote-buttons/dismiss"}
    r = call(media, "fppremotebuttonsPost", {"id": "x"}, uri)
    assert r["ok"] is False and "Refused" in r["error"]
    r = call(media, "fppremotebuttonsPost", {"id": "x"}, {**uri, "HTTP_X_REMOTE_BUTTONS": "0"})
    assert r["ok"] is False and "Refused" in r["error"]


def test_the_page_header_lets_changes_through(media):
    r = call(media, "fppremotebuttonsPost", {"id": "welcome"},
             {"REQUEST_URI": "/api/plugin/fpp-remote-buttons/dismiss?x=1", "HTTP_X_REMOTE_BUTTONS": "1"})
    assert "Refused" not in str(r.get("error"))


def test_browsers_cross_site_requests_are_refused_even_with_the_header(media):
    uri = {"REQUEST_URI": "/api/plugin/fpp-remote-buttons/dismiss", "HTTP_X_REMOTE_BUTTONS": "1"}
    for site in ("cross-site", "same-site"):           # same-site: another port on this host
        r = call(media, "fppremotebuttonsPost", {"id": "welcome"}, {**uri, "HTTP_SEC_FETCH_SITE": site})
        assert r["ok"] is False and "another site" in r["error"], site
    for site in ("same-origin", "none"):               # our own page; typed or bookmarked
        r = call(media, "fppremotebuttonsPost", {"id": "welcome"}, {**uri, "HTTP_SEC_FETCH_SITE": site})
        assert "Refused" not in str(r.get("error")), site
    r = call(media, "fppremotebuttonsPost", {"id": "welcome"},
             {"REQUEST_URI": uri["REQUEST_URI"], "HTTP_SEC_FETCH_SITE": "same-origin"})
    assert "Refused" in r["error"]                      # the header is still required


def test_every_post_endpoint_is_guarded():
    import re
    php = (ROOT / "api.php").read_text()
    posts = re.findall(r"array\('POST', '([\w-]+)', '(\w+)'\)", php)
    assert posts and "'callback' => $callback" in php
    for name, fn in posts:                            # each is reachable only through the guard's table
        assert f"'{name}' => '{fn}'" in php, name


def test_turn_back_on_after_a_reinstall(media):
    (media / "plugindata/fpp-remote-buttons/restore-pending").touch()
    assert call(media, "fppremotebuttonsState")["restore_pending"] is True
    r = call(media, "fppremotebuttonsRestore")
    assert r["restore_pending"] is False
    assert "RemoteButtonsRestore" in (media / "config/plugin.fpp-remote-buttons").read_text()


def test_remote_status_is_one_python_process():
    # Review item 23: one Python start, not three (a single-core player pays about a second each).
    code = (ROOT / "api.php").read_text()
    body = code[code.index("function fppremotebuttonsRemote()"):code.index("function fppremotebuttonsCloudflareToken")]
    assert body.count("fppremotebuttonsTool(") == 1 and "remote_buttons.remotestatus" in body
    import subprocess, sys as _sys
    out = subprocess.run([_sys.executable, "-X", "importtime", "-c", "import remote_buttons.tsctl"],
                         capture_output=True, text=True, cwd=ROOT).stderr
    assert "flask" not in out                     # the status checks don't load the web app
