"""Bass reduction: turns the bass down in the show's audio, through FPP's own EQ.

FPP 10's Advanced audio (Media Backend "Advanced (Full PipeWire)") can give each sound card in an
output group a parametric EQ. Its first band is a low shelf, the second a peak. The plugin turns
those bands down while the show plays, through FPP's API (POST /api/pipewire/audio/eq/update, which
changes the running filter without restarting the audio), and never saves anything. FPP's saved EQ
stays the owner's, and it is what "normal" goes back to. If FPP's audio restarts, the reduction is
simply gone, which is a safe way to fail.

The owner sets this up once in FPP: Advanced mode, the transmitter's card in an output group, and
its EQ turned on (flat) and applied. Every card whose EQ is on gets the reduction.

A button may carry
    "bass": {"strength": "light" | "medium" | "strong", "when": "now" | "during" | "after",
             "until": "restore" | "song" | "time", "minutes": 10}
- now:    reduced when the press works;
- during: reduced while the button's activity runs (an announcement playing), then normal again;
- after:  reduced once the button's activity ends.
"until" (now/after only): until someone restores it, until the song playing then ends, or for
"minutes". A "bass" button does the same on its own: {"type": "bass", "strength", "until", "minutes"}.

One reduction at a time: a newer one replaces it. Its state is kept in bass.json in the data folder,
so a restart of the button page picks up its timer, unless FPP's audio restarted meanwhile.
"""
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from .fpp import IDLE, FPPError

log = logging.getLogger("remote-buttons")

# Tried on a car radio through an FM transmitter: Light takes the deepest rumble out and keeps the
# music full (the default); Strong takes almost all the bass out.
STRENGTHS = {
    "light": {"label": "Light", "freq": 100, "gain": -18},
    "medium": {"label": "Medium", "freq": 150, "gain": -24},
    "strong": {"label": "Strong", "freq": 200, "gain": -30, "mid_freq": 250, "mid_gain": -12},
}
DEFAULT_STRENGTH = "light"
UNTILS = ("restore", "song", "time")
WHENS = {"announce": ("now", "during", "after"), "aa": ("now", "during", "after"),
         "playlist": ("now", "during", "after")}
MAX_MINUTES = 1440
TEST_SECONDS = 10
CONF = "/etc/pipewire/pipewire.conf.d/97-fpp-audio-groups.conf"   # FPP writes it on Save & Apply
READY_FOR = 30          # seconds a readiness check is reused
NODE_CHECK = 10         # seconds between checks that FPP's audio hasn't restarted
GRACE = 20              # as in effects.py: time for an activity to show in FPP's status
LONGEST = 6 * 3600


class NotReady(Exception):
    """FPP's EQ isn't set up (or not running): the reason, in words for the owner."""


def describe(strength):
    s = STRENGTHS[strength]
    text = f"{s['label']} ({s['gain']} dB below {s['freq']} Hz"
    if "mid_gain" in s:
        text += f", {s['mid_gain']} dB at {s['mid_freq']} Hz"
    return text + ")"


def check_hold(spec, where="bass"):
    """strength, until and minutes, as a bass button or a non-"during" bass option has them."""
    p = f"{where} " if where else ""
    strength = spec.get("strength", DEFAULT_STRENGTH)
    if strength not in STRENGTHS:
        raise ValueError(f"{p}strength is one of {', '.join(STRENGTHS)}")
    until = spec.get("until", "restore")
    if until not in UNTILS:
        raise ValueError(f"{p}until is one of {', '.join(UNTILS)}")
    if until == "time":
        m = spec.get("minutes")
        if not isinstance(m, int) or isinstance(m, bool) or not 1 <= m <= MAX_MINUTES:
            raise ValueError(f"{p}minutes is 1-{MAX_MINUTES}")
    elif "minutes" in spec:
        raise ValueError(f"{p}minutes only go with until 'time'")


def check_option(spec, action_type):
    """Raises ValueError for a bad "bass" setting on a button of this type."""
    if action_type not in WHENS:
        raise ValueError("bass reduction can't go with this kind of button")
    if not isinstance(spec, dict):
        raise ValueError("bass is {strength, when, until, minutes}")
    extra = set(spec) - {"strength", "when", "until", "minutes"}
    if extra:
        raise ValueError(f"bass has unknown settings: {', '.join(sorted(extra))}")
    when = spec.get("when", "now")
    if when not in WHENS[action_type]:
        raise ValueError(f"bass when is one of {', '.join(WHENS[action_type])} for this button")
    if when == "during":
        if spec.get("strength", DEFAULT_STRENGTH) not in STRENGTHS:
            raise ValueError(f"bass strength is one of {', '.join(STRENGTHS)}")
        if "until" in spec or "minutes" in spec:
            raise ValueError("bass until and minutes don't go with 'during'")
        return
    check_hold(spec)


def reduced(bands, strength, mid):
    """The owner's bands with the bass turned down. Band 0 is a low shelf (readiness checks that);
    "mid" says band 1 is a peak, which Strong also turns down."""
    s = STRENGTHS[strength]
    new = [dict(b) for b in bands]
    new[0].update(freq=s["freq"], gain=s["gain"], q=0.7)
    if mid and "mid_gain" in s and len(new) > 1:
        new[1].update(freq=s["mid_freq"], gain=s["mid_gain"], q=1)
    return new


# --- Is FPP's EQ set up? -------------------------------------------------------------------------

def _card_key(card):
    return re.sub(r"[^a-z0-9]+", "_", str(card).lower()).strip("_")


def filter_chains(text):
    """The filter chains in FPP's generated PipeWire config: {sound card node: {"node": the
    chain's own node name, "eq": {band number: band type}}}."""
    chains = {}
    for chunk in text.split("libpipewire-module-filter-chain")[1:]:
        node = re.search(r'capture\.props\s*=\s*\{[^}]*?node\.name\s*=\s*"([^"]+)"', chunk)
        target = re.search(r'playback\.props\s*=\s*\{[^}]*?node\.target\s*=\s*"([^"]+)"', chunk)
        if not (node and target):
            continue
        eq = {int(n): label for label, n in re.findall(r"label\s*=\s*(\w+)\s+name\s*=\s*eq_l_(\d+)", chunk)}
        chains[target.group(1)] = {"node": node.group(1), "eq": eq}
    return chains


def readiness(fpp, conf=CONF):
    """Whether bass reduction can work, read through FPP's API (and the config FPP generated, to see
    the EQ is applied, not just saved). {"ready", "reason", "steps": {...}, "cards": [...]}; cards
    are the sound cards that get the reduction."""
    steps = {"advanced": False, "eq_on": False, "applied": False, "running": False}
    out = {"ready": False, "reason": "", "steps": steps, "cards": []}

    def no(reason):
        out["reason"] = reason
        return out
    try:
        backend = fpp.setting("MediaBackend")
        if backend != "pipewire":
            return no("FPP's audio isn't in Advanced mode. Set Media Backend to Advanced (Full PipeWire) "
                      "in FPP Settings, Audio/Video, then reboot.")
        steps["advanced"] = True
        groups = fpp.audio_groups()
    except FPPError as e:
        return no(f"Couldn't ask FPP about its audio ({e}).")
    members = []
    for g in groups:
        if not isinstance(g, dict) or not g.get("enabled", True):
            continue
        for m in g.get("members") or []:
            eq = m.get("eq") if isinstance(m, dict) else None
            if isinstance(eq, dict) and eq.get("enabled") and isinstance(eq.get("bands"), list) and eq["bands"]:
                members.append((g, m))
    if not members:
        return no("No sound card has its EQ turned on. In FPP's Output Audio Groups, click EQ on the "
                  "card that feeds your transmitter, tick Parametric EQ, then Save & Apply.")
    steps["eq_on"] = True
    try:
        chains = filter_chains(Path(conf).read_text())
    except OSError:
        chains = {}
    cards, problems = [], []
    for g, m in members:
        name = m.get("cardName") or m.get("cardId")
        target = m.get("nodeTarget") or f"fpp_alsa_{_card_key(m.get('cardId'))}"
        chain = chains.get(target)
        applied = chain and chain["node"].startswith(f"fpp_fx_g{g.get('id')}_") and 0 in chain["eq"]
        if not applied:
            problems.append(f"The EQ on {name} is turned on but not applied yet. Click Save & Apply in "
                            f"FPP's Output Audio Groups.")
            continue
        if chain["eq"][0] != "bq_lowshelf" or m["eq"]["bands"][0].get("type") != "bq_lowshelf":
            problems.append(f"The first EQ band on {name} isn't a low shelf, so it can't turn the bass "
                            f"down. Set it back to Low Shelf in FPP's EQ settings.")
            continue
        cards.append({"group": g.get("id"), "card": m.get("cardId"), "name": name,
                      "channels": int(m.get("channels") or 2), "node": chain["node"],
                      "mid": chain["eq"].get(1) == "bq_peaking"})
    if not cards:
        return no(problems[0])
    steps["applied"] = True
    try:
        sinks = fpp.audio_sinks()
    except FPPError as e:
        return no(f"Couldn't ask FPP about its audio ({e}).")
    for c in cards:
        c["index"] = sinks.get(c["node"])
    cards = [c for c in cards if c["index"] is not None]
    if not cards:
        return no("FPP's audio isn't running its EQ right now. If you just changed audio settings, "
                  "wait a moment; otherwise reboot FPP.")
    steps["running"] = True
    out.update(ready=True, cards=cards)
    return out


def song_of(status):
    """What "the song playing now" is, to notice when it ends; None while nothing plays."""
    if not isinstance(status, dict) or status.get("status") == IDLE:
        return None
    current = status.get("current_playlist") or {}
    song = status.get("current_sequence") or status.get("current_song") or ""
    if not song:
        return None
    return f"{current.get('playlist', '')}|{current.get('index', '')}|{song}"


class BassKeeper:
    """Applies a reduction, puts the owner's EQ back, and runs the timers. One per player."""

    def __init__(self, relay):
        self.relay = relay
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.thread = None
        self.cache = (0.0, None)
        self.node_checked = 0.0
        saved = self._load()
        self.active = saved.get("active")
        self.jobs = saved.get("jobs") or []
        if self.active or self.jobs:
            self.node_checked = -NODE_CHECK          # check at once that FPP's audio didn't restart
            self._ensure_thread()

    @property
    def fpp(self):
        return self.relay.fpp

    # --- readiness -----------------------------------------------------------------------

    def readiness(self, fresh=False):
        at, result = self.cache
        if fresh or result is None or time.monotonic() - at > READY_FOR:
            result = readiness(self.fpp, self.relay.eq_conf)
            self.cache = (time.monotonic(), result)
        return result

    def ready(self):
        return self.readiness()["ready"]

    # --- on and off ----------------------------------------------------------------------

    def reduce(self, strength, until="restore", minutes=None, button=None, source="press", seconds=None):
        """Turn the bass down on every card that has its EQ on. Replaces a reduction already on.
        Returns (result, message) like an action. Raises NotReady, or FPPError if FPP fails."""
        r = self.readiness(fresh=True)
        if not r["ready"]:
            raise NotReady(r["reason"])
        song = None
        if until == "song":
            song = song_of(self.fpp.status())
            if not song:
                return "not_running", "No song is playing right now."
        groups = {g.get("id"): g for g in self.fpp.audio_groups() if isinstance(g, dict)}
        done = []
        try:
            for c in r["cards"]:
                bands = self._saved_bands(groups, c)
                if bands is None:
                    continue
                self.fpp.eq_update(c["group"], c["card"], c["channels"], reduced(bands, strength, c["mid"]))
                done.append(c)
        except FPPError:
            for c in done:
                self._put_back(groups, c)
            raise
        if not done:
            raise NotReady("FPP's EQ settings changed. Open the Remote Buttons page to check them.")
        now = time.time()
        if until == "time":
            off_at = now + (seconds if seconds is not None else minutes * 60)
        else:
            off_at = None
        with self.lock:
            self.active = {"strength": strength, "until": until, "off_at": off_at, "song": song,
                           "since": now, "button": button, "source": source,
                           "cards": [{k: c[k] for k in ("group", "card", "channels", "node", "index")} for c in done]}
            self._save()
        log.info("bass reduction on: %s, %s%s", strength, self._until_text(self.active),
                 f" (button {button})" if button else f" ({source})")
        self._ensure_thread()
        self.wake.set()
        return "ok", self.message(strength, until, minutes, seconds)

    @staticmethod
    def message(strength, until, minutes=None, seconds=None):
        label = STRENGTHS[strength]["label"].lower()
        if until == "song":
            return f"Bass reduced ({label}) until this song ends."
        if until == "time":
            if seconds is not None:
                return f"Bass reduced ({label}) for {seconds} seconds."
            return f"Bass reduced ({label}) for {minutes} minute{'s' if minutes != 1 else ''}."
        if until == "during":
            return f"Bass reduced ({label}) while it plays."
        return f"Bass reduced ({label}) until someone restores it."

    @staticmethod
    def _until_text(active):
        until = active["until"]
        if until == "time":
            return f"for {max(1, round(active['off_at'] - active['since']))} s"
        return {"song": "until the song ends", "during": "while its activity runs"}.get(until, "until restored")

    def restore(self, reason):
        """Put the owner's saved EQ back. True if a reduction was on. If FPP can't be reached it
        keeps trying in the background (and returns True)."""
        with self.lock:
            active = self.active
            if not active:
                return False
            try:
                groups = {g.get("id"): g for g in self.fpp.audio_groups() if isinstance(g, dict)}
                for c in active["cards"]:
                    self._put_back(groups, c, strict=True)
            except FPPError as e:
                log.warning("could not put the bass back yet (%s); trying again", e)
                active["restoring"] = reason
                self._save()
                self._ensure_thread()
                return True
            self.active = None
            self._save()
        log.info("bass back to normal: %s", reason)
        return True

    def _saved_bands(self, groups, card):
        g = groups.get(card["group"]) or {}
        for m in g.get("members") or []:
            if isinstance(m, dict) and m.get("cardId") == card["card"]:
                eq = m.get("eq") or {}
                if eq.get("enabled") and isinstance(eq.get("bands"), list) and eq["bands"]:
                    return [dict(b) for b in eq["bands"]]
        return None

    def _put_back(self, groups, card, strict=False):
        bands = self._saved_bands(groups, card)
        if bands is None:
            return          # the owner turned that EQ off (or removed the card): nothing to put back
        try:
            self.fpp.eq_update(card["group"], card["card"], card["channels"], bands)
        except FPPError:
            if strict:
                raise

    def shutdown(self):
        """The button page is stopping (Remote Buttons turned off, or FPP stopping): normal sound."""
        try:
            self.restore("Remote Buttons stopped")
        except Exception as e:      # noqa: BLE001  (never hold up the stop)
            log.warning("bass: %s", e)

    # --- what the phone shows ------------------------------------------------------------

    def state(self, status=None):
        """{"strength", "until", "button", "left"} while a reduction is on, else None. "left": seconds,
        for a timed reduction or one that ends with the song (FPP's own count); None otherwise."""
        with self.lock:
            a = self.active
            if not a:
                return None
            left = None
            if a["until"] == "time":
                left = max(0, int(a["off_at"] - time.time()))
            elif a["until"] == "song" and isinstance(status, dict):
                try:
                    left = max(0, int(float(status.get("seconds_remaining") or 0)))
                except (TypeError, ValueError):
                    left = None
            return {"strength": a["strength"], "until": a["until"], "button": a.get("button"),
                    "source": a.get("source"), "left": left}

    def active_for(self, button_id):
        with self.lock:
            return bool(self.active) and self.active.get("button") == button_id

    # --- a press of a button with the bass option ----------------------------------------

    def pressed(self, button_id, test=False):
        """After a press that worked. Never raises: the button's own result stands. test: the owner's
        test from the Buttons tab, after which the bass goes back to normal by itself."""
        try:
            self._pressed(button_id, test)
        except (NotReady, FPPError) as e:
            log.warning("bass reduction for button %s: %s", button_id, e)
        except Exception as e:      # noqa: BLE001
            log.warning("bass reduction for button %s: %s", button_id, e)

    def _pressed(self, button_id, test=False):
        r = self.relay
        button, action = r.buttons.get(button_id), r.actions.get(button_id)
        spec = (button or {}).get("bass")
        if not spec or action is None:
            return
        when = spec.get("when", "now")
        strength = spec.get("strength", DEFAULT_STRENGTH)
        hold = {"strength": strength, "until": spec.get("until", "restore"), "minutes": spec.get("minutes")}
        if test:
            hold.update(until="time", minutes=None, seconds=TEST_SECONDS)
        source = "test" if test else "option"
        if when == "now":
            self.reduce(strength, hold["until"], hold["minutes"], button=button_id, source=source,
                        seconds=hold.get("seconds"))
            return
        watch = r.effects._watch(action)
        job = {"phase": when, "watch": watch, "since": time.time(), "seen": False, "button": button_id,
               "source": source, "spec": hold}
        if when == "during":
            self.reduce(strength, "during", button=button_id, source=source)
        with self.lock:
            self.jobs = [j for j in self.jobs if j.get("button") != button_id] + [job]
            self._save()
        self._ensure_thread()
        self.wake.set()

    # --- the loop ------------------------------------------------------------------------

    def _ensure_thread(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.thread = threading.Thread(target=self._loop, daemon=True, name="bass")
            self.thread.start()

    def _loop(self):
        while True:
            with self.lock:
                if not self.active and not self.jobs:
                    self.thread = None
                    return
            try:
                self.step()
            except Exception as e:      # noqa: BLE001
                log.warning("bass: %s", e)
            self.wake.wait(1.0)
            self.wake.clear()

    def step(self):
        """One look: timers, the song ending, FPP's audio restarting, and pending jobs. (Tests call it.)"""
        now = time.time()
        with self.lock:
            active = dict(self.active) if self.active else None
            jobs = list(self.jobs)
        status = None
        if jobs or (active and active["until"] == "song"):
            try:
                status = self.fpp.status()
            except FPPError:
                return
        if active:
            if active.get("restoring"):
                self.restore(active["restoring"])
            elif active["until"] == "time" and now >= active["off_at"]:
                self.restore("its time was up")
            elif active["until"] == "song" and song_of(status) != active["song"]:
                self.restore("the song ended")
            elif time.monotonic() - self.node_checked >= NODE_CHECK:
                self.node_checked = time.monotonic()
                self._check_nodes(active)
        if not jobs:
            return
        keep = []
        for job in jobs:
            on = self.relay.effects._active(job["watch"], status)
            if on:
                job["seen"] = True
            if job["watch"]["kind"] in ("stopped", "tapestop"):
                over = not on
            else:
                over = (job["seen"] and not on) or (not job["seen"] and now - job["since"] > GRACE)
            over = over or now - job["since"] > LONGEST
            if not over:
                keep.append(job)
            elif job["phase"] == "during":
                with self.lock:
                    mine = self.active and self.active.get("button") == job["button"] and self.active["until"] == "during"
                if mine:
                    self.restore("the announcement ended")
            else:
                spec = job["spec"]
                try:
                    self.reduce(spec["strength"], spec["until"], spec.get("minutes"), button=job["button"],
                                source=job.get("source", "option"), seconds=spec.get("seconds"))
                except (NotReady, FPPError) as e:
                    log.warning("bass reduction after button %s: %s", job["button"], e)
        with self.lock:
            added = [j for j in self.jobs if not any(j is k for k in jobs)]
            self.jobs = keep + added
            self._save()

    def _check_nodes(self, active):
        """If FPP's audio restarted (its EQ nodes are new), the reduction is gone: forget it."""
        try:
            sinks = self.fpp.audio_sinks()
        except FPPError:
            return
        if any(sinks.get(c["node"]) != c["index"] for c in active["cards"]):
            with self.lock:
                if self.active and self.active.get("since") == active["since"]:
                    self.active = None
                    self._save()
            log.info("bass back to normal: FPP's audio restarted")

    # --- kept across restarts ------------------------------------------------------------

    @property
    def path(self):
        return self.relay.data / "bass.json"

    def _load(self):
        try:
            saved = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        if not isinstance(saved, dict):
            return {}
        active = saved.get("active")
        if not (isinstance(active, dict) and active.get("strength") in STRENGTHS and isinstance(active.get("cards"), list)):
            active = None
        jobs = [j for j in saved.get("jobs") or [] if isinstance(j, dict) and j.get("phase") in ("during", "after")]
        return {"active": active, "jobs": jobs}

    def _save(self):
        try:
            if not self.active and not self.jobs:
                self.path.unlink(missing_ok=True)
                return
            tmp = self.path.with_name(f"bass.json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps({"active": self.active, "jobs": self.jobs}))
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("could not save bass.json: %s", e)
