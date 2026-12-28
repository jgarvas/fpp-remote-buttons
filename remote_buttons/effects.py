"""An effect that goes with another button: "also turn on an effect".

A button (announcement, Announcement Assistant, pause, playlist, stop or bass reduction) may carry
    "effect": {"name": "QR Sign", "when": "during" | "now" | "after", "minutes": 10}
- during: on when the press works, off again when the button's activity ends;
- now:    on when the press works, and left on;
- after:  on when the button's activity ends, and left on.
"minutes" (now/after only) turns it off again after that long.

The button only ever turns off an effect it turned on itself: one that was already running when
it would have started it (from the show's playlist, an effect button, FPP) is left alone.

Pending work (watching an activity, a timer) is kept in effects.json in the data folder, so a
restart of the button page picks it up again instead of leaving an effect on for good.
"""
import json
import logging
import os
import threading
import time

from .fpp import FPPError

log = logging.getLogger("remote-buttons")

WHENS = {
    "announce": ("during", "now", "after"),
    "aa": ("during", "now", "after"),
    "pause": ("during", "now", "after"),
    "playlist": ("during", "now", "after"),
    "stop": ("now", "after"),
    "bass": ("during", "now", "after"),
}
GRACE = 20          # seconds an activity may take to show in FPP's status before it counts as over
LONGEST = 6 * 3600  # stop watching an activity after this long, whatever happens
MAX_MINUTES = 1440


def check(spec, action_type):
    """Raises ValueError for a bad "effect" setting on a button of this type."""
    if action_type not in WHENS:
        raise ValueError("an effect can't go with this kind of button")
    if not isinstance(spec, dict):
        raise ValueError("effect is {name, when, minutes}")
    name = spec.get("name")
    if not isinstance(name, str) or not name or "/" in name or name.startswith("."):
        raise ValueError("effect name is the name of an effect in FPP's effects folder")
    when = spec.get("when", "during" if "during" in WHENS[action_type] else "now")
    if when not in WHENS[action_type]:
        raise ValueError(f"effect when is one of {', '.join(WHENS[action_type])} for this button")
    if "minutes" in spec:
        m = spec["minutes"]
        if when == "during":
            raise ValueError("effect minutes only go with 'now' or 'after'")
        if not isinstance(m, int) or isinstance(m, bool) or not 1 <= m <= MAX_MINUTES:
            raise ValueError(f"effect minutes is 1-{MAX_MINUTES}")
    extra = set(spec) - {"name", "when", "minutes"}
    if extra:
        raise ValueError(f"effect has unknown settings: {', '.join(sorted(extra))}")


def plain(name):
    return name[:-5] if name.lower().endswith(".eseq") else name


class EffectKeeper:
    def __init__(self, relay):
        self.relay = relay
        self.lock = threading.Lock()
        self.wake = threading.Event()
        self.thread = None
        self.jobs = self._load()
        if self.jobs:
            self._ensure_thread()

    # --- what a press starts -------------------------------------------------------------

    def pressed(self, button_id):
        """After a press that worked. Never raises: the button's own result stands."""
        try:
            self._pressed(button_id)
        except Exception as e:      # noqa: BLE001  (FPP down, file trouble: log it, never fail the press)
            log.warning("effect for button %s: %s", button_id, e)

    def _pressed(self, button_id):
        r = self.relay
        button, action = r.buttons.get(button_id), r.actions.get(button_id)
        spec = (button or {}).get("effect")
        if not spec:
            return
        name = plain(spec["name"])
        when = spec.get("when", "during" if "during" in WHENS[action.type] else "now")
        minutes = spec.get("minutes")
        now = time.time()
        with self.lock:
            if when == "after":
                self.jobs.append({"effect": name, "phase": "after", "watch": self._watch(action),
                                  "since": now, "seen": False, "minutes": minutes, "button": button_id})
            else:
                ours = self._turn_on(name, button_id)
                if when == "during":
                    self.jobs.append({"effect": name, "phase": "during", "watch": self._watch(action),
                                      "since": now, "seen": False, "ours": ours, "button": button_id})
                elif minutes and ours:
                    self.jobs.append({"effect": name, "phase": "timer", "off_at": now + minutes * 60,
                                      "ours": True, "button": button_id})
            self._save()
        self._ensure_thread()
        self.wake.set()

    def _watch(self, action):
        """What to watch to know the button's activity has ended."""
        if action.type == "announce" and getattr(action, "mode", None) == "tapestop" and self.relay.tapestop.running:
            return {"kind": "tapestop"}
        if action.type in ("announce", "aa"):
            return {"kind": "audio"}
        if action.type == "pause":
            return {"kind": "pause"}
        if action.type == "playlist":
            return {"kind": "playlist", "playlist": action.spec["playlist"]}
        if action.type == "bass":
            return {"kind": "bass", "button": self.relay.button_of(action)}
        return {"kind": "stopped"}

    def _turn_on(self, name, button_id):
        """Starts the effect unless it is running. True if this button started it (and so may turn it off)."""
        fpp = self.relay.fpp
        if name in fpp.running_effects():
            # Already on. If an earlier press of ours turned it on, this press takes that over, so the
            # effect stays on until the later of the two ends.
            for job in self.jobs:
                if job.get("effect") == name and job.get("ours"):
                    job["ours"] = False
                    return True
            return False
        fpp.command("Effect Start", name, "", "true", "true", "true", "")
        log.info("effect %s on (button %s)", name, button_id)
        return True

    def _turn_off(self, job):
        if not job.get("ours"):
            return
        try:
            self.relay.fpp.command("Effect Stop", job["effect"])
            log.info("effect %s off (button %s)", job["effect"], job.get("button"))
        except FPPError as e:
            log.warning("could not turn effect %s off: %s", job["effect"], e)

    # --- the loop ------------------------------------------------------------------------

    def _ensure_thread(self):
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            self.thread = threading.Thread(target=self._loop, daemon=True, name="effects")
            self.thread.start()

    def _loop(self):
        while True:
            with self.lock:
                if not self.jobs:
                    self.thread = None
                    return
            try:
                self.step()
            except Exception as e:      # noqa: BLE001
                log.warning("effects: %s", e)
            self.wake.wait(1.0)
            self.wake.clear()

    def step(self):
        """One look at FPP: end activities that are over, run timers. (Tests call this directly.)"""
        now = time.time()
        with self.lock:
            jobs = list(self.jobs)
        if not jobs:
            return
        status = None
        if any("watch" in j for j in jobs):
            try:
                status = self.relay.fpp.status()
            except FPPError:
                return              # look again next second
        keep = []
        for job in jobs:
            if job["phase"] == "timer":
                if now >= job["off_at"]:
                    self._turn_off(job)
                else:
                    keep.append(job)
                continue
            active = self._active(job["watch"], status)
            if active:
                job["seen"] = True
            if job["watch"]["kind"] in ("stopped", "tapestop", "bass"):
                over = not active       # these are known at once; no waiting for them to show up
            else:
                over = (job["seen"] and not active) or (not job["seen"] and now - job["since"] > GRACE)
            over = over or now - job["since"] > LONGEST
            if not over:
                keep.append(job)
            elif job["phase"] == "during":
                self._turn_off(job)
            else:       # after
                try:
                    with self.lock:
                        ours = self._turn_on(job["effect"], job.get("button"))
                except FPPError as e:
                    log.warning("could not turn effect %s on: %s; trying again", job["effect"], e)
                    keep.append(job)
                    continue
                if job.get("minutes") and ours:
                    keep.append({"effect": job["effect"], "phase": "timer", "ours": True,
                                 "off_at": now + job["minutes"] * 60, "button": job.get("button")})
        with self.lock:
            # Jobs added while this step ran are kept as they are.
            added = [j for j in self.jobs if not any(j is k for k in jobs)]
            self.jobs = keep + added
            self._save()

    def _active(self, watch, status):
        r, kind = self.relay, watch["kind"]
        if kind == "tapestop":
            return r.tapestop.running
        if kind == "audio":
            return any(s.get("slot", 1) > 1 and s.get("status") == "playing" for s in status.get("streamSlots") or [])
        if kind == "pause":
            return r.is_paused(status)
        if kind == "playlist":
            return r.playing(status, {watch["playlist"]})
        if kind == "bass":
            return r.bass.active_for(watch.get("button"))
        return not r.is_off(status)        # stopped: active while the show still runs

    # --- kept across restarts ------------------------------------------------------------

    @property
    def path(self):
        return self.relay.data / "effects.json"

    def _load(self):
        try:
            jobs = json.loads(self.path.read_text())
            return [j for j in jobs if isinstance(j, dict) and j.get("phase") in ("during", "after", "timer")]
        except (OSError, ValueError):
            return []

    def _save(self):
        try:
            if not self.jobs:
                self.path.unlink(missing_ok=True)
                return
            tmp = self.path.with_name(f"effects.json.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self.jobs))
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("could not save effects.json: %s", e)
