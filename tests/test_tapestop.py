"""Tape stop: an announcement that slows the show to a stop like a tape, then spins it back up
(or keeps it paused, or stops it). Rendering is checked on its own; the sequence runs against the
fake FPP with a stand-in for ffmpeg."""
import array
import sys
import time
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from test_builder import FAMILY, NEIGHBOR, OWNER, app, build, fpp, owner_press, press, resume, wait_for  # noqa: E402,F401
from remote_buttons import tapestop  # noqa: E402

FAST = {"stop_time": 0.5, "spinup_time": 0.5, "gap": 0, "start_delay": 0, "resume_delay": 0}


def tapestop_button(after="spinup", **tune):
    def change(cfg):
        cfg["buttons"][0]["action"].update(mode="tapestop", after=after, tapestop={**FAST, **tune})
    return change


@pytest.fixture(autouse=True)
def no_ffmpeg(monkeypatch, tmp_path):
    """Silence instead of the song, and a song file where FPP's music folder would have it."""
    monkeypatch.setattr(tapestop, "decode", lambda path, start, seconds:
                        array.array("h", bytes(4 * int(seconds * tapestop.RATE))))
    monkeypatch.setattr(tapestop.shutil, "which", lambda name: "/usr/bin/" + name)
    (tmp_path / "music").mkdir(exist_ok=True)
    (tmp_path / "music" / "Jingle_Bell Rock.mp3").write_bytes(b"")


def names(fpp):
    return [(c, a[0] if a else None) for c, a in fpp.commands]


def played(fpp, clip):
    return any(c == "Play Media" and a[0].endswith(clip) for c, a in fpp.commands)


# Rendering

def ramp(frames):
    """A test signal whose left sample is its own frame number, so positions can be read back."""
    a = array.array("h", bytes(4 * frames))
    for i in range(frames):
        a[2 * i] = i
    return a


RENDERERS = ["python"] + (["numpy"] if tapestop.numpy is not None else [])


@pytest.fixture(params=RENDERERS)
def renderer(request, monkeypatch):
    """Each rendering test runs with plain Python, and with numpy when it is installed."""
    if request.param == "python":
        monkeypatch.setattr(tapestop, "numpy", None)
    return request.param


@pytest.mark.skipif(tapestop.numpy is None, reason="numpy isn't installed")
@pytest.mark.parametrize("make, args", [
    ("slowdown", (3.0, 1.0, 0.12)), ("slowdown", (2.0, 3.0, 0.0)), ("slowdown", (0.5, 0.25, 0.2)),
    ("spinup", (1.5, 1.0, 0.12)), ("spinup", (3.0, 0.25, 0.0)), ("spinup", (0.5, 4.0, 0.2)),
])
@pytest.mark.parametrize("frames", [80000, 30000, 3000])     # enough of the song, and too little
def test_numpy_renders_exactly_what_plain_python_does(make, args, frames, monkeypatch):
    import random
    rng = random.Random(frames)
    a = array.array("h", (rng.randint(-32768, 32767) for _ in range(2 * frames)))
    fast = getattr(tapestop, make)(a, *args)
    monkeypatch.setattr(tapestop, "numpy", None)
    assert fast == getattr(tapestop, make)(a, *args)


def test_render_time_is_learned_and_kept_across_restarts(app):
    ts = app.relay.tapestop
    assert ts.render_time == tapestop.TapeStop.RENDER_GUESS     # a first guess
    for value in (0.9, 0.2, 0.3):
        ts._learn(value)
    assert ts.render_time == 0.9                         # the slowest of the last three
    ts._learn(0.1)
    assert ts.render_time == 0.3                         # 0.9 has dropped out
    assert tapestop.TapeStop(app.relay).render_time == 0.3      # after a restart too


def test_the_stopping_point_is_picked_after_the_song_is_read(build, fpp, monkeypatch):
    """However long ffmpeg takes, the slowdown starts at the point picked once it's done: no retry."""
    reads = []

    def slow_decode(path, start, seconds):
        if seconds <= 0.2:                               # Keep ffmpeg ready's tiny read (on by default)
            return array.array("h", bytes(4 * int(seconds * tapestop.RATE)))
        reads.append((start, seconds))
        time.sleep(0.6)                                  # a slow ffmpeg
        return array.array("h", bytes(4 * int(seconds * tapestop.RATE)))
    monkeypatch.setattr(tapestop, "decode", slow_decode)
    app = build(tapestop_button())
    t = time.monotonic()
    assert press(app.test_client(), "radio").json["ok"]
    assert len(reads) == 1 and reads[0][1] >= tapestop.TapeStop.WINDOW     # read once, a few seconds of it
    assert 0.6 <= time.monotonic() - t < 0.6 + 1.5
    assert played(fpp, "slowdown.wav")


def test_keeping_ffmpeg_ready_is_on_by_default_and_can_be_turned_off(build, fpp, monkeypatch):
    reads = []
    monkeypatch.setattr(tapestop, "decode", lambda path, start, seconds:
                        reads.append(seconds) or array.array("h", bytes(4 * int(seconds * tapestop.RATE))))
    app = build(tapestop_button())
    assert wait_for(lambda: reads == [0.2])                   # a tiny read of the playing song
    assert app.relay.tapestop.warming

    reads.clear()
    def off(cfg):
        tapestop_button()(cfg)
        cfg["tapestop_warm"] = False
    app = build(off)
    time.sleep(0.2)
    assert not app.relay.tapestop.warming and reads == []


def test_keeping_ffmpeg_ready_does_nothing_without_a_tape_stop_button(build, monkeypatch):
    reads = []
    monkeypatch.setattr(tapestop, "decode", lambda path, start, seconds: reads.append(seconds))
    app = build(lambda cfg: None)
    time.sleep(0.2)
    assert not app.relay.tapestop.warming and reads == []


def test_a_player_limited_to_one_core_reads_further_ahead(monkeypatch):
    monkeypatch.setattr(tapestop.os, "sched_getaffinity", lambda pid: {0}, raising=False)
    monkeypatch.setattr(tapestop.os, "cpu_count", lambda: 4)
    assert tapestop.cores() == 1
    monkeypatch.setattr(tapestop.os, "sched_getaffinity", lambda pid: {0, 1, 2, 3}, raising=False)
    assert tapestop.cores() == 4


def test_keeping_ffmpeg_ready_must_be_true_or_false(build):
    with pytest.raises(ValueError, match="tapestop_warm"):
        build(lambda cfg: cfg.update(tapestop_warm="yes"))


def test_slowdown_starts_at_full_speed_and_uses_seconds_over_curve_plus_one(monkeypatch, renderer):
    monkeypatch.setattr(tapestop, "RATE", 1000)
    out = tapestop.slowdown(ramp(3000), 2, 1, 0.1)
    assert len(out) // 2 == 100 + 2000                  # the overlap, then the slowdown
    assert out[2 * 50] == 25                            # overlap: full speed, halfway faded in
    assert out[2 * 101] - out[2 * 100] in (0, 1)        # full speed as it starts
    assert abs(out[2 * (100 + 1500)] - (100 + 2 * (1 - 0.25 ** 2) / 2 * 1000)) <= 1     # u = 0.75 (before the fade)
    assert out[-2] == 0                                  # faded out at the end


def test_spinup_reaches_full_speed_at_the_paused_point(monkeypatch, renderer):
    monkeypatch.setattr(tapestop, "RATE", 1000)
    out = tapestop.spinup(ramp(3000), 2, 1, 0.1)
    assert len(out) // 2 == 2000 + 100
    used = 2 / 2 * 1000                                  # seconds / (curve + 1) of the song
    assert abs(out[2 * 1999] - used) <= 2                # at the paused point at the end of the spin-up
    assert abs((out[2 * 1999] - out[2 * 1998]) - 1) <= 0.01 + 1      # at about full speed
    assert out[2 * 2000] == used                         # then past it, fading out
    assert out[0] == 0


@pytest.mark.parametrize("spec, error", [
    ({"after": "later"}, "after"),
    ({"tapestop": {"stop_time": 20}}, "stop_time is"),
    ({"tapestop": {"speed": 1}}, "unknown setting"),
    ({"tapestop": {"gap": "1"}}, "gap is"),
    ({"tapestop": []}, "fine-tuning"),
])
def test_bad_tapestop_settings_are_refused(spec, error):
    with pytest.raises(ValueError, match=error):
        tapestop.check(spec)


def test_after_and_tapestop_need_mode_tapestop(build):
    with pytest.raises(ValueError, match="only go with mode 'tapestop'"):
        build(lambda c: c["buttons"][0]["action"].update(after="pause"))
    with pytest.raises(ValueError, match="mode is"):
        build(lambda c: c["buttons"][0]["action"].update(mode="scratch"))


# The sequence

def test_tape_stop_slows_plays_and_spins_back_up(build, fpp):
    app = build(tapestop_button())
    r = press(app.test_client(), "radio").json
    assert r["ok"] and "picks up again" in r["message"], r
    assert played(fpp, "tapestop/slowdown.wav") and ("Pause Playlist", None) in names(fpp)
    assert names(fpp).index(("Pause Playlist", None)) > next(
        i for i, c in enumerate(fpp.commands) if c[0] == "Play Media")     # the clip goes in first
    assert fpp.paused_at is not None
    assert wait_for(lambda: ("Resume Playlist", None) in names(fpp), 10)
    order = [a[0] for c, a in fpp.commands if c == "Play Media"]
    assert order[0].endswith("slowdown.wav") and order[1] == "Show/radio.mp3" and order[2].endswith("spinup.wav")
    assert fpp.paused_at is None
    assert wait_for(lambda: not app.relay.tapestop.running)
    assert not (app.relay.data / "tapestop.json").exists()
    assert ("Set Slot Volume", ["1", "20"]) not in fpp.commands         # no duck


def test_tape_stop_matches_the_show_level_and_plays_the_announcement_at_its_own(build, fpp):
    fpp.saved_levels = {"1": 70}
    app = build(lambda c: (tapestop_button(after="pause")(c), c["buttons"][0]["action"].update(volume=40)))
    assert press(app.test_client(), "radio").json["ok"]
    assert wait_for(lambda: not app.relay.tapestop.running, 10)
    vols = [a[1] for c, a in fpp.commands if c == "Set Slot Volume" and a[0] == "2"]
    assert vols == ["70", "40"]                     # the slowdown at the show's level, then the clip's


def test_tape_stop_can_keep_the_show_paused_until_resumed(build, fpp):
    app = build(tapestop_button(after="pause"))
    c = app.test_client()
    assert press(c, "radio", OWNER).json["ok"]
    assert wait_for(lambda: not app.relay.tapestop.running, 10)
    assert fpp.paused_at is not None and ("Resume Playlist", None) not in names(fpp)
    s = c.get(f"/{OWNER}/api/status").json
    assert s["state"] == "paused" and s["held"] and s["resume_with"] == "radio"
    assert not press(c, "pause").json["ok"]                 # already paused
    assert not press(c, "white", OWNER).json["ok"]          # nothing goes over a tape stop
    r = resume(c, "radio").json
    assert r["ok"], r
    assert played(fpp, "spinup.wav") and fpp.paused_at is None
    assert c.get(f"/{OWNER}/api/status").json["state"] == "playing"


def test_tape_stop_that_keeps_the_show_paused_needs_the_pin(build, fpp):
    app = build(tapestop_button(after="pause"))
    r = press(app.test_client(), "radio", FAMILY)
    assert r.status_code == 403 and r.json["pin_required"]
    app = build(tapestop_button())                                   # spinning back up is safe
    assert press(app.test_client(), "radio", FAMILY).json["ok"]


def test_tape_stop_can_end_the_show(build, fpp):
    app = build(tapestop_button(after="stop"))
    assert press(app.test_client(), "radio").json["message"].endswith("then it ends.")
    assert wait_for(lambda: fpp.levels == 0, 10)
    assert ("Resume Playlist", None) not in names(fpp)
    assert wait_for(lambda: not (app.relay.data / "tapestop.json").exists())


def test_owner_test_press_resumes_a_held_show(build, fpp):
    app = build(tapestop_button(after="pause"))
    assert owner_press(app, "radio").json["ok"]
    assert wait_for(lambda: not app.relay.tapestop.running, 10)
    assert fpp.paused_at is not None
    assert owner_press(app, "radio").json["ok"]
    assert fpp.paused_at is None and played(fpp, "spinup.wav")


def test_without_a_song_it_is_a_plain_announcement(build, fpp):
    app = build(tapestop_button())
    fpp.levels = 0                                          # show idle
    assert press(app.test_client(), "radio").json["ok"]
    assert ("Pause Playlist", None) not in names(fpp)
    assert ("Play Media", ["Show/radio.mp3", "1", "0", "2"]) in fpp.commands


def test_near_the_end_of_a_song_it_is_a_plain_announcement(build, fpp, monkeypatch):
    app = build(tapestop_button())
    real = fpp.status
    monkeypatch.setattr(fpp, "status", lambda: {**real(), "seconds_remaining": "1"})
    assert press(app.test_client(), "radio").json["ok"]
    assert ("Pause Playlist", None) not in names(fpp)
    assert ("Set Slot Volume", ["1", "20"]) in fpp.commands      # ducked as usual


def test_other_announcements_wait_for_a_tape_stop(build, fpp):
    app = build(tapestop_button())
    c = app.test_client()
    assert press(c, "radio").json["ok"]
    r = press(c, "radio-aa").json
    assert not r["ok"] and "still playing" in r["message"]
    assert wait_for(lambda: not app.relay.tapestop.running, 10)


def test_resumed_from_fpp_meanwhile_it_is_left_alone(build, fpp):
    app = build(tapestop_button(after="pause"))
    assert press(app.test_client(), "radio").json["ok"]
    fpp.run("Resume Playlist", [])                          # someone used FPP's own controls
    assert wait_for(lambda: not app.relay.tapestop.running, 10)
    assert not app.relay.tapestop.held(fpp.status())
    assert not (app.relay.data / "tapestop.json").exists()


def test_a_held_show_can_still_be_resumed_after_a_restart(build, fpp):
    app = build(tapestop_button(after="pause"))
    assert press(app.test_client(), "radio").json["ok"]
    assert wait_for(lambda: not app.relay.tapestop.running, 10)
    app = build(tapestop_button(after="pause"))                     # the service restarted
    s = app.test_client().get(f"/{NEIGHBOR}/api/status").json
    assert s["state"] == "paused" and s["held"]
    assert resume(app.test_client(), "radio", NEIGHBOR).json["ok"]
    assert fpp.paused_at is None


# Stop buttons

def tapestop_stop(**extra):
    def change(cfg):
        stop = next(b for b in cfg["buttons"] if b["id"] == "soft-stop")
        stop["action"] = {"type": "stop", "mode": "tapestop", "tapestop": {"stop_time": 0.5, "start_delay": 0}, **extra}
    return change


def test_stop_button_can_wind_the_show_down_first(build, fpp):
    app = build(tapestop_stop())
    r = press(app.test_client(), "soft-stop").json
    assert r["ok"] and r["message"] == "Show stopped for tonight.", r
    cmds = names(fpp)
    assert played(fpp, "tapestop/slowdown.wav")
    assert cmds.index(("Pause Playlist", None)) < cmds.index(("Stop Now", None))
    assert fpp.levels == 0 and ("Resume Playlist", None) not in cmds
    assert not (app.relay.data / "tapestop.json").exists()
    assert not app.relay.tapestop.running


def test_stop_button_tape_stop_still_runs_its_closing_playlist(build, fpp):
    app = build(tapestop_stop(playlist="Neighbor_Stop"))
    assert press(app.test_client(), "soft-stop").json["ok"]
    assert ("Insert Playlist Immediate", "Neighbor_Stop") in names(fpp)


def test_stop_button_without_a_song_just_stops(build, fpp, monkeypatch):
    app = build(tapestop_stop())
    real = fpp.status
    monkeypatch.setattr(fpp, "status", lambda: {**real(), "seconds_remaining": "1"})   # song ending
    assert press(app.test_client(), "soft-stop").json["ok"]
    assert ("Pause Playlist", None) not in names(fpp) and ("Stop Now", None) in names(fpp)


@pytest.mark.parametrize("action, error", [
    ({"type": "stop", "mode": "tapestop", "tapestop": {"spinup_time": 2}}, "unknown setting"),
    ({"type": "stop", "mode": "now", "tapestop": {"stop_time": 2}}, "only go with mode 'tapestop'"),
    ({"type": "stop", "mode": "halt"}, "mode is"),
])
def test_bad_stop_button_tape_stop_settings_are_refused(build, action, error):
    def change(cfg):
        next(b for b in cfg["buttons"] if b["id"] == "soft-stop")["action"] = action
    with pytest.raises(ValueError, match=error):
        build(change)


def test_stop_button_tape_stop_then_plays_its_announcement(build, fpp):
    app = build(tapestop_stop(then={"type": "announce", "file": "Show/radio.mp3", "duck": 25}))
    assert press(app.test_client(), "soft-stop").json["ok"]
    cmds = names(fpp)
    assert cmds.index(("Stop Now", None)) < cmds.index(("Play Media", "Show/radio.mp3"))   # over the silence


def test_a_slow_player_reads_further_ahead(build, fpp, monkeypatch):
    """BeagleBone Black (one core): reading 6 s of the song took 4 s, too little left to pick a
    stopping point from on the first press. One core, or a slow read once, means reading 10 s."""
    app = build(tapestop_button())
    ts = app.relay.tapestop
    assert ts.window() == tapestop.TapeStop.WINDOW
    monkeypatch.setattr(tapestop.os, "cpu_count", lambda: 1)
    assert ts.window() == tapestop.TapeStop.SLOW_WINDOW
    monkeypatch.setattr(tapestop.os, "cpu_count", lambda: 4)
    reads = []

    def slow_decode(path, start, seconds):
        reads.append(seconds)
        return array.array("h", bytes(4 * int(seconds * tapestop.RATE)))
    monkeypatch.setattr(tapestop, "decode", slow_decode)
    monkeypatch.setattr(tapestop.TapeStop, "SLOW_READ", -1.0)  # any read counts as slow
    assert press(app.test_client(), "radio").json["ok"]
    assert ts.read_slow and tapestop.TapeStop(app.relay).read_slow     # kept for later presses
    assert ts.window() == tapestop.TapeStop.SLOW_WINDOW
