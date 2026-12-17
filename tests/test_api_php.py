"""The owner's API (api.php), run under PHP with FPP's helpers stubbed (tests/php/harness.php)."""
import json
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
    (tmp_path / "music" / "RemoteButtons").mkdir(parents=True)     # the sample announcements' audio
    for name in ("radio-down.mp3", "driveways.mp3"):
        (tmp_path / "music" / "RemoteButtons" / name).write_bytes(b"")
    (data / "secrets.json").write_text("{}")
    return tmp_path


def call(media, callback, body=None):
    out = subprocess.run(
        ["php", str(ROOT / "tests/php/harness.php"), str(media), str(ROOT), sys.executable,
         callback, json.dumps(body) if body is not None else ""],
        capture_output=True, text=True, timeout=60)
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


def test_pause_playlists_are_made_when_missing(media):
    settings = call(media, "fppremotebuttonsState")["settings"]
    settings["buttons"].append({"id": "pause5", "label": "Pause 5", "action": {
        "type": "pause", "minutes": 5, "playlist": "RemoteButtons_Pause_5"}})
    settings["buttons"].append({"id": "mine", "label": "Mine", "action": {
        "type": "pause", "minutes": 3, "playlist": "My_Own_Dark"}})
    (media / "playlists/RemoteButtons_Pause_10.json").write_text('{"name": "kept"}')
    assert call(media, "fppremotebuttonsSaveSettings", {"settings": settings})["ok"]
    made = json.loads((media / "playlists/RemoteButtons_Pause_5.json").read_text())
    assert made["mainPlaylist"][0] == {"type": "pause", "enabled": 1, "playOnce": 0, "duration": 300}
    assert json.loads((media / "playlists/RemoteButtons_Pause_10.json").read_text()) == {"name": "kept"}
    assert not (media / "playlists/My_Own_Dark.json").exists()


# FPP's own /api/plugin/:RepoName/... routes are matched before a plugin's (www/api/index.php).
FPP_RESERVED = {"icon", "page", "privacy", "releaseNotes", "settings", "updates", "upgrade"}


def test_endpoints_avoid_fpp_reserved_names():
    import re
    text = (ROOT / "api.php").read_text()
    endpoints = re.findall(r"array\('(?:GET|POST|PUT|DELETE)', '([^']+)'", text)
    assert endpoints and not {e.split("/")[0] for e in endpoints} & FPP_RESERVED
    js = (ROOT / "js/remote-buttons.js").read_text()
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
                         "portforward": False, "access": ""}
    assert r["portforward"]["configured"] is False and r["portforward"]["port"] == 8443
    assert r["cloudflare"]["on"] is False and r["cloudflare"]["token"]["saved"] is False


def test_remote_actions_write_only_known_settings(media):
    for action, line in (("install", 'RemoteButtonsTailscaleInstall = "1"'),
                         ("funnel-on", 'RemoteButtonsFunnel = "1"'),
                         ("funnel-off", 'RemoteButtonsFunnel = "0"')):
        assert call(media, "fppremotebuttonsRemoteAction", {"action": action})["ok"]
        assert line in (media / "config/plugin.fpp-remote-buttons").read_text()
    call(media, "fppremotebuttonsRemoteAction", {"action": "connect"})
    import re
    assert re.search(r'RemoteButtonsTailscaleConnect = "\d+"', (media / "config/plugin.fpp-remote-buttons").read_text())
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
    assert r["portforward"]["port"] == 8443 and r["portforward"]["url"] == "https://myshow.duckdns.org:8443/"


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


def test_port_forwarding_outside_port(media):
    r = call(media, "fppremotebuttonsRemoteAction", {"action": "pf-port", "outside": 443})
    assert r["ok"] and r["portforward"]["outside_port"] == 443
    assert not call(media, "fppremotebuttonsRemoteAction", {"action": "pf-port", "outside": 0})["ok"]
