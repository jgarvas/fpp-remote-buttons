"""Bass reduction: FPP's EQ turned down for the show, and always put back."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from fake_fpp import FakeFPP  # noqa: E402
from remote_buttons import create_app  # noqa: E402
from remote_buttons.bass import STRENGTHS, check_option, describe, filter_chains, readiness, song_of  # noqa: E402
from remote_buttons.fpp import FPP  # noqa: E402

OWNER, NEIGHBOR = "o" * 43, "n" * 43


def settings(fpp_url, conf):
    return {
        "schema": 1, "title": "Test Show", "timezone": "America/New_York", "fpp": {"url": fpp_url},
        "eq_conf": str(conf),
        "buttons": [
            {"id": "bass", "label": "Reduce bass", "action": {"type": "bass"}},
            {"id": "bass5", "label": "Reduce bass for 5 min", "action": {"type": "bass", "strength": "strong",
                                                                           "until": "time", "minutes": 5}},
            {"id": "song", "label": "Reduce bass for this song", "action": {"type": "bass", "until": "song"}},
            {"id": "radio", "label": "Radio down, please", "action": {"type": "announce", "file": "radio.mp3"}},
        ],
        "profiles": [
            {"id": "owner", "name": "Owner", "buttons": ["bass", "bass5", "song", "radio"]},
            {"id": "neighbor", "name": "Neighbor", "buttons": ["radio"]},
        ],
        "links": [
            {"id": "me", "name": "Me", "profile": "owner", "token": OWNER, "quiet": True},
            {"id": "lee", "name": "Lee", "profile": "neighbor", "token": NEIGHBOR},
        ],
    }


@pytest.fixture
def fpp():
    fake = FakeFPP(announcement_seconds=1)
    yield fake
    fake.server.shutdown()


@pytest.fixture
def conf(tmp_path):
    return tmp_path / "97-fpp-audio-groups.conf"


@pytest.fixture
def build(fpp, tmp_path, conf):
    def make(change=None, eq=True):
        if eq:
            fpp.setup_eq(conf)
        cfg = settings(fpp.url, conf)
        cfg["media_dir"] = str(tmp_path)
        (tmp_path / "music").mkdir(exist_ok=True)
        (tmp_path / "music" / "radio.mp3").write_bytes(b"")
        if change:
            change(cfg)
        (tmp_path / "settings.json").write_text(json.dumps(cfg))
        app = create_app(tmp_path / "settings.json", safety=False)
        app.relay.is_open = lambda: True
        return app
    return make


def press(app, button, token=OWNER, **query):
    q = "".join(f"?{k}=1" for k in query)
    return app.test_client().post(f"/{token}/api/trigger/{button}{q}").json


def status(app, token=OWNER):
    return app.test_client().get(f"/{token}/api/status").json


def last_bands(fpp):
    return fpp.eq_calls[-1]["bands"]


def is_flat(bands):
    return bands == FakeFPP.FLAT


def wait_for(check, seconds=5):
    deadline = time.time() + seconds
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.1)
    return False


# Is FPP's EQ set up?

def test_readiness_explains_each_missing_step(fpp, conf):
    f = FPP(fpp.url)
    r = readiness(f, conf)
    assert not r["ready"] and "Advanced mode" in r["reason"] and not r["steps"]["advanced"]
    fpp.setup_eq(conf, enabled=False)
    r = readiness(f, conf)
    assert "No sound card has its EQ turned on" in r["reason"] and r["steps"]["advanced"]
    fpp.setup_eq(conf, applied=False)
    r = readiness(f, conf)
    assert "not applied yet" in r["reason"] and r["steps"]["eq_on"] and not r["steps"]["applied"]
    bands = [dict(b) for b in FakeFPP.FLAT]
    bands[0]["type"] = "bq_peaking"
    fpp.setup_eq(conf, bands=bands)
    assert "isn't a low shelf" in readiness(f, conf)["reason"]
    fpp.setup_eq(conf)
    fpp.sinks = {}
    r = readiness(f, conf)
    assert "isn't running its EQ" in r["reason"] and r["steps"]["applied"] and not r["steps"]["running"]
    fpp.setup_eq(conf)
    r = readiness(f, conf)
    assert r["ready"] and all(r["steps"].values())
    assert r["cards"] == [{"group": 1, "card": "S3", "name": "Sound Blaster Play! 3", "channels": 2,
                           "node": "fpp_fx_g1_s3", "mid": True, "index": "49"}]


def test_filter_chains_reads_fpps_generated_config():
    text = (Path(__file__).parent / "pipewire-groups-sample.conf").read_text()
    chains = filter_chains(text)
    assert chains["fpp_alsa_headphones"] == {"node": "fpp_fx_g1_headphones", "eq": {}}
    assert chains["fpp_alsa_s3"]["node"] == "fpp_fx_g1_s3"
    assert chains["fpp_alsa_s3"]["eq"] == {0: "bq_lowshelf", 1: "bq_peaking", 2: "bq_peaking", 3: "bq_peaking",
                                           4: "bq_highshelf"}


def test_strength_names_carry_their_settings():
    assert describe("light") == "Light (-18 dB below 100 Hz)"
    assert describe("strong") == "Strong (-30 dB below 200 Hz, -12 dB at 250 Hz)"
    assert list(STRENGTHS) == ["light", "medium", "strong"]


# A bass button

def test_bass_button_turns_the_bass_down_and_back(build, fpp):
    app = build()
    r = press(app, "bass")
    assert r["ok"] and r["message"] == "Bass reduced (light) until someone restores it."
    call = fpp.eq_calls[-1]
    assert (call["groupId"], call["cardId"], call["channels"]) == (1, "S3", 2)
    assert call["bands"][0] == {"type": "bq_lowshelf", "freq": 100, "gain": -18, "q": 0.7}
    assert call["bands"][1:] == FakeFPP.FLAT[1:]           # only the bass band changes
    s = status(app)
    assert s["bass"] == {"strength": "light", "until": "restore", "button": "bass", "source": "press",
                         "left": None, "restore_with": "bass"}
    r = press(app, "bass", restore_bass=1)
    assert r == {"ok": True, "message": "Normal bass is back."}
    assert is_flat(last_bands(fpp))                          # the owner's saved EQ, as it was
    assert "bass" not in status(app)
    log = [json.loads(x) for x in (app.relay.data / "audit.log").read_text().splitlines()]
    assert [e["action"] for e in log] == ["bass", "bass-restore"]


def test_strong_also_turns_down_the_next_band(build, fpp):
    app = build()
    assert press(app, "bass5")["ok"]
    bands = last_bands(fpp)
    assert bands[0]["freq"] == 200 and bands[0]["gain"] == -30
    assert bands[1] == {"type": "bq_peaking", "freq": 250, "gain": -12, "q": 1}


def test_restore_puts_back_the_owners_own_eq(build, fpp, conf):
    mine = [dict(b) for b in FakeFPP.FLAT]
    mine[0]["gain"], mine[3]["gain"] = 3, -2
    app = build(eq=False)
    fpp.setup_eq(conf, bands=mine)
    assert press(app, "bass")["ok"]
    assert last_bands(fpp)[0]["gain"] == -18 and last_bands(fpp)[3]["gain"] == -2
    press(app, "bass", restore_bass=1)
    assert last_bands(fpp) == mine


def test_a_timed_reduction_ends_by_itself(build, fpp):
    app = build()
    assert press(app, "bass5")["message"] == "Bass reduced (strong) for 5 minutes."
    assert 295 <= status(app)["bass"]["left"] <= 300
    keeper = app.relay.bass
    keeper.active["off_at"] = time.time() - 1
    keeper.step()
    assert keeper.state() is None and is_flat(last_bands(fpp))


def test_until_the_song_ends(build, fpp):
    app = build()
    assert press(app, "song")["message"] == "Bass reduced (light) until this song ends."
    assert status(app)["bass"]["left"] == 90                 # FPP's count for the song
    keeper = app.relay.bass
    keeper.step()
    assert keeper.state() is not None
    fpp.sequence = "Silent Night.fseq"
    keeper.step()
    assert keeper.state() is None and is_flat(last_bands(fpp))


def test_until_the_song_ends_needs_a_song(build, fpp):
    app = build()
    fpp.levels = 0
    assert press(app, "song") == {"ok": False, "message": "No song is playing right now."}
    assert fpp.eq_calls == []


def test_another_bass_button_replaces_the_reduction(build, fpp):
    app = build()
    press(app, "bass")
    press(app, "bass5")
    s = status(app)["bass"]
    assert s["button"] == "bass5" and s["restore_with"] == "bass5" and s["until"] == "time"
    assert last_bands(fpp)[0]["gain"] == -30
    assert len(fpp.eq_calls) == 2                            # straight from one to the other, no blip


def test_bass_buttons_are_hidden_until_fpps_eq_is_set_up(build, fpp):
    app = build(eq=False)
    page = app.test_client().get(f"/{OWNER}/").text
    assert "Reduce bass" not in page and "Radio down" in page
    assert app.test_client().post(f"/{OWNER}/api/trigger/bass").status_code == 404


def test_fpp_refusing_the_change_is_an_error(build, fpp):
    app = build()
    fpp.eq_status = "NOT_RUNNING"
    r = app.test_client().post(f"/{OWNER}/api/trigger/bass")
    assert r.status_code == 502 and not r.json["ok"]
    assert app.relay.bass.state() is None


def test_restore_needs_a_bass_button_or_the_one_that_turned_it_on(build, fpp):
    app = build()
    press(app, "bass")
    # Lee has no bass button: nothing to restore with, and no way to.
    assert status(app, NEIGHBOR)["bass"]["restore_with"] is None
    assert press(app, "radio", NEIGHBOR, restore_bass=1)["message"] == "Bass is already back to normal."
    assert app.relay.bass.state() is not None


def test_fpps_audio_restarting_ends_the_reduction(build, fpp):
    app = build()
    press(app, "bass")
    calls = len(fpp.eq_calls)
    fpp.sinks["fpp_fx_g1_s3"] = 77                          # new nodes: FPP's audio restarted
    keeper = app.relay.bass
    keeper.node_checked = 0
    keeper.step()
    assert keeper.state() is None and len(fpp.eq_calls) == calls   # FPP's own EQ is back already


def test_a_restart_of_the_page_keeps_the_reduction_and_its_timer(build, fpp):
    app = build()
    press(app, "bass5")
    again = build()                                          # same data folder, a new start
    s = again.relay.bass.state()
    assert s["button"] == "bass5" and 290 <= s["left"] <= 300


def test_stopping_the_page_puts_the_bass_back(build, fpp):
    app = build()
    press(app, "bass")
    app.relay.bass.shutdown()
    assert app.relay.bass.state() is None and is_flat(last_bands(fpp))
    assert not (app.relay.data / "bass.json").exists()


def test_the_safety_switch_puts_the_bass_back(build, fpp):
    app = build()
    press(app, "bass")
    app.system_alert("Buttons taken off the internet", "Heavy traffic.")
    assert app.relay.bass.state() is None and is_flat(last_bands(fpp))


def test_emergency_off_puts_the_bass_back(build, fpp, monkeypatch):
    app = build()
    press(app, "bass")
    app.relay.cut_off("test", 0)
    assert wait_for(lambda: app.relay.bass.state() is None)
    assert is_flat(last_bands(fpp))


def test_restore_waits_for_fpp_if_it_cant_be_reached(build, fpp):
    app = build()
    press(app, "bass")
    fpp.broken = True
    assert app.relay.bass.restore("test")
    assert app.relay.bass.active.get("restoring") == "test"
    fpp.broken = False
    app.relay.bass.step()
    assert app.relay.bass.state() is None and is_flat(last_bands(fpp))


def test_the_owners_trigger_is_a_real_press(build, fpp):
    app = build()
    result, message = app.relay.test_press("bass5")
    assert result == "ok" and message == "Bass reduced (strong) for 5 minutes."
    assert 298 <= app.relay.bass.state()["left"] <= 300
    # On the phone, the same button is now "Restore normal bass".
    assert status(app)["bass"]["restore_with"] == "bass5"


def test_the_owners_trigger_restores_like_the_phone(build, fpp):
    app = build()
    app.relay.test_press("bass")
    assert app.relay.test_press("bass") == ("ok", "Normal bass is back.")
    assert app.relay.bass.state() is None and is_flat(last_bands(fpp))
    # Another bass button replaces the reduction instead of restoring it.
    app.relay.test_press("bass")
    assert app.relay.test_press("bass5")[1] == "Bass reduced (strong) for 5 minutes."
    assert app.relay.bass.state()["button"] == "bass5"


def test_the_owners_trigger_of_an_option_runs_its_full_time(build, fpp):
    app = build(with_option(when="now", strength="medium", until="time", minutes=3))
    assert app.relay.test_press("radio")[0] == "ok"
    assert 178 <= app.relay.bass.state()["left"] <= 180
    # Triggering the announcement button again never restores the bass: it's an announcement
    # (here still playing, so "busy"), as on the phone.
    assert app.relay.test_press("radio")[1] != "Normal bass is back."
    assert app.relay.bass.state() is not None


def test_the_buttons_tab_reads_the_reduction_on_now(build, fpp):
    app = build()
    get = lambda **kw: app.test_client().get("/rb-owner/now", environ_base={"REMOTE_ADDR": kw.get("addr", "127.0.0.1")},
                                             headers={"X-Remote-Buttons-Owner": kw.get("key", app.owner_key)})
    assert get().json == {"ok": True, "bass": None, "resume": None}
    press(app, "bass5")
    active = get().json["bass"]
    assert active["button"] == "bass5" and active["strength"] == "strong" and 298 <= active["left"] <= 300
    assert get(key="wrong").status_code == 404 and get(addr="192.168.1.20").status_code == 404
    assert owner_bass(app, {"restore": True}).json["message"] == "Normal bass is back."
    assert get().json["bass"] is None


# The bass option on other buttons

def with_option(**spec):
    def change(cfg):
        cfg["buttons"][3]["bass"] = spec
    return change


def test_option_now_on_an_announcement(build, fpp):
    app = build(with_option(when="now", strength="medium", until="time", minutes=3))
    assert press(app, "radio")["ok"]
    assert last_bands(fpp)[0]["gain"] == -24
    s = status(app)["bass"]
    assert s["button"] == "radio" and s["restore_with"] == "radio"


def test_option_during_an_announcement(build, fpp):
    app = build(with_option(when="during"))
    assert press(app, "radio")["ok"]
    keeper = app.relay.bass
    assert keeper.state()["until"] == "during"
    assert wait_for(lambda: keeper.state() is None, 8)       # the announcement ended
    assert is_flat(last_bands(fpp))


def test_option_after_an_announcement(build, fpp):
    app = build(with_option(when="after", until="restore"))
    assert press(app, "radio")["ok"]
    keeper = app.relay.bass
    assert keeper.state() is None
    assert wait_for(lambda: keeper.state() is not None, 8)
    assert keeper.state()["button"] == "radio" and last_bands(fpp)[0]["gain"] == -18


def test_option_without_fpps_eq_still_plays_the_announcement(build, fpp):
    app = build(with_option(when="now"), eq=False)
    assert press(app, "radio")["ok"]
    assert fpp.eq_calls == [] and app.relay.bass.state() is None


def test_someone_with_the_announcement_can_restore_its_bass(build, fpp):
    app = build(with_option(when="now"))
    assert press(app, "radio", NEIGHBOR)["ok"]
    assert status(app, NEIGHBOR)["bass"]["restore_with"] == "radio"
    assert press(app, "radio", NEIGHBOR, restore_bass=1)["ok"]
    assert app.relay.bass.state() is None


def test_an_effect_while_the_bass_is_reduced(build, fpp):
    def change(cfg):
        cfg["buttons"][0]["effect"] = {"name": "Turn It Down", "when": "during"}
    app = build(change)
    press(app, "bass")
    app.relay.effects.step()
    assert "Turn It Down" in fpp.effects
    press(app, "bass", restore_bass=1)
    app.relay.effects.step()
    assert "Turn It Down" not in fpp.effects


@pytest.mark.parametrize("button, spec, problem", [
    ("bass", {"when": "now"}, "can't go with this kind of button"),
    ("radio", {"when": "later"}, "one of now, during, after"),
    ("radio", {"when": "during", "until": "song"}, "don't go with 'during'"),
    ("radio", {"strength": "loud"}, "strength is one of light, medium, strong"),
    ("radio", {"until": "time"}, "minutes is 1-1440"),
    ("radio", {"until": "song", "minutes": 3}, "only go with until 'time'"),
    ("radio", {"volume": 3}, "unknown settings: volume"),
])
def test_bad_bass_options_are_refused(build, button, spec, problem):
    def change(cfg):
        next(b for b in cfg["buttons"] if b["id"] == button)["bass"] = spec
    with pytest.raises(ValueError, match=problem):
        build(change)


@pytest.mark.parametrize("action, problem", [
    ({"type": "bass", "strength": "max"}, "strength is one of"),
    ({"type": "bass", "until": "time", "minutes": 0}, "minutes is 1-1440"),
    ({"type": "bass", "until": "forever"}, "until is one of restore, song, time"),
    ({"type": "bass", "file": "x.mp3"}, "unknown settings: file"),
])
def test_bad_bass_buttons_are_refused(build, action, problem):
    def change(cfg):
        cfg["buttons"][0]["action"] = action
    with pytest.raises(ValueError, match=problem):
        build(change)


def test_check_option_defaults():
    check_option({}, "announce")                             # now, light, until restored
    check_option({"when": "during"}, "playlist")


def test_song_of():
    assert song_of({"status": 0}) is None
    assert song_of({"status": 1, "current_sequence": "A.fseq", "current_playlist": {"playlist": "Show", "index": 3}}) == "Show|3|A.fseq"


# The settings page

def owner_bass(app, body, key=None, addr="127.0.0.1"):
    return app.test_client().post("/rb-owner/bass", json=body, environ_base={"REMOTE_ADDR": addr},
                                  headers={"X-Remote-Buttons-Owner": key if key is not None else app.owner_key})


def test_the_owner_tests_a_strength_before_saving(build, fpp):
    app = build()
    r = owner_bass(app, {"strength": "medium"}).json
    assert r == {"ok": True, "message": "Bass reduced (medium) for 10 seconds."}
    assert last_bands(fpp)[0]["gain"] == -24
    assert app.relay.bass.state()["source"] == "test"
    assert owner_bass(app, {"strength": "strong"}).json["ok"]       # another test replaces a test
    assert owner_bass(app, {"restore": True}).json["message"] == "Normal bass is back."
    assert is_flat(last_bands(fpp))


def test_the_owners_test_never_undoes_a_real_reduction(build, fpp):
    app = build()
    press(app, "bass")
    r = owner_bass(app, {"strength": "light"}).json
    assert not r["ok"] and "Restore normal bass first" in r["message"]
    assert app.relay.bass.state()["source"] == "press"


def test_the_owner_route_is_only_for_this_player_with_the_key(build, fpp):
    app = build()
    assert owner_bass(app, {"strength": "light"}, key="wrong").status_code == 404
    assert owner_bass(app, {"strength": "light"}, addr="192.168.1.20").status_code == 404
    assert owner_bass(app, {"strength": "loud"}).status_code == 400
    assert fpp.eq_calls == []


def test_the_owners_test_explains_a_missing_setup(build, fpp):
    app = build(eq=False)
    r = owner_bass(app, {"strength": "light"}).json
    assert not r["ok"] and "Advanced mode" in r["message"]


def test_tool_bass_status(fpp, conf, capsys, monkeypatch):
    import io
    from remote_buttons import tool
    fpp.setup_eq(conf)
    monkeypatch.setattr("remote_buttons.bass.CONF", str(conf))
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"fpp": {"url": fpp.url}})))
    tool.main(["bass-status"])
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["ready"] and out["cards"][0]["name"] == "Sound Blaster Play! 3"
    assert out["strengths"]["light"] == "Light (-18 dB below 100 Hz)"


def test_the_owners_trigger_says_bass_isnt_set_up(build, fpp):
    app = build(eq=False)
    assert app.relay.test_press("bass") == (
        "not_ready", "Bass reduction isn't set up in FPP. Open the setup guide from the checklist on the Status tab.")
    # A button with the bass option still does its own job, just without the bass cut.
    app = build(with_option(when="now"), eq=False)
    assert app.relay.test_press("radio")[0] == "ok" and app.relay.bass.state() is None
