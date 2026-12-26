"""The button builder: actions, profiles and links, PINs, alerts, and built-in announcements."""
import json
from datetime import datetime
import re
import sys
import time
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from fake_fpp import FakeFPP  # noqa: E402
from remote_buttons import create_app  # noqa: E402
from remote_buttons.actions import ALLOWED_COMMANDS, is_allowed  # noqa: E402
from remote_buttons.pins import COOKIE, hash_pin  # noqa: E402

ROOT = Path(__file__).parents[1]
OWNER, FAMILY, NEIGHBOR = "o" * 43, "f" * 43, "n" * 43


def settings(fpp_url):
    return {
        "schema": 1, "title": "Test Show", "timezone": "America/New_York",
        "fpp": {"url": fpp_url},
        "buttons": [
            {"id": "radio", "label": "Radio down, please", "color": "#ffd166",
             "action": {"type": "announce", "file": "Show/radio.mp3", "duck": 20}},
            {"id": "radio-aa", "label": "Radio (AA)", "action": {"type": "aa", "slot": 1}},
            {"id": "pause", "label": "Pause", "cooldown": 30,
             "action": {"type": "pause", "minutes": 10, "playlist": "Neighbor_Pause"}},
            {"id": "resume", "label": "Resume", "action": {"type": "resume"}},
            {"id": "white", "label": "Emergency White", "alert": True, "priority": "high",
             "action": {"type": "playlist", "playlist": "Emergency White"}},
            {"id": "soft-stop", "label": "Stop after this song", "action": {"type": "stop", "mode": "graceful"}},
            {"id": "effect", "label": "Snow effect",
             "action": {"type": "command", "command": "Effect Start", "args": ["Snow", 0, 1]}},
        ],
        "profiles": [
            {"id": "owner", "name": "Owner", "buttons": ["radio", "radio-aa", "pause", "resume", "white",
                                                         "soft-stop", "effect"]},
            {"id": "family", "name": "Family", "alert_all": True, "pin": hash_pin("4321"),
             "buttons": ["radio", "pause", "resume", "white", "soft-stop"]},
            {"id": "neighbor", "name": "Neighbor", "buttons": ["radio", "pause"]},
        ],
        "links": [
            {"id": "me", "name": "Me", "profile": "owner", "token": OWNER, "quiet": True},
            {"id": "kim", "name": "Kim", "profile": "family", "token": FAMILY},
            {"id": "lee", "name": "Lee", "profile": "neighbor", "token": NEIGHBOR},
        ],
    }


@pytest.fixture
def fpp():
    fake = FakeFPP(announcement_seconds=1)
    yield fake
    fake.server.shutdown()


@pytest.fixture
def build(fpp, tmp_path):
    def make(change=None):
        cfg = settings(fpp.url)
        cfg["media_dir"] = str(tmp_path)
        (tmp_path / "music" / "Show").mkdir(parents=True, exist_ok=True)
        (tmp_path / "music" / "Show" / "radio.mp3").write_bytes(b"")
        if change:
            change(cfg)
        (tmp_path / "settings.json").write_text(json.dumps(cfg))
        return create_app(tmp_path / "settings.json")
    return make


@pytest.fixture
def app(build):
    return build()


def press(client, button, token=OWNER):
    return client.post(f"/{token}/api/trigger/{button}")


def names(fpp):
    return [c for c, _ in fpp.commands]


def audit(app):
    return [json.loads(x) for x in (app.relay.data / "audit.log").read_text().splitlines()]


def wait_for(check, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.1)
    return False


# Profiles and links

def test_each_profile_sees_only_its_buttons(app, fpp):
    c = app.test_client()
    page = c.get(f"/{NEIGHBOR}/").text
    assert "Radio down, please" in page and "Pause" in page
    assert "Emergency White" not in page and "Snow effect" not in page
    for button in ("white", "effect", "soft-stop", "resume", "nope"):
        assert press(c, button, NEIGHBOR).status_code == 404
    assert fpp.commands == []


def test_button_colors_are_in_the_page(app):
    page = app.test_client().get(f"/{OWNER}/").text
    assert 'button[data-id="radio"] { background: #ffd166; color: #10151c; }' in page
    assert 'button[data-id="pause"] { background: #7a5200; color: #ffffff; }' in page


@pytest.mark.parametrize("change, problem", [
    (lambda c: c["buttons"][0].update(color="red"), "color"),
    (lambda c: c["buttons"][0].update(id="Has Spaces"), "button id"),
    (lambda c: c["profiles"][2]["buttons"].append("ghost"), "unknown buttons"),
    (lambda c: c["links"][2].update(profile="ghost"), "unknown profile"),
    (lambda c: c["links"][2].update(token="short"), "token"),
    (lambda c: c["profiles"][1].update(pin="4321"), "hashed"),
    (lambda c: c["buttons"][6]["action"].update(command="Reboot FPP"), "can't be used"),
    (lambda c: c["buttons"][0]["action"].update(duck=150), "volume"),
    (lambda c: c["buttons"][2]["action"].update(type="teleport"), "unknown action"),
])
def test_bad_settings_are_refused(build, change, problem):
    with pytest.raises(ValueError, match=problem):
        build(change)


# Actions

def test_command_button(app, fpp):
    r = press(app.test_client(), "effect").json
    assert r["ok"] and fpp.commands == [("Effect Start", ["Snow", "0", "1"])]


@pytest.mark.parametrize("name", [
    "Reboot", "Shutdown", "Restart FPPD", "Run Script", "URL", "Switch To Player Mode", "Switch To Remote Mode",
    # these run other commands, so they could reach the ones above
    "If", "Trigger Command Preset", "Trigger Command Preset Slot", "Trigger Command Preset In Future",
    "Trigger Multiple Command Presets", "Trigger Multiple Command Preset Slots", "Set Variable",
    # system and audio setup, hardware pins, test mode
    "AES67 Apply", "Opus RTP Apply", "Pipewire Apply Routing Preset", "Clear Locale Cache", "GPIO", "Test Start",
    # anything a plugin adds, and near-misses of allowed names
    "Some Plugin - Do Anything", "start playlist", "Start Playlist ",
])
def test_commands_outside_the_show_are_refused(name):
    assert not is_allowed(name)


@pytest.mark.parametrize("name", ["Effect Start", "Overlay Model Effect", "Volume Set", "Start Playlist",
                                  "Announcement Assistant - Play", "Outputs Off"])
def test_show_commands_are_allowed(name):
    assert is_allowed(name)


def test_a_refused_command_cant_be_saved(build):
    with pytest.raises(ValueError, match="can't be used behind a link"):
        build(lambda c: c["buttons"][-1]["action"].update(command="If"))


def test_a_refused_command_written_by_hand_isnt_run(app, fpp):
    app.relay.actions["effect"].spec["command"] = "Trigger Command Preset"
    r = press(app.test_client(), "effect").json
    assert not r["ok"] and fpp.commands == []


def with_effect(build, **action):
    def change(cfg):
        cfg["buttons"].append({"id": "sign", "label": "QR sign", "action": {"type": "effect", "effect": "QR Sign", **action}})
        cfg["profiles"][0]["buttons"].append("sign")
    return build(change)


def test_effect_button_on_and_off(build, fpp):
    on = with_effect(build, do="on")
    r = press(on.test_client(), "sign").json
    assert r["ok"] and r["message"] == "QR Sign is on."
    assert fpp.commands == [("Effect Start", ["QR Sign", "", "true", "true", "true", ""])]
    fpp.commands.clear()
    off = with_effect(build, do="off")
    assert press(off.test_client(), "sign").json["message"] == "QR Sign is off."
    assert fpp.commands == [("Effect Stop", ["QR Sign"])]


def test_effect_button_toggles_by_what_fpp_is_running(build, fpp):
    app = with_effect(build)                       # toggle is the default
    c = app.test_client()
    assert press(c, "sign").json["message"] == "QR Sign is on."
    assert "QR Sign" in fpp.effects
    assert press(c, "sign").json["message"] == "QR Sign is off."
    assert fpp.effects == set()
    assert [n for n, _ in fpp.commands] == ["Effect Start", "Effect Stop"]


def test_effect_toggle_matches_a_name_saved_with_its_extension(build, fpp):
    fpp.effects.add("QR Sign")
    app = with_effect(build, effect="QR Sign.eseq")
    assert press(app.test_client(), "sign").json["message"] == "QR Sign is off."


@pytest.mark.parametrize("action, problem", [
    ({"effect": ""}, "effect"), ({"effect": "../x"}, "effects folder"), ({"do": "flip"}, "'on', 'off' or 'toggle'")])
def test_bad_effect_buttons_are_refused(build, action, problem):
    with pytest.raises(ValueError, match=problem):
        with_effect(build, **action)


def test_phone_status_lights_effect_buttons_while_their_effect_runs(build, fpp):
    app = with_effect(build)
    c = app.test_client()
    assert status(c, OWNER)["lit"] == []
    press(c, "sign")
    assert status(c, OWNER)["lit"] == ["sign"]
    fpp.effects.clear()                            # turned off from FPP itself
    assert status(c, OWNER)["lit"] == []
    assert status(c, NEIGHBOR)["lit"] == []        # not one of their buttons
    page = c.get(f"/{OWNER}/").text
    assert "showLit(s.lit" in page and "button.action.effect.lit::before" in page


def test_effect_buttons_are_caution(build):
    assert with_effect(build).relay.actions["sign"].risk == "caution"


def test_settings_page_offers_exactly_the_allowed_commands():
    js = (ROOT / "assets" / "remote-buttons.js").read_text()
    block = js[js.index("var ALLOWED_COMMANDS = ["):js.index("];", js.index("var ALLOWED_COMMANDS"))]
    assert set(re.findall(r"'([^']+)'", block)) == ALLOWED_COMMANDS


def test_settings_page_loads_its_files_with_a_version():
    # FPP loads js/ and css/ by itself, cached for a year with no version, so an update would keep
    # running the old script until a hard reload. content.php loads them with the file's mtime.
    assert not (ROOT / "js").exists() and not (ROOT / "css").exists()
    page = (ROOT / "content.php").read_text()
    for name in ("remote-buttons.js", "remote-buttons.css"):
        assert (ROOT / "assets" / name).is_file()
        assert f"rbAsset('{name}')" in page
    assert "&amp;v=' . intval($mtime)" in page


def test_graceful_stop(app, fpp):
    r = press(app.test_client(), "soft-stop").json
    assert r["ok"] and fpp.commands == [("Stop Gracefully", [])]


def test_cooldown(app, fpp):
    c = app.test_client()
    assert press(c, "pause").json["ok"]
    press(c, "resume")
    r = press(c, "pause").json
    assert not r["ok"] and "pressed again in" in r["message"]


# Built-in announcements

def test_announcement_ducks_and_restores(app, fpp):
    r = press(app.test_client(), "radio").json
    assert r["ok"], r
    assert ("Set Slot Volume", ["1", "20"]) in fpp.commands
    assert ("Play Media", ["Show/radio.mp3", "1", "0", "2"]) in fpp.commands
    assert fpp.volume[1] == 20
    assert wait_for(lambda: fpp.volume[1] == 100)
    assert not (app.relay.data / "ducked.json").exists()


def test_announcement_plays_at_its_own_volume(build, fpp):
    """The clip's slot is always set before it plays (100 = as recorded), so it never starts at a
    level FPP kept from another clip or a live test."""
    app = build()
    assert press(app.test_client(), "radio").json["ok"]
    at = fpp.commands.index(("Play Media", ["Show/radio.mp3", "1", "0", "2"]))
    assert fpp.commands[at - 1] == ("Set Slot Volume", ["2", "100"])
    app = build(lambda c: c["buttons"][0]["action"].update(volume=55))
    fpp.commands.clear()
    fpp.media.clear()                                   # the first clip is done
    assert press(app.test_client(), "radio", NEIGHBOR).json["ok"]
    assert ("Set Slot Volume", ["2", "55"]) in fpp.commands


@pytest.mark.parametrize("volume", [-1, 101, "70", True])
def test_announcement_volume_must_be_0_to_100(build, volume):
    with pytest.raises(ValueError, match="volume"):
        build(lambda c: c["buttons"][0]["action"].update(volume=volume))


def test_owner_test_press_can_try_a_volume_before_it_is_saved(app, fpp):
    r = owner_press(app, "radio", json={"volume": 30})
    assert r.json["ok"], r.json
    assert ("Set Slot Volume", ["2", "30"]) in fpp.commands
    fpp.commands.clear()
    fpp.media.clear()                                   # the first clip is done
    assert owner_press(app, "radio", json={"volume": 999}).json["ok"]      # out of range: the saved level
    assert ("Set Slot Volume", ["2", "100"]) in fpp.commands


def test_announcement_waits_its_turn(app, fpp):
    c = app.test_client()
    assert press(c, "radio").json["ok"]
    r = press(c, "radio", NEIGHBOR).json
    assert not r["ok"] and "still playing" in r["message"]
    assert press(c, "radio-aa").json["message"].startswith("Another announcement")


def test_interrupting_announcement(build, fpp):
    app = build(lambda c: c["buttons"][0]["action"].update(busy="interrupt"))
    c = app.test_client()
    assert press(c, "radio").json["ok"]
    assert press(c, "radio").json["ok"]
    assert ("Stop Media Slot", ["2"]) in fpp.commands
    assert wait_for(lambda: fpp.volume[1] == 100)


def test_volume_comes_back_when_the_audio_never_starts(app, fpp):
    fpp.media_works = False
    r = press(app.test_client(), "radio").json
    assert not r["ok"] and "didn't start" in r["message"]
    assert fpp.volume[1] == 100


def test_volume_comes_back_after_a_restart(build, fpp, tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "ducked.json").write_text('{"restore": 90}')
    fpp.volume[1] = 20                    # the relay stopped mid-announcement
    build()
    assert fpp.volume[1] == 90


# PIN

def test_pin_guards_only_caution_buttons(app, fpp):
    c = app.test_client()
    r = press(c, "white", FAMILY)
    assert r.status_code == 403 and r.json["pin_required"]
    assert press(c, "radio", FAMILY).json["ok"]          # safe buttons never ask
    assert press(c, "white").json["ok"]                  # the owner's profile has no PIN
    assert 'class="action playlist lock"' in c.get(f"/{FAMILY}/").text


def test_right_pin_is_remembered(app, fpp):
    c = app.test_client()
    assert c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"}).json["ok"]
    assert press(c, "white", FAMILY).json["ok"]
    assert press(c, "resume", FAMILY).json["ok"]


def test_pin_cookie_only_works_for_its_own_link(build, fpp):
    app = build(lambda c: c["profiles"][2].update(pin=hash_pin("1111"), buttons=["radio", "white"]))
    c = app.test_client()
    c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"})
    assert press(c, "white", NEIGHBOR).json.get("pin_required")


def test_five_wrong_pins_lock_the_link(app, fpp):
    c = app.test_client()
    replies = [c.post(f"/{FAMILY}/api/pin", json={"pin": "0000"}) for _ in range(5)]
    assert [r.status_code for r in replies] == [403] * 4 + [429]
    assert "1 try left" in replies[3].json["message"]
    assert c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"}).status_code == 429   # even the right one
    assert press(c, "white", FAMILY).status_code == 429
    assert press(c, "radio", FAMILY).json["ok"]                                    # safe still works
    locked = [e for e in audit(app) if e["result"] == "locked"]
    assert len(locked) == 1 and locked[0]["alert"] == "high"


def test_no_pin_endpoint_without_a_pin(app):
    assert app.test_client().post(f"/{NEIGHBOR}/api/pin", json={"pin": "1234"}).status_code == 404


# Alerts

def test_alert_rules(app, fpp):
    c = app.test_client()
    c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"})
    press(c, "pause", FAMILY)          # family alerts on any press
    press(c, "resume", FAMILY)
    press(c, "radio", NEIGHBOR)        # neighbor: no alert on this button
    press(c, "white")                  # owner is quiet, even on an alert button
    presses = [e for e in audit(app) if e["action"] not in ("open_page", "pin")]
    assert [(e["who"], e.get("alert")) for e in presses] == [
        ("Kim", "normal"), ("Kim", "normal"), ("Lee", None), ("Me", None)]
    assert presses[0]["profile"] == "family"


def test_secrets_file_supplies_tokens(fpp, tmp_path):
    cfg = settings(fpp.url)
    for link in cfg["links"]:
        link.pop("token")
    cfg["profiles"][1].pop("pin")
    (tmp_path / "settings.json").write_text(json.dumps(cfg))
    (tmp_path / "secrets.json").write_text(json.dumps({
        "tokens": {"me": OWNER, "kim": FAMILY, "lee": NEIGHBOR}, "pins": {"family": hash_pin("4321")}}))
    app = create_app(tmp_path / "settings.json", tmp_path / "secrets.json")
    assert app.test_client().get(f"/{FAMILY}/").status_code == 200
    assert app.relay.needs_pin(app.relay.links[1], "white")


def test_example_settings_load(fpp, tmp_path):
    text = (Path(__file__).parents[1] / "config.example.json").read_text()
    text = text.replace("REPLACE_ME_OWNER", OWNER).replace("REPLACE_ME_NEIGHBOR", NEIGHBOR)
    cfg = json.loads(text.replace("http://127.0.0.1", fpp.url))
    cfg["media_dir"] = str(tmp_path)
    for b in cfg["buttons"]:
        if b["action"]["type"] == "announce":
            (tmp_path / "music" / b["action"]["file"]).parent.mkdir(parents=True, exist_ok=True)
            (tmp_path / "music" / b["action"]["file"]).write_bytes(b"")
    (tmp_path / "settings.json").write_text(json.dumps(cfg))
    app = create_app(tmp_path / "settings.json")
    assert "Ask them to turn the radio down" in app.test_client().get(f"/{NEIGHBOR}/").text


# Fades and FPP's saved mixer level

def show_volumes(fpp):
    return [int(args[1]) for cmd, args in fpp.commands if cmd == "Set Slot Volume" and args[0] == "1"]


def test_announcement_fades_down_and_back_up(app, fpp):
    assert press(app.test_client(), "radio").json["ok"]
    assert wait_for(lambda: fpp.volume[1] == 100)
    levels = show_volumes(fpp)
    down = levels[:levels.index(20) + 1]
    up = levels[levels.index(20):]
    assert len(down) > 3 and down == sorted(down, reverse=True)       # stepped, not one jump
    assert len(up) > 3 and up == sorted(up) and up[-1] == 100


def test_volume_goes_back_to_fpps_saved_mixer_level(build, fpp):
    fpp.saved_levels = {"1": 70, "2": 90}
    app = build()
    assert press(app.test_client(), "radio").json["ok"]
    assert wait_for(lambda: not (app.relay.data / "ducked.json").exists())
    assert fpp.volume[1] == 70 and max(show_volumes(fpp)) == 70


def test_no_fade_when_the_show_is_idle(app, fpp):
    fpp.levels = 0
    assert press(app.test_client(), "radio").json["ok"]
    assert show_volumes(fpp)[0] == 20


# Hourly limit per person

def test_hourly_limit_per_person(build, fpp):
    def limit(c):
        c["profiles"][2]["max_per_hour"] = 2
        c["buttons"][2].pop("cooldown")
    app = build(limit)
    c = app.test_client()
    assert press(c, "pause", NEIGHBOR).json["ok"]
    press(c, "resume")
    assert press(c, "pause", NEIGHBOR).json["ok"]
    press(c, "resume")
    r = press(c, "pause", NEIGHBOR).json
    assert not r["ok"] and "your 2 presses for this hour" in r["message"]
    press(c, "resume")
    assert press(c, "pause").json["ok"]                    # other people aren't limited by it


def test_friendly_wait_times():
    import pytest as _p
    from remote_buttons.relay import wait_text
    assert wait_text(1) == "1 second" and wait_text(45) == "45 seconds" and wait_text(100) == "about 2 minutes"


def test_bad_hourly_limit_is_refused(build):
    import pytest as _p
    with _p.raises(ValueError, match="max_per_hour"):
        build(lambda c: c["profiles"][2].update(max_per_hour=-1))


def test_announcement_without_its_file_is_hidden_and_refused(build, fpp, tmp_path):
    app = build()
    (tmp_path / "music" / "Show" / "radio.mp3").unlink()
    c = app.test_client()
    assert 'data-id="radio"' not in c.get(f"/{OWNER}/").get_data(as_text=True)
    assert press(c, "radio").status_code == 404 and not any(x[0] == "Play Media" for x in fpp.commands)
    (tmp_path / "music" / "Show" / "radio.mp3").write_bytes(b"")
    assert 'data-id="radio"' in c.get(f"/{OWNER}/").get_data(as_text=True)


# The pause (or playlist) button becomes "Resume show now" while what it started is running

def status(c, token):
    return c.get(f"/{token}/api/status").json


def resume(c, button, token=OWNER):
    return c.post(f"/{token}/api/trigger/{button}?resume=1")


def test_a_neighbor_who_can_pause_can_resume(app, fpp):
    c = app.test_client()
    assert status(c, NEIGHBOR)["state"] == "playing"
    assert press(c, "pause", NEIGHBOR).json["ok"]
    assert status(c, NEIGHBOR)["resume_with"] == "pause"      # Lee has no separate Resume button
    assert resume(c, "pause", NEIGHBOR).json["ok"]
    assert fpp.levels == 1 and status(c, NEIGHBOR)["state"] == "playing"
    assert [e["action"] for e in audit(app) if e["who"] == "Lee"][-2:] == ["pause", "resume"]


def test_resuming_never_counts_toward_the_hourly_cap(build, fpp):
    app = build(lambda c: c["profiles"][2].update(max_per_hour=1))
    c = app.test_client()
    assert press(c, "pause", NEIGHBOR).json["ok"]
    for _ in range(3):                                      # resumes are free and need no wait
        resume(c, "pause", NEIGHBOR)
    assert fpp.levels == 1
    app.relay.last_press.clear()                            # past the pause button's own wait
    assert press(c, "pause", NEIGHBOR).json["message"].startswith("You've used your 1 presses")


def test_resume_needs_no_pin(app, fpp):
    c = app.test_client()
    assert press(c, "pause", FAMILY).json["ok"]             # pause is safe: no PIN
    assert resume(c, "pause", FAMILY).json["ok"]


def test_resume_only_from_pause_or_playlist_buttons_this_link_has(app, fpp):
    c = app.test_client()
    press(c, "pause")
    for button in ("radio", "soft-stop"):
        assert resume(c, button).status_code == 404         # not an interrupting button
    assert resume(c, "white", NEIGHBOR).status_code == 404  # not in Lee's profile
    assert fpp.levels == 2


def test_playlist_button_becomes_resume_only_for_people_who_can_start_it(app, fpp):
    c = app.test_client()
    assert press(c, "white").json["ok"]
    assert status(c, OWNER)["resume_with"] == "white"
    assert status(c, NEIGHBOR) == {"announcing": False, "lit": [], "state": "lights", "can_resume": False, "resume_with": None}
    assert not resume(c, "pause", NEIGHBOR).json["ok"]      # Lee can't turn the owner's lights off
    assert resume(c, "white").json["ok"] and fpp.levels == 1


def test_resume_when_nothing_is_paused_does_nothing(app, fpp):
    c = app.test_client()
    r = resume(c, "pause", NEIGHBOR)
    assert not r.json["ok"] and fpp.commands == []


def test_sample_settings_have_no_separate_resume_button():
    sample = json.loads((ROOT / "sample-settings.json").read_text())
    assert not any(b["action"]["type"] == "resume" for b in sample["buttons"])


# A pause can explain itself with an announcement

def test_pause_plays_its_announcement_once_the_show_is_dark(build, fpp):
    app = build(lambda c: c["buttons"][2]["action"].update(
        then={"type": "announce", "file": "Show/radio.mp3", "duck": 25}))
    c = app.test_client()
    assert press(c, "pause", NEIGHBOR).json["ok"]
    sent = names(fpp)
    assert sent.index("Insert Playlist Immediate") < sent.index("Play Media")   # dark first, then the clip
    assert ("Play Media", ["Show/radio.mp3", "1", "0", "2"]) in fpp.commands


def test_pause_still_pauses_when_its_announcement_file_is_gone(build, fpp):
    app = build(lambda c: c["buttons"][2]["action"].update(
        then={"type": "announce", "file": "Show/deleted.mp3"}))
    c = app.test_client()
    assert press(c, "pause", NEIGHBOR).json["ok"]
    assert "Play Media" not in names(fpp) and fpp.levels == 2


def test_pause_announcement_must_be_an_announcement(build):
    with pytest.raises(ValueError, match="announcement"):
        build(lambda c: c["buttons"][2]["action"].update(then={"type": "stop", "mode": "now"}))


def test_sample_pause_explains_the_break():
    sample = json.loads((ROOT / "sample-settings.json").read_text())
    pause = next(b for b in sample["buttons"] if b["action"]["type"] == "pause")
    assert pause["action"]["then"]["file"] == "fpp-remote-buttons-show-break.mp3"
    assert (ROOT / "audio/show-break.mp3").is_file()


def test_at_least_one_profile_is_required(build):
    with pytest.raises(ValueError, match="at least one profile"):
        build(lambda c: (c["profiles"].clear(), c["links"].clear()))


def test_cloudflare_visitor_address_is_used_only_from_the_local_tunnel(app, fpp):
    c = app.test_client()
    c.post(f"/{NEIGHBOR}/api/trigger/radio", headers={"Cf-Connecting-IP": "203.0.113.9"})          # via the tunnel
    c.post(f"/{NEIGHBOR}/api/trigger/radio", headers={"Cf-Connecting-IP": "203.0.113.9"},
           environ_base={"REMOTE_ADDR": "192.168.1.50"})                                         # faked on the LAN
    ips = [e["ip"] for e in audit(app) if e["action"] == "radio"]
    assert ips == ["203.0.113.9", "192.168.1.50"]


def test_port_forwarding_test_page_and_last_visit(app):
    """The owner's phone test for port forwarding: open only while a test is pending, never naming the
    plugin; the first visit from the internet is noted and closes it for good (until Test again)."""
    pf = app.relay.data / "portforward"
    pf.mkdir(exist_ok=True)
    c = app.test_client()
    assert c.get("/rb-test", environ_base={"REMOTE_ADDR": "8.8.8.8"}).status_code == 404     # port forwarding off
    (pf / "last-visit").unlink(missing_ok=True)
    (pf / "listen").write_text("8443\n")
    r = c.get("/rb-test", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    # A router that loops its own address back inside: the page says this proves nothing yet.
    assert r.status_code == 200 and b"Not tested yet" in r.data and b"Wi-Fi off" in r.data
    assert not (pf / "last-visit").exists()                       # the home network doesn't count
    r = c.get("/rb-test", environ_base={"REMOTE_ADDR": "8.8.8.8"})
    assert r.status_code == 200 and b"<h1>It works</h1>" in r.data
    assert abs(float((pf / "last-visit").read_text()) - time.time()) < 5
    for page in (r.data, c.get("/rb-test", environ_base={"REMOTE_ADDR": "192.168.1.20"}).data):
        assert b"Remote Buttons" not in page and b"remote" not in page.lower()
    # Tested: a plain "Not found" from now on, to anyone, like an unknown address.
    unknown = c.get("/no-such-page", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    for addr in ("8.8.8.8", "192.168.1.20", "127.0.0.1"):
        again = c.get("/rb-test", environ_base={"REMOTE_ADDR": addr})
        assert again.status_code == 404 and again.data == unknown.data
    (pf / "last-visit").unlink()                                  # Test again
    assert c.get("/rb-test", environ_base={"REMOTE_ADDR": "8.8.8.8"}).status_code == 200


def test_apply_can_tell_the_port_is_this_button_page(app):
    """apply.sh's check: only from this player, with the key the page writes at each start."""
    key = app.owner_key
    c = app.test_client()
    ok = c.get("/rb-owner/alive", headers={"X-Remote-Buttons-Owner": key}, environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert ok.status_code == 200 and ok.data == b"ok\n"
    for headers, addr in (({}, "127.0.0.1"), ({"X-Remote-Buttons-Owner": "wrong"}, "127.0.0.1"),
                          ({"X-Remote-Buttons-Owner": key}, "192.168.1.20"),
                          ({"X-Remote-Buttons-Owner": key, "Cf-Connecting-IP": "8.8.8.8"}, "127.0.0.1")):
        assert c.get("/rb-owner/alive", headers=headers, environ_base={"REMOTE_ADDR": addr}).status_code == 404


def test_internet_visitors_through_a_forwarded_port_count_for_the_safety_switch(app):
    before = len(app.breaker.hits)
    c = app.test_client()
    c.get("/rb-test", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    c.get("/rb-test", environ_base={"REMOTE_ADDR": "8.8.8.8"})
    assert len(app.breaker.hits) == before + 1


# The owner's Trigger button on the Buttons tab

def owner_press(app, button, key=None, **kw):
    headers = {"X-Remote-Buttons-Owner": app.owner_key if key is None else key}
    headers.update(kw.pop("headers", {}))
    return app.test_client().post(f"/rb-owner/trigger/{button}", headers=headers, **kw)


def test_owner_trigger_runs_the_button_and_is_logged(app, fpp):
    r = owner_press(app, "soft-stop")
    assert r.status_code == 200 and r.json["ok"]
    assert fpp.commands == [("Stop Gracefully", [])]
    entry = audit(app)[-1]
    assert entry["who"] == "Owner (test)" and entry["action"] == "soft-stop" and entry["result"] == "ok"
    assert "alert" not in entry                         # tests never send Pushover alerts


def test_owner_trigger_ignores_the_wait_and_doesnt_start_it(app, fpp):
    c = app.test_client()
    assert press(c, "pause").json["ok"]
    press(c, "resume")
    assert owner_press(app, "pause").json["ok"]         # guests would still be waiting
    press(c, "resume")
    app.relay.last_press.clear()
    assert owner_press(app, "pause").json["ok"]
    press(c, "resume")
    assert press(c, "pause").json["ok"]                 # the owner's test didn't start the wait


def test_owner_trigger_can_run_a_button_in_no_profile(build, fpp):
    def orphan(cfg):
        cfg["profiles"][0]["buttons"].remove("effect")
    app = build(orphan)
    assert owner_press(app, "effect").json["ok"]
    assert names(fpp) == ["Effect Start"]


@pytest.mark.parametrize("how", ["no key", "wrong key", "from the network", "through a tunnel",
                                 "through a proxy"])
def test_owner_trigger_is_refused_without_proof(app, fpp, how):
    kw = {"no key": {"key": ""}, "wrong key": {"key": "x" * 43},
          "from the network": {"environ_base": {"REMOTE_ADDR": "192.168.1.50"}},
          "through a tunnel": {"headers": {"Cf-Connecting-IP": "203.0.113.9"}},
          "through a proxy": {"headers": {"X-Forwarded-For": "203.0.113.9"}}}[how]
    assert owner_press(app, "soft-stop", **kw).status_code == 404
    assert fpp.commands == []


def test_owner_trigger_unknown_button(app, fpp):
    r = owner_press(app, "nope")
    assert r.status_code == 404 and not r.json["ok"] and "Save" in r.json["message"]


def test_owner_trigger_sees_settings_saved_a_moment_ago(app, fpp, tmp_path):
    cfg = json.loads((tmp_path / "settings.json").read_text())
    cfg["buttons"].append({"id": "new", "label": "New", "action": {"type": "stop", "mode": "graceful"}})
    (tmp_path / "settings.json").write_text(json.dumps(cfg))
    assert owner_press(app, "new").json["ok"]


def test_owner_key_file_is_private_and_new_each_start(fpp, tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps(settings(fpp.url)))
    first = create_app(tmp_path / "settings.json", data_dir=tmp_path, safety=False)
    key = tmp_path / "owner.key"
    assert key.read_text() == first.owner_key and (key.stat().st_mode & 0o777) == 0o600
    second = create_app(tmp_path / "settings.json", data_dir=tmp_path, safety=False)
    assert key.read_text() == second.owner_key != first.owner_key


# Emergency off

def with_offline(cfg, profile="family"):
    cfg["buttons"].append({"id": "off", "label": "Emergency off", "action": {"type": "offline"}})
    next(p for p in cfg["profiles"] if p["id"] == profile)["buttons"].append("off")


def breaker_state(app):
    path = app.relay.data / "breaker.json"
    return json.loads(path.read_text()) if path.exists() else {}


def test_emergency_off_needs_the_pin_then_takes_the_page_off(build, fpp, monkeypatch):
    from remote_buttons import actions
    monkeypatch.setattr(actions.Offline, "DELAY", 0)
    app = build(with_offline)
    c = app.test_client()
    r = press(c, "off", FAMILY)
    assert r.status_code == 403 and r.json["pin_required"]
    assert not breaker_state(app)
    assert c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"}).json["ok"]
    r = press(c, "off", FAMILY)
    assert r.json["ok"] and "off the internet" in r.json["message"]
    assert wait_for(lambda: breaker_state(app).get("tripped"))
    state = breaker_state(app)
    assert state["manual"] and state["until"] is None and "Kim pressed Emergency off" in state["reason"]
    assert fpp.commands == []                            # the show itself is left alone
    assert audit(app)[-1]["alert"] == "high"              # always alerts


def test_emergency_off_stays_off(build, monkeypatch):
    from remote_buttons import actions
    monkeypatch.setattr(actions.Offline, "DELAY", 0)
    app = build(with_offline)
    c = app.test_client()
    c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"})
    press(c, "off", FAMILY)
    assert wait_for(lambda: breaker_state(app).get("tripped"))
    monkeypatch.setattr(app.breaker, "clock", lambda: time.time() + 7 * 24 * 3600)
    assert app.breaker.sample() is None and breaker_state(app)["tripped"]


def test_emergency_off_waits_for_the_reply_first(build):
    app = build(with_offline)
    c = app.test_client()
    c.post(f"/{FAMILY}/api/pin", json={"pin": "4321"})
    assert press(c, "off", FAMILY).json["ok"]
    assert not breaker_state(app).get("tripped")         # not yet: the reply must get back through the tunnel


def test_emergency_off_only_in_a_profile_with_a_pin(build):
    with pytest.raises(ValueError, match="needs a PIN"):
        build(lambda cfg: with_offline(cfg, "neighbor"))


# Time zone

def test_time_zone_comes_from_fpps_setting(build, fpp):
    fpp.settings["TimeZone"] = "America/Los_Angeles"
    app = build(lambda cfg: cfg.pop("timezone"))
    assert str(app.relay.tz) == "America/Los_Angeles"
    assert "-08:00" in app.relay.now().isoformat() or "-07:00" in app.relay.now().isoformat()


def test_time_zone_skips_a_bad_setting(fpp, monkeypatch):
    from remote_buttons import relay
    from remote_buttons.fpp import FPP
    fpp.settings["TimeZone"] = "Not/AZone"
    monkeypatch.setattr(relay, "Path", lambda p: Path("/nonexistent") / str(p).lstrip("/"))
    assert relay.local_zone(FPP(fpp.url)) is None       # nothing usable: the system's local time


def test_no_time_zone_uses_local_time_not_utc(build, monkeypatch):
    from remote_buttons import relay
    monkeypatch.setattr(relay, "local_zone", lambda fpp=None: None)
    app = build(lambda cfg: cfg.pop("timezone"))
    assert app.relay.tz is None
    assert app.relay.now().utcoffset() == datetime.now().astimezone().utcoffset()


def test_settings_page_opens_on_buttons_once_everything_is_set_up():
    js = (ROOT / "assets" / "remote-buttons.js").read_text()
    start = js[js.index("function openOnButtons"):]
    start = start[:start.index("\n  }\n")]
    for need in ("state.enabled", "state.settings.buttons", "state.links", "state.access !== 'home'", "state.tripped", "tabPicked"):
        assert need in start, need
    # decided as soon as the settings arrive, not after the slow remote status
    assert "refresh().then(function () { openOnButtons(); return loadRemote(); })" in js


def test_buttons_are_reordered_by_dragging_and_profiles_follow():
    js = (ROOT / "assets" / "remote-buttons.js").read_text()
    move = js[js.index("function moveButton"):]
    move = move[:move.index("\n  }\n")]
    # every profile's list (the phone page's order) follows the Buttons tab's order
    assert "draft.profiles.forEach" in move and "p.buttons = order.filter" in move
    assert "handle: '.rb-drag'" in js and "button:not(.rb-drag)" in js and "ArrowUp" in js and "rb-up" not in js


# An effect that goes with another button ("effect" on the button)

def with_button_effect(build, button, **effect):
    def change(cfg):
        if button == "stop-now":
            cfg["buttons"].append({"id": "stop-now", "label": "Stop now", "action": {"type": "stop", "mode": "now"}})
            cfg["profiles"][0]["buttons"].append("stop-now")
        b = next(b for b in cfg["buttons"] if b["id"] == button)
        b["effect"] = {"name": "QR Sign", **effect}
        b.pop("cooldown", None)
    return build(change)


def test_effect_during_an_announcement(build, fpp):
    app = with_button_effect(build, "radio", when="during")
    assert press(app.test_client(), "radio").json["ok"]
    assert "QR Sign" in fpp.effects
    assert wait_for(lambda: "QR Sign" not in fpp.effects, 8)          # off once the clip has played
    assert ("Effect Stop", ["QR Sign"]) in fpp.commands


def test_effect_already_on_is_left_on(build, fpp):
    fpp.effects.add("QR Sign")                                         # e.g. the show's lead-in started it
    app = with_button_effect(build, "radio", when="during")
    assert press(app.test_client(), "radio").json["ok"]
    assert wait_for(lambda: not app.relay.effects.jobs, 8)
    assert "QR Sign" in fpp.effects and not any(n == "Effect Start" for n, _ in fpp.commands)


def test_effect_after_an_announcement(build, fpp):
    app = with_button_effect(build, "radio", when="after")
    assert press(app.test_client(), "radio").json["ok"]
    assert "QR Sign" not in fpp.effects
    assert wait_for(lambda: "QR Sign" in fpp.effects, 8)
    assert wait_for(lambda: not app.relay.effects.jobs, 3)             # left on, nothing left to do


def test_effect_now_turns_off_after_its_minutes(build, fpp):
    app = with_button_effect(build, "radio", when="now", minutes=5)
    assert press(app.test_client(), "radio").json["ok"]
    assert "QR Sign" in fpp.effects
    [job] = app.relay.effects.jobs
    assert job["phase"] == "timer" and 290 < job["off_at"] - time.time() <= 300
    job["off_at"] = 0                                                  # five minutes later
    assert wait_for(lambda: "QR Sign" not in fpp.effects, 3)


def test_effect_while_paused_goes_off_when_the_show_continues(build, fpp):
    app = with_button_effect(build, "pause", when="during")
    c = app.test_client()
    assert press(c, "pause").json["ok"] and "QR Sign" in fpp.effects
    time.sleep(1.5)
    assert "QR Sign" in fpp.effects                                    # still paused
    assert resume(c, "pause").json["ok"]
    assert wait_for(lambda: "QR Sign" not in fpp.effects, 5)


def test_effect_after_a_playlist_ends(build, fpp):
    app = with_button_effect(build, "white", when="after", minutes=10)
    c = app.test_client()
    assert press(c, "white").json["ok"]
    time.sleep(1.5)
    assert "QR Sign" not in fpp.effects
    assert resume(c, "white").json["ok"]
    assert wait_for(lambda: "QR Sign" in fpp.effects, 5)
    assert wait_for(lambda: [j["phase"] for j in app.relay.effects.jobs] == ["timer"], 3)


def test_effect_once_the_show_has_stopped(build, fpp):
    app = with_button_effect(build, "stop-now", when="after")
    assert press(app.test_client(), "stop-now").json["ok"]
    assert wait_for(lambda: "QR Sign" in fpp.effects, 5)


def test_a_press_that_doesnt_work_turns_nothing_on(build, fpp):
    app = with_button_effect(build, "white", when="now")
    c = app.test_client()
    assert press(c, "white").json["ok"]
    fpp.effects.clear()
    r = press(c, "white").json
    assert not r["ok"] and "already on" in r["message"]
    assert "QR Sign" not in fpp.effects


def test_pending_effects_survive_a_restart(build, fpp, tmp_path):
    app = with_button_effect(build, "radio", when="now", minutes=5)
    press(app.test_client(), "radio")
    saved = json.loads((app.relay.data / "effects.json").read_text())
    assert saved[0]["phase"] == "timer" and saved[0]["effect"] == "QR Sign"
    from remote_buttons.effects import EffectKeeper
    again = EffectKeeper(app.relay)                                    # as after a restart
    assert again.jobs == saved


@pytest.mark.parametrize("button, effect, problem", [
    ("effect", {"when": "now"}, "can't go with this kind of button"),
    ("soft-stop", {"when": "during"}, "one of now, after"),
    ("radio", {"when": "during", "minutes": 5}, "only go with 'now' or 'after'"),
    ("radio", {"when": "now", "minutes": 0}, "1-1440"),
    ("radio", {"when": "later"}, "one of during, now, after"),
])
def test_bad_button_effects_are_refused(build, button, effect, problem):
    with pytest.raises(ValueError, match=problem):
        with_button_effect(build, button, **effect)


def test_each_lockout_doubles_the_wait_until_the_right_pin(tmp_path, monkeypatch):
    # Review item 18: 5 guesses every 15 minutes would find a PIN in weeks; with the waits doubling
    # up to a day it takes years. A restart doesn't reset it.
    from remote_buttons import pins
    now = [1_000_000.0]
    monkeypatch.setattr(pins.time, "time", lambda: now[0])
    stored = hash_pin("4321")
    link, profile = {"id": "fam"}, {"pin": stored}
    guard = pins.PinGuard(tmp_path)
    waits = []
    for _ in range(9):
        for _ in range(4):
            assert guard.try_pin(link, profile, "0000")[0] == "wrong"
        outcome, seconds = guard.try_pin(link, profile, "0000")
        assert outcome == "locked_now"
        waits.append(seconds)
        now[0] += seconds + 1
        guard = pins.PinGuard(tmp_path)                    # the button page restarted: still counted
    assert waits[:4] == [900, 1800, 3600, 7200] and waits[-1] == pins.MAX_LOCK_SECONDS
    assert guard.try_pin(link, profile, "4321")[0] == "ok"     # the right PIN starts over
    for _ in range(4):
        guard.try_pin(link, profile, "0000")
    assert guard.try_pin(link, profile, "0000") == ("locked_now", 900)
    assert oct((tmp_path / "pin-lockouts.json").stat().st_mode & 0o777) == "0o600"
