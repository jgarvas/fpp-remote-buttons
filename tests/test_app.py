import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import create_app  # noqa: E402
from remote_buttons.fpp import FPPError  # noqa: E402
from remote_buttons.relay import now_playing, up_next  # noqa: E402
from fake_fpp import FakeFPP  # noqa: E402

TOKEN, OTHER = "a" * 43, "b" * 43


@pytest.fixture
def fpp():
    fake = FakeFPP(announcement_seconds=4)
    yield fake
    fake.server.shutdown()


@pytest.fixture
def make(fpp, tmp_path):
    def build():
        text = (Path(__file__).parent / "legacy-config.toml").read_text()
        text = text.replace("http://127.0.0.1", fpp.url).replace("REPLACE_ME_TOO", OTHER).replace("REPLACE_ME", TOKEN)
        (tmp_path / "config.toml").write_text(text)
        app = create_app(tmp_path / "config.toml")
        app.relay.is_open = lambda: True
        return app
    return build


@pytest.fixture
def app(make):
    return make()


def press(app, button, token=TOKEN):
    return app.test_client().post(f"/{token}/api/trigger/{button}")


def audit(app):
    return [json.loads(x) for x in (app.relay.data / "audit.log").read_text().splitlines()]


def names(fpp):
    return [c for c, _ in fpp.commands]


def test_unknown_links_get_404(app, fpp):
    c = app.test_client()
    for path in ("/", "/wrong", "/wrong/", "/wrong/api/status", "/é/", f"/{TOKEN}/nope"):
        assert c.get(path).status_code == 404
    assert press(app, "stop", "wrong").status_code == 404
    assert press(app, "nope").status_code == 404
    assert fpp.commands == []


def test_get_never_triggers(app, fpp):
    assert app.test_client().get(f"/{TOKEN}/api/trigger/stop").status_code == 404   # same as any miss
    assert fpp.commands == []


def test_page(app):
    c = app.test_client()
    assert c.get(f"/{TOKEN}").headers["Location"] == f"{TOKEN}/"
    r = c.get(f"/{TOKEN}/")
    assert "Stop blocking driveways (male voice)" in r.text and "100." not in r.text
    assert r.headers["Referrer-Policy"] == "no-referrer"


def test_announce(app, fpp):
    assert press(app, "driveway").json["ok"]
    assert fpp.commands == [("announce", ["1"])]


def test_no_overlapping_announcements(app, fpp):
    with ThreadPoolExecutor() as pool:             # two people at the same moment
        replies = list(pool.map(lambda b: press(app, b).json, ["radio", "driveway"]))
    assert sorted(r["ok"] for r in replies) == [False, True]
    assert len(fpp.commands) == 1


def test_announcement_that_never_starts(app, fpp):
    fpp.announcements_work = False
    r = press(app, "driveway").json
    assert not r["ok"] and "didn't start" in r["message"]


def test_audit_names_the_person(app, fpp):
    press(app, "driveway")
    press(app, "driveway", OTHER)
    entries = audit(app)
    assert [e["who"] for e in entries] == ["Owner", "Neighbor"]
    assert entries[0]["time"] and TOKEN not in json.dumps(entries)


def test_stop_handles_nested_playlists(app, fpp):
    fpp.levels = 3
    assert press(app, "stop").json["ok"]
    assert fpp.inserted == "Neighbor_Stop" and names(fpp).count("Stop Now") == 3


def test_hours_block_everything_but_stop(app, fpp):
    app.relay.is_open = lambda: False
    assert not press(app, "driveway").json["ok"]
    assert not press(app, "pause").json["ok"]
    assert fpp.commands == []
    assert press(app, "stop").json["ok"]


def state(app, token=TOKEN):
    return app.test_client().get(f"/{token}/api/status").json


def test_status_says_when_an_announcement_is_playing(app, fpp):
    # The phone keeps "Announcement is playing." up while this is true, then clears it.
    fpp.levels = {1: 100}                          # the show is playing
    assert state(app)["announcing"] is False
    assert press(app, "driveway").json["ok"]
    assert state(app)["announcing"] is True
    fpp.audio = (0, 0)                             # the announcement ends
    assert state(app)["announcing"] is False


def test_phone_page_clears_the_message_when_the_announcement_ends(app):
    page = app.test_client().get(f"/{TOKEN}/").text
    assert "clearIfDone(s)" in page and "s.announcing" in page and "follow();" in page


def test_stop_order(app, fpp):
    press(app, "stop")
    assert fpp.commands == [("Stop Now", []),
                            ("Insert Playlist Immediate", ["Neighbor_Stop", "0", "0", "false"]),
                            ("announce", ["3"])]


def test_now_playing(app, fpp):
    assert state(app) == {"announcing": False, "lit": [], "state": "playing", "now_playing": "Jingle Bell Rock", "remaining": 90, "next": ""}
    assert now_playing({"current_sequence": "", "current_song": "01 - Song.mp3"}) == "01 - Song"
    assert now_playing({}) == ""                   # between songs


def test_no_hours_section_means_always_open(app):
    del app.relay.is_open
    app.relay.hours = None
    assert app.relay.is_open()


def test_pause(app, fpp):
    assert press(app, "pause").json["ok"]
    assert fpp.commands == [("Insert Playlist Immediate", ["Neighbor_Pause", "0", "0", "false"])]
    assert state(app) == {"announcing": False, "lit": [], "state": "paused", "resume_in": 540, "can_resume": True, "resume_with": "pause"}
    assert not press(app, "pause").json["ok"]      # never nested
    assert len(fpp.commands) == 1


def test_stop_during_pause(app, fpp):
    press(app, "pause")
    assert press(app, "stop").json["ok"]
    assert fpp.inserted == "Neighbor_Stop" and state(app)["state"] == "stopped"


def test_closing_steps_are_never_interrupted(app, fpp):
    press(app, "stop")
    sent = len(fpp.commands)
    for button in ("stop", "pause"):
        assert press(app, button).json["message"]
    assert len(fpp.commands) == sent


def test_stop_still_stops_without_its_playlist(app, fpp):
    fpp.playlists.remove("Neighbor_Stop")
    r = press(app, "stop")
    assert fpp.levels == 0 and not r.json["ok"] and "stopped" in r.json["message"]


def test_pause_when_idle_does_nothing(app, fpp):
    fpp.levels = 0
    assert not press(app, "pause").json["ok"]
    assert fpp.commands == []


def test_private_buttons(app, fpp):
    page = app.test_client().get(f"/{OTHER}/").text
    assert "Resume show now" in page
    for button, label in (("stop", "Stop show for tonight"), ("emergency-white", "Emergency White")):
        assert label not in page and label in app.test_client().get(f"/{TOKEN}/").text
        assert press(app, button, OTHER).status_code == 404
    assert fpp.commands == []


def test_resume_ends_only_the_pause(app, fpp):
    press(app, "pause", OTHER)
    assert press(app, "resume", OTHER).json["ok"]
    assert fpp.levels == 1 and state(app)["state"] == "playing"


def owner_now(app):
    return app.test_client().get("/rb-owner/now", environ_base={"REMOTE_ADDR": "127.0.0.1"},
                                 headers={"X-Remote-Buttons-Owner": app.owner_key}).json


def test_the_owners_trigger_of_a_pause_becomes_resume(app, fpp):
    # The Buttons tab's Trigger is a press like a phone's: while paused, the pause button is
    # "Resume show now" there too, and the tab can see it, with the time left.
    assert owner_now(app) == {"ok": True, "bass": None, "resume": None}
    assert app.relay.test_press("pause")[0] == "ok"
    assert owner_now(app)["resume"] == {"button": "pause", "kind": "paused", "left": 540}
    assert app.relay.test_press("pause") == ("ok", "The show is back on.")
    assert fpp.levels == 1 and state(app)["state"] == "playing"
    assert owner_now(app)["resume"] is None


def test_resume_never_stops_a_running_show(app, fpp):
    assert not press(app, "resume").json["ok"]
    assert fpp.commands == []


def test_emergency_white(app, fpp):
    assert press(app, "emergency-white").json["ok"]
    assert fpp.inserted == "Emergency White"
    assert state(app) == {"announcing": False, "lit": [], "state": "lights", "can_resume": True, "resume_with": "emergency-white"}
    assert state(app, OTHER) == {"announcing": False, "lit": [], "state": "lights", "can_resume": False, "resume_with": None}
    for button in ("resume", "pause"):             # the neighbor can't turn them off
        assert not press(app, button, OTHER).json["ok"]
    assert fpp.inserted == "Emergency White"
    assert press(app, "resume").json["ok"]
    assert fpp.levels == 1 and state(app)["state"] == "playing"


def test_emergency_white_over_a_pause(app, fpp):
    press(app, "pause")
    press(app, "emergency-white")
    assert press(app, "resume").json["ok"]
    assert fpp.levels == 1 and state(app)["state"] == "playing"


def test_emergency_white_when_idle(app, fpp):
    fpp.levels = 0
    assert press(app, "emergency-white").json["ok"]
    assert press(app, "resume").json["ok"]
    assert fpp.levels == 0


def test_pause_without_its_playlist(app, fpp):
    fpp.playlists.remove("Neighbor_Pause")
    assert press(app, "pause").status_code == 502
    assert fpp.commands == []


def test_fpp_down_is_reported_and_logged(app, fpp):
    fpp.broken = True
    r = press(app, "stop")
    assert r.status_code == 502 and not r.json["ok"]
    assert audit(app)[-1]["result"] == "error"
    assert app.test_client().get(f"/{TOKEN}/api/status").json["state"] == "offline"


def test_example_token_is_rejected(tmp_path):
    (tmp_path / "config.toml").write_text(
        (Path(__file__).parent / "legacy-config.toml").read_text())
    with pytest.raises(ValueError):
        create_app(tmp_path / "config.toml")


# What's next: read from the playlist file and FPP's place in it

class Stub:
    def __init__(self, plist):
        self.plist, self.fetches, self.playlist_cache = plist, 0, {}
        self.fpp = self

    def playlist(self, name):
        self.fetches += 1
        if self.plist is None:
            raise FPPError("down")
        return self.plist


SHOW = {"leadIn": [{"type": "both", "sequenceName": "Intro.fseq", "mediaName": "intro.mp3"}],
        "mainPlaylist": [{"type": "both", "sequenceName": "Jingle_Bells.fseq"},
                         {"type": "pause", "duration": 5},
                         {"type": "media", "mediaName": "Silent_Night.mp3"},
                         {"type": "sequence", "sequenceName": "Carol_Of_The_Bells.fseq"}],
        "leadOut": [{"type": "both", "sequenceName": "Goodnight.fseq"}]}


def at(index, **kw):
    return dict({"current_playlist": {"playlist": "Main Show", "index": str(index), "count": "6"},
                 "random": 0, "repeat_mode": 0, "status_name": "playing"}, **kw)


def test_up_next_follows_the_playlist():
    r = Stub(SHOW)
    assert up_next(r, at(1)) == "Jingle Bells"                 # lead-in, then the main show
    assert up_next(r, at(2)) == "Silent Night"                 # looks past a pause
    assert up_next(r, at(5)) == "Goodnight"                    # last song, then the lead-out
    assert up_next(r, at(5, repeat_mode=1)) == "Jingle Bells"  # a repeating show goes round
    assert up_next(r, at(6)) == ""                             # the end
    assert r.fetches == 1                                      # the file is read once a minute


def test_up_next_says_nothing_when_fpp_cannot_know():
    assert up_next(Stub(SHOW), at(2, random=1)) == ""                        # shuffled
    assert up_next(Stub(SHOW), at(2, status_name="stopping gracefully")) == ""
    assert up_next(Stub(SHOW), {"current_playlist": {"playlist": "", "index": "0"}}) == ""
    branch = {"mainPlaylist": [{"type": "both", "sequenceName": "A.fseq"}, {"type": "playlist", "name": "B"}]}
    assert up_next(Stub(branch), at(1)) == ""
    assert up_next(Stub(None), at(1)) == ""                                  # FPP didn't answer


def test_link_codes_never_reach_the_log(app, monkeypatch):
    # The plugin-list review (FalconChristmas/fpp-data#335), item 8: an unexpected error, such as a
    # full SD card when writing the activity log, must not log the person's address.
    import io
    import logging
    from remote_buttons.logsafe import HideLinks
    out = io.StringIO()
    handler = logging.StreamHandler(out)
    handler.addFilter(HideLinks())
    logging.getLogger().addHandler(handler)

    def full(*a, **k):
        raise OSError(f"No space left on device while serving /{TOKEN}/")
    monkeypatch.setattr(app.relay, "audit", full)
    app.testing = False
    try:
        assert app.test_client().get(f"/{TOKEN}/").status_code == 500
    finally:
        logging.getLogger().removeHandler(handler)
    text = out.getvalue()
    assert "error on the" in text and "No space left" in text and TOKEN not in text


def test_the_settings_page_previews_the_same_default_colors():
    # The Buttons tab's preview keeps its own copy of the phone page's default button colors.
    import re
    from remote_buttons.web import DEFAULT_COLORS
    js = (Path(__file__).parent.parent / "assets" / "remote-buttons.js").read_text()
    block = re.search(r"var DEFAULT_COLORS = \{(.*?)\};", js, re.S).group(1)
    assert dict(re.findall(r"(\w+): '(#[0-9a-f]{6})'", block)) == DEFAULT_COLORS
