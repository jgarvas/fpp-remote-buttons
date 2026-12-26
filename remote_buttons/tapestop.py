"""Tape stop: the show slows to a stop like a tape machine switched off, an announcement plays,
then the show spins back up where it stopped (or stays paused, or stops).

FPP can't change the show's playback speed from outside (its speed control only serves MultiSync,
within a few percent), so the slowdown and the spin-up are made here: ffmpeg decodes the stretch of
the song around the stopping point, and the speed change is rendered into a clip in this plugin's
data folder. The clip is swapped in on media slot 2 at the moment the playlist pauses (or resumes),
at the same point in the song. Speed and pitch fall together, as a tape's do when its motor stops.

Lining up the swaps (measured on fpp-dev, FPP 10.6, 2026-12-21, from recordings of its output): a
clip started with Play Media is heard about 0.11 s later than Pause Playlist silences the show. So
the slowdown is started `start_delay` early, and begins with `overlap` seconds of the song before
the stopping point, fading in over the end of the show audio. The spin-up mirrors it: it reaches
full speed at the paused point and plays `overlap` seconds past it, fading out, while Resume
Playlist is sent `resume_delay` before that point. With the defaults, both swaps measured no gap
and no jump in level, run after run; 0.04 s of overlap and a 0.3 s resume delay left a gap of
about 60 ms when the show came back.

The lights go dark while paused: FPP blanks them whenever a sequence pauses.

Timing: ffmpeg reads a few seconds of the song ahead of where it is, and only once that is done
is the stopping point picked, so however long ffmpeg took (0.3 s on a Pi 4; 0.9 s on a Pi 3B+, or
2.5 s when ffmpeg isn't in memory) is never guessed. Only rendering is: with numpy
(python3-numpy, one of the plugin's packages) it takes 0.1-0.2 s, even on a Pi 3B+; plain Python
takes over a second. Its time is measured on every press and kept in the data folder.

Keeping ffmpeg ready (the Advanced tab's tape stop setting, on by default): while a song plays and
a button tape-stops, a 0.2 s read of the song every 4 minutes keeps ffmpeg in memory, so a press
doesn't pay its cold start (measured 2026-12-26, read cold then kept ready: Pi 4 2.4 -> 0.3 s,
PocketBeagle 2 1.75 -> 1.0 s, BeagleBone Black 4 -> 2.2 s). Each read costs 0.3 s of processor
time on a Pi 4 and about 2 s on a BeagleBone Black, at Nice=10: with the show playing and every
process pinned to one core, fppd waited no longer for the processor with the reads than without.
"""
import array
import json
import logging
import os
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path

try:
    import numpy
except ImportError:             # plain Python does the same, more slowly
    numpy = None

from .fpp import FPPError

log = logging.getLogger("remote-buttons")

PLAYING, PAUSED = 1, 5          # FPP's status codes
SLOT = 2                        # announcements play on slot 2; the show is on slot 1
RATE = 44100

# Fine-tuning, with the limits the editor and the checks allow. Times are seconds; a curve of 1 is
# a steady change of speed, above 1 the speed changes quickly at first, below 1 it changes late.
DEFAULTS = {"stop_time": 3.0, "stop_curve": 1.0, "spinup_time": 1.5, "spinup_curve": 1.0,
            "overlap": 0.12, "start_delay": 0.11, "resume_delay": 0.4, "gap": 0.5}
LIMITS = {"stop_time": (0.5, 10), "stop_curve": (0.25, 4), "spinup_time": (0.5, 10), "spinup_curve": (0.25, 4),
          "overlap": (0, 0.2), "start_delay": (0, 0.5), "resume_delay": (0, 0.5), "gap": (0, 5)}
AFTER = ("spinup", "pause", "stop")     # what happens once the announcement has played
STOP_KEYS = ("stop_time", "stop_curve", "overlap", "start_delay")   # all a stop button's tape stop uses


def check(spec, keys=tuple(LIMITS)):
    """Raises ValueError unless tape-stop settings are usable: an announcement's (with "after"), or
    a stop button's (keys=STOP_KEYS)."""
    if keys == tuple(LIMITS) and spec.get("after", "spinup") not in AFTER:
        raise ValueError("after is 'spinup', 'pause' or 'stop'")
    tune = spec.get("tapestop", {})
    if not isinstance(tune, dict):
        raise ValueError("tapestop is a set of fine-tuning values")
    for key, value in tune.items():
        if key not in keys:
            raise ValueError(f"tapestop: unknown setting {key!r}")
        lo, hi = LIMITS[key]
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not lo <= value <= hi:
            raise ValueError(f"tapestop: {key} is {lo} to {hi}")


def settings(spec):
    return {**DEFAULTS, **spec.get("tapestop", {})}


# Rendering

def decode(path, start, seconds):
    """`seconds` of the song from `start`, as interleaved 16-bit stereo samples at RATE."""
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}",
                          "-i", str(path), "-f", "s16le", "-ac", "2", "-ar", str(RATE), "-"],
                         check=True, capture_output=True, timeout=20).stdout
    return array.array("h", raw)


def _sample(a, idx):
    """Stereo sample at a fractional frame, by straight-line interpolation; None past the end."""
    i = int(idx)
    if 2 * i + 3 >= len(a):
        return None
    f = idx - i
    return (a[2 * i] * (1 - f) + a[2 * i + 2] * f, a[2 * i + 1] * (1 - f) + a[2 * i + 3] * f)


def _clamp(v):
    return -32768 if v < -32768 else 32767 if v > 32767 else int(v)


def _render_numpy(a, idx, gain):
    """numpy's version of the loops below: out[k] = a at fractional frame idx[k], times gain[k].
    Frames from the first one past the end of `a` stay silent, as in the loops."""
    x = numpy.frombuffer(a, dtype=numpy.int16).reshape(-1, 2).astype(numpy.float64)
    out = numpy.zeros((len(idx), 2), dtype=numpy.int16)
    i = idx.astype(numpy.int64)
    past = numpy.nonzero(i > len(x) - 2)[0]
    keep = past[0] if len(past) else len(idx)
    i, f, g = i[:keep], (idx[:keep] - i[:keep])[:, None], gain[:keep, None]
    mixed = (x[i] * (1 - f) + x[i + 1] * f) * g
    out[:keep] = numpy.clip(numpy.trunc(mixed), -32768, 32767)
    return array.array("h", out.tobytes())


def slowdown(a, seconds, curve, pre):
    """Samples `a` start `pre` seconds before the stopping point. The result plays those at full
    speed fading in, then slows from full speed to a stop over `seconds` (speed (1-u)^curve), using
    seconds / (curve + 1) of the song. The last fifth fades out, so it never ends on a click."""
    n_pre, n = int(pre * RATE), int(seconds * RATE)
    p1, fade = curve + 1, int(n * 0.8)
    if numpy is not None:
        k = numpy.arange(n, dtype=numpy.float64)
        idx = numpy.concatenate([numpy.arange(n_pre, dtype=numpy.float64),
                                 n_pre + seconds * (1 - (1 - k / n) ** p1) / p1 * RATE])
        gain = numpy.concatenate([numpy.arange(n_pre) / max(n_pre, 1),
                                  numpy.where(k < fade, 1.0, (n - 1 - k) / max(n - 1 - fade, 1))])
        return _render_numpy(a, idx, gain)
    out = array.array("h", bytes(4 * (n_pre + n)))
    for k in range(n_pre):
        s = _sample(a, k)
        if s is None:
            return out
        g = k / n_pre
        out[2 * k], out[2 * k + 1] = _clamp(s[0] * g), _clamp(s[1] * g)
    for k in range(n):
        u = k / n
        s = _sample(a, n_pre + seconds * (1 - (1 - u) ** p1) / p1 * RATE)
        if s is None:
            break
        g = 1.0 if k < fade else (n - 1 - k) / (n - 1 - fade)
        out[2 * (n_pre + k)], out[2 * (n_pre + k) + 1] = _clamp(s[0] * g), _clamp(s[1] * g)
    return out


def spinup(a, seconds, curve, post):
    """Samples `a` start seconds / (curve + 1) before the paused point. The result speeds up from a
    stop to full speed over `seconds` (speed u^curve), reaching the paused point at full speed, then
    plays `post` seconds past it fading out, over the show as it resumes."""
    n, n_post = int(seconds * RATE), int(post * RATE)
    p1, used = curve + 1, seconds / (curve + 1) * RATE
    fade = int(n * 0.2)
    if numpy is not None:
        k, j = numpy.arange(n, dtype=numpy.float64), numpy.arange(n_post, dtype=numpy.float64)
        idx = numpy.concatenate([seconds * (k / n) ** p1 / p1 * RATE, used + j])
        gain = numpy.concatenate([numpy.where(k >= fade, 1.0, k / max(fade, 1)), 1 - j / max(n_post, 1)])
        return _render_numpy(a, idx, gain)
    out = array.array("h", bytes(4 * (n + n_post)))
    for k in range(n):
        u = k / n
        s = _sample(a, seconds * u ** p1 / p1 * RATE)
        if s is None:
            return out
        g = 1.0 if k >= fade else k / fade
        out[2 * k], out[2 * k + 1] = _clamp(s[0] * g), _clamp(s[1] * g)
    for k in range(n_post):
        s = _sample(a, used + k)
        if s is None:
            break
        g = 1 - k / n_post
        out[2 * (n + k)], out[2 * (n + k) + 1] = _clamp(s[0] * g), _clamp(s[1] * g)
    return out


def write_wav(path, samples):
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())
    tmp.chmod(0o644)            # fppd plays it
    tmp.replace(path)


def cores():
    """Processor cores this process may use: fewer than os.cpu_count() when it's limited to some."""
    try:
        return len(os.sched_getaffinity(0)) or 1
    except (AttributeError, OSError):
        return os.cpu_count() or 1


class NotPossible(Exception):
    """This press can't tape-stop the show (no song playing, too near its end...)."""


class TapeStop:
    """Runs one tape stop at a time, and keeps what a later Resume needs in a file, so a restart
    while the show is held still lets people resume it."""
    # First guess at rendering time (seconds), until this player has measured its own.
    RENDER_GUESS = 0.3 if numpy is not None else 2.0
    MARGIN = 1.25               # allow this much more than the slowest recent render
    KEEP = 3                    # recent renders remembered
    WINDOW = 6.0                # seconds of the song read, from which the stopping point is picked
    SLOW_WINDOW = 10.0          # on a single-core player, or once reading took over SLOW_READ seconds:
    SLOW_READ = 2.0             # reading 6 s took 4 s on a BeagleBone Black, leaving too little to pick from
    WARM_EVERY = 240            # seconds between reads that keep ffmpeg in memory, when that's on

    def __init__(self, relay):
        self.relay = relay
        self.dir = relay.data / "tapestop"
        self.file = relay.data / "tapestop.json"
        self.running = False            # a tape stop is between its first step and its last
        self.lock = threading.Lock()
        self.speed_file = self.dir / "speed.json"
        self.recent = self._load_speed()
        self.read_slow = self._load_speed("read_slow") == [1.0]
        self.warming = False            # the thread that keeps ffmpeg ready is running

    @property
    def fpp(self):
        return self.relay.fpp

    # How long rendering takes here, kept across restarts

    @property
    def render_time(self):
        """The slowest of the last few renders, in seconds."""
        if self.recent:
            return max(self.recent)
        # A first guess: ~1 s with numpy on a single-core BeagleBone Black (0.1-0.3 s on a Pi).
        return self.RENDER_GUESS if cores() > 1 else self.RENDER_GUESS * 4

    def window(self):
        """How much of the song to read ahead: more on a slow player, so the first press works too."""
        return self.SLOW_WINDOW if self.read_slow or cores() < 2 else self.WINDOW

    def _load_speed(self, key="render"):
        try:
            recent = [float(v) for v in json.loads(self.speed_file.read_text())[key]]
            return [v for v in recent if 0 < v < 30][-self.KEEP:]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def _learn(self, seconds):
        self.recent = (self.recent + [seconds])[-self.KEEP:]
        try:
            self.dir.mkdir(exist_ok=True)
            self.speed_file.write_text(json.dumps({"render": [round(v, 3) for v in self.recent],
                                                   "read_slow": [1.0] if self.read_slow else []}))
        except OSError:
            pass

    # Keeping ffmpeg ready

    def has_buttons(self):
        return any(a.type in ("announce", "stop") and getattr(a, "mode", None) == "tapestop"
                   for a in self.relay.actions.values())

    def keep_warm(self):
        """Start keeping ffmpeg ready, if the owner turned that on and a button tape-stops."""
        with self.lock:
            if self.warming or not self.relay.tapestop_warm or not self.has_buttons():
                return
            self.warming = True
        threading.Thread(target=self._warm, daemon=True).start()

    def _warm(self):
        try:
            while self.relay.tapestop_warm and self.has_buttons():
                if not self.running:
                    try:
                        song_at, _, status = self._position()
                        decode(self._song(status), song_at, 0.2)
                    except (NotPossible, FPPError, subprocess.SubprocessError, OSError):
                        pass                    # no song playing: nothing to read, try later
                time.sleep(self.WARM_EVERY)
        finally:
            self.warming = False

    # State

    def state(self):
        try:
            return json.loads(self.file.read_text())
        except (OSError, ValueError):
            return None

    def _save(self, **state):
        self.file.write_text(json.dumps(state))

    def _clear(self):
        self.file.unlink(missing_ok=True)

    def forget(self):
        """The show was stopped on purpose: no Resume for a tape stop that paused it."""
        if not self.running:
            self._clear()

    def held(self, status):
        """Is the show paused by a tape stop? Forgets a stop FPP no longer shows (someone resumed
        or stopped the show from FPP itself)."""
        state = self.state()
        if state is None:
            return False
        if status.get("status") == PAUSED:
            return True
        if not self.running:
            self._clear()
        return False

    # The swap

    def _position(self):
        """(song seconds, monotonic time it was true at, status)."""
        t0 = time.monotonic()
        s = self.fpp.status()
        t1 = time.monotonic()
        ms = s.get("milliseconds_elapsed")
        if not isinstance(ms, (int, float)) or isinstance(ms, bool):
            raise NotPossible("FPP doesn't report the song's position")
        return ms / 1000.0, (t0 + t1) / 2, s

    def _song(self, status):
        r = self.relay
        if status.get("status") != PLAYING or r.is_paused(status) or r.is_running_extra(status) or r.is_off(status):
            raise NotPossible("no song is playing")
        if not any(x.get("slot") == 1 and x.get("status") == "playing" for x in status.get("streamSlots") or []):
            raise NotPossible("the show isn't playing audio")
        name = status.get("current_song") or ""
        path = Path(name) if Path(name).is_absolute() else r.media_dir / "music" / name
        if not name or not path.is_file():
            raise NotPossible("the song's file isn't in FPP's music folder")
        if shutil.which("ffmpeg") is None:
            raise NotPossible("ffmpeg isn't installed")
        return path

    def _show_level(self):
        level = self.relay.ducker.saved_level()
        self.fpp.command("Set Slot Volume", str(SLOT), str(level))

    def _wait_slot(self, playing, limit):
        """Wait until slot 2 is (or is no longer) playing. False if it took longer than limit."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            try:
                if self.fpp.slot_playing(SLOT) == playing:
                    return True
            except FPPError:
                pass
            time.sleep(0.1)
        return False

    def start(self, action, link, volume=None):
        """Slow the show to a stop now, then go on in the background. Raises NotPossible (nothing
        was changed) when it can't, so the caller plays the announcement the usual way."""
        tune = settings(action.spec)
        with self.lock:
            if self.running:
                raise NotPossible("a tape stop is already running")
            self.running = True
        try:
            self._stop(action, tune)
        except BaseException:
            self.running = False
            raise
        threading.Thread(target=self._rest, args=(action, tune, volume), daemon=True).start()

    def wind_down(self, action):
        """A stop button's tape stop: slow the show to a stop and wait until the slowdown has played,
        leaving the playlist paused for the caller to stop. Raises NotPossible (nothing was changed)
        when it can't, so the caller stops the show the usual way."""
        tune = settings(action.spec)
        with self.lock:
            if self.running:
                raise NotPossible("a tape stop is already running")
            self.running = True
        try:
            self._stop(action, tune, after="stop")
            self._wait_slot(True, 2)
            self._wait_slot(False, tune["stop_time"] + 3)
        finally:
            self.running = False

    def _stop(self, action, tune, after=None):
        dur, curve, pre = tune["stop_time"], tune["stop_curve"], tune["overlap"]
        used = dur / (curve + 1)
        clip = self.dir / "slowdown.wav"
        self.dir.mkdir(exist_ok=True)
        pressed = time.monotonic()
        song_at, t0, status = self._position()
        path = self._song(status)
        left = float(status.get("seconds_remaining") or 0)
        window = min(self.window(), left - used - 1.5)
        if window < 1:
            raise NotPossible("the song is about to end")
        # Read a stretch of the song from just ahead of where it is, then pick the stopping point in
        # it: however long ffmpeg took is then known, not guessed.
        start = song_at + 0.3
        r0 = time.monotonic()
        try:
            samples = decode(path, start - pre, window + pre + used + 0.2)
        except (subprocess.SubprocessError, OSError) as e:
            raise NotPossible(f"couldn't read the song: {e}") from None
        read = time.monotonic() - r0
        if read > self.SLOW_READ and not self.read_slow:
            self.read_slow = True           # kept with the render times (speed.json) for later presses
        for attempt in range(3):
            lead = (time.monotonic() - t0) + self.render_time * self.MARGIN + tune["start_delay"] + pre + 0.15
            target = song_at + lead
            if target - start > window:
                raise NotPossible("reading the song took too long")
            skip = 2 * int(round((target - start) * RATE))
            r1 = time.monotonic()
            write_wav(clip, slowdown(samples[skip:], dur, curve, pre))
            took = time.monotonic() - r1
            self._learn(took)
            swap = t0 + lead
            log.info("tape stop: read the song in %.2f s, rendered in %.2f s (%s), slowing %.1f s after the press",
                     read, took, "numpy" if numpy is not None else "python", swap - pressed)
            if time.monotonic() < swap - tune["start_delay"] - pre - 0.02:
                break
            log.info("tape stop: rendering took longer than expected; picking a later point")
        else:
            raise NotPossible("rendering the slowdown took too long")
        self._show_level()
        song = status.get("current_song")
        self._save(song=song, at=round(target, 3), button=self.relay.button_of(action), after=after or action.spec.get("after", "spinup"))
        self._sleep_until(swap - tune["start_delay"] - pre)
        play = threading.Thread(target=self.fpp.command, args=("Play Media", str(clip), "1", "0", str(SLOT)))
        play.start()
        self._sleep_until(swap)
        try:
            self.fpp.command("Pause Playlist")
        except FPPError:
            self._clear()
            raise
        play.join()

    @staticmethod
    def _sleep_until(t):
        while True:
            left = t - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.05) if left > 0.06 else 0.001)

    def _rest(self, action, tune, volume):
        """After the swap: the announcement, then spin up, stay paused, or stop."""
        try:
            self._wait_slot(True, 2)
            after = action.spec.get("after", "spinup")
            # Made while the slowdown and the announcement play, so the show comes back on time.
            ready = self._prepare_spinup(tune) if after == "spinup" else None
            self._wait_slot(False, tune["stop_time"] + 3)
            time.sleep(tune["gap"])
            level = action.volume if volume is None else volume
            self.fpp.command("Set Slot Volume", str(SLOT), str(level))
            self.fpp.command("Play Media", action.spec["file"], "1", "0", str(SLOT))
            if self._wait_slot(True, 8) and not self._wait_slot(False, 600):
                self.fpp.command("Stop Media Slot", str(SLOT))
            time.sleep(tune["gap"])
            state = self.state()
            status = self.fpp.status()
            if state is None or status.get("status") != PAUSED or status.get("current_song") != state["song"]:
                log.info("tape stop: the show was changed meanwhile, so it is left as it is")
                self._clear()
                return
            if after == "spinup":
                self._spin_up(tune, ready)
            elif after == "stop":
                with self.relay.show_lock:
                    self.relay.end_show("Show stopped.")
                self._clear()
            else:
                log.info("tape stop: the show stays paused until someone resumes it")
        except Exception as e:      # never leave it half done without a word in the log
            log.warning("tape stop did not finish: %s", e)
        finally:
            self.running = False

    def _prepare_spinup(self, tune):
        """Render the spin-up for where the show is paused now. Returns (song, position) it was made
        for, or None (then the show resumes without one)."""
        dur, curve, post = tune["spinup_time"], tune["spinup_curve"], tune["overlap"]
        used = dur / (curve + 1)
        try:
            status = self.fpp.status()
            ms = status.get("milliseconds_elapsed")
            name = status.get("current_song") or ""
            if status.get("status") != PAUSED or not isinstance(ms, (int, float)) or isinstance(ms, bool):
                raise NotPossible("the show isn't paused")
            at = ms / 1000.0
            path = Path(name) if Path(name).is_absolute() else self.relay.media_dir / "music" / name
            if at < used or not path.is_file() or shutil.which("ffmpeg") is None:
                raise NotPossible("too near the start of the song, or its file is missing")
            self.dir.mkdir(exist_ok=True)
            write_wav(self.dir / "spinup.wav", spinup(decode(path, at - used, used + post + 0.2), dur, curve, post))
            return name, ms
        except (NotPossible, FPPError, subprocess.SubprocessError, OSError) as e:
            log.info("tape stop: no spin-up (%s)", e)
            return None

    def _spin_up(self, tune, ready=None):
        """Speed the show back up from where it paused, and resume the playlist under it. ready:
        what _prepare_spinup made earlier; made again if the show has moved since."""
        status = self.fpp.status()
        if ready is None or ready != (status.get("current_song") or "", status.get("milliseconds_elapsed")):
            ready = self._prepare_spinup(tune)
        if ready is None:
            self.fpp.command("Resume Playlist")
            self._clear()
            return
        clip, dur = self.dir / "spinup.wav", tune["spinup_time"]
        self._show_level()
        sent = time.monotonic()
        self.fpp.command("Play Media", str(clip), "1", "0", str(SLOT))
        self._sleep_until(sent + tune["start_delay"] + dur - tune["resume_delay"])
        self.fpp.command("Resume Playlist")
        self._clear()

    def resume(self):
        """Resume a show a tape stop left paused, spinning it up with that button's settings."""
        with self.lock:
            if self.running:
                return "busy", "The announcement is still playing. Try again when it ends."
            self.running = True
        state = self.state() or {}
        action = self.relay.actions.get(state.get("button"))
        tune = settings(action.spec) if action is not None and action.type == "announce" else dict(DEFAULTS)
        try:
            self._spin_up(tune)
        finally:
            self.running = False
        for _ in range(12):
            time.sleep(0.25)
            if self.fpp.status().get("status") == PLAYING:
                return "ok", "The show is back on."
        return "not_confirmed", "That was sent, but the show hasn't continued yet."
