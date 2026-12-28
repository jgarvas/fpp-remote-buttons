"""What a button does. Each action checks its own settings and knows how risky it is.

Risk decides what the editor warns about and when a profile's PIN is asked:
  SAFE     announcements, pause, resume, bass reduction
  CAUTION  anything that changes or ends the show; asks for the PIN if the profile has one
           (the emergency off button goes only in profiles that have one)

FPP commands not in ALLOWED_COMMANDS are never allowed behind a link, whatever the settings say.
"""
import time
from pathlib import Path

from . import bass as bass_mod
from . import tapestop
from .fpp import FPPError

SAFE, CAUTION = "safe", "caution"

# The only FPP commands a button may run: ones that drive the show itself. Anything else is refused,
# including commands that run other commands (If, Trigger Command Preset...), which could reach Reboot or
# Run Script indirectly; system and audio setup; GPIO; and commands other plugins add, which could do
# anything. Names are FPP's, from /api/commands. assets/remote-buttons.js keeps the same list for the editor.
ALLOWED_COMMANDS = frozenset({
    # playlists and the schedule
    "Start Playlist", "Start Playlist At Item", "Start Playlist At Random Item",
    "Insert Playlist After Current", "Insert Playlist Immediate", "Insert Random Item From Playlist",
    "Next Playlist Item", "Prev Playlist Item", "Restart Playlist Item",
    "Pause Playlist", "Resume Playlist", "Toggle Playlist", "Set Playlist Repeat",
    "Stop Gracefully", "Stop Now", "Start Next Scheduled Item", "Extend Schedule",
    # effects, overlays and outputs
    "Effect Start", "Effect Stop", "Effects Stop", "FSEQ Effect Start", "FSEQ Effect Stop", "All Lights Off",
    "Overlay Model Clear", "Overlay Model Effect", "Overlay Model Fill", "Overlay Model State",
    "Outputs Off", "Outputs On",
    # media and volume
    "Play Media", "Stop Media", "Stop All Media", "Stop Media Slot", "Set Slot Volume",
    "Volume Set", "Volume Adjust", "Volume Increase", "Volume Decrease",
    # Announcement Assistant, a show plugin this plugin already supports
    "Announcement Assistant - Play", "Announcement Assistant - Stop",
})

TAPESTOP_MESSAGES = {
    "spinup": "The show is stopping for an announcement. It picks up again right after.",
    "pause": "The show is stopping for an announcement. It stays paused until someone resumes it.",
    "stop": "The show is stopping for an announcement, then it ends.",
}

ANNOUNCE_MESSAGES = {
    "ok": "Announcement is playing.",
    "busy": "Another announcement is still playing. Try again when it ends.",
    "not_played": "The announcement didn't start. Please try again.",
}


def _need(spec, key, kind, check=lambda v: True, why=""):
    value = spec.get(key)
    if not isinstance(value, kind) or isinstance(value, bool) and kind is not bool or not check(value):
        raise ValueError(f"needs {key}{': ' + why if why else ''}")
    return value


class Action:
    type = ""
    risk = SAFE
    uses_hours = False      # default for the button's "hours" rule

    def __init__(self, spec, relay):
        self.spec, self.relay = spec, relay
        self.validate()

    @property
    def fpp(self):
        return self.relay.fpp

    def validate(self):
        pass

    def ready(self):
        """False while the button can't work yet (e.g. its audio file isn't there). People don't see it then."""
        return True

    def run(self, link):
        """Returns (result for the log, message for the person)."""
        raise NotImplementedError


class AnnouncementAssistant(Action):
    """Plays an Announcement Assistant slot, for people who already use that plugin."""
    type = "aa"
    uses_hours = True

    def validate(self):
        _need(self.spec, "slot", int, lambda v: 1 <= v <= 6, "1-6, as shown in Announcement Assistant")

    def run(self, link):
        with self.relay.announce_lock:
            result = "busy" if self.relay.tapestop.running else self.fpp.announce(self.spec["slot"])
        return result, ANNOUNCE_MESSAGES[result]


class Announcement(Action):
    """Plays an audio file over the show and turns the show down meanwhile. Needs no other plugin.

    Uses FPP's own Media Slot commands: the show plays on slot 1, announcements on 2-5.
    mode "tapestop" instead slows the show to a stop like a tape, plays the file, then does what
    "after" says: spin the show back up, keep it paused, or stop it (see tapestop.py).
    """
    type = "announce"
    uses_hours = True

    def validate(self):
        _need(self.spec, "file", str, bool, "an audio file in FPP's music folder")
        self.mode = self.spec.get("mode", "duck")
        if self.mode not in ("duck", "tapestop"):
            raise ValueError("mode is 'duck' or 'tapestop'")
        if self.mode == "tapestop":
            tapestop.check(self.spec)
        elif "after" in self.spec or "tapestop" in self.spec:
            raise ValueError("'after' and 'tapestop' only go with mode 'tapestop'")
        # Keeping the show paused or stopping it changes the show, like a stop button.
        self.risk = CAUTION if self.mode == "tapestop" and self.spec.get("after", "spinup") != "spinup" else SAFE
        self.duck = self.spec.get("duck", 25)
        self.restore = self.spec.get("restore")      # None: FPP's saved mixer level for the show
        self.volume = self.spec.get("volume", 100)   # the clip's own level; 100 plays it as recorded

        self.busy = self.spec.get("busy", "ignore")
        for name, value in (("duck", self.duck), ("restore", self.restore), ("volume", self.volume)):
            if name == "restore" and value is None:
                continue
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 100:
                raise ValueError(f"{name} is a volume from 0 to 100")
        if self.busy not in ("ignore", "interrupt"):
            raise ValueError("busy is 'ignore' or 'interrupt'")

    def ready(self):
        # FPP plays files by their path in its music folder. The sample buttons name files that a new
        # install doesn't have yet, so they stay hidden until the owner picks or uploads one.
        file = Path(self.spec["file"])
        return (file if file.is_absolute() else self.relay.media_dir / "music" / file).is_file()

    def run(self, link, volume=None):
        """volume: the owner's test from the button editor, at the slider's level before it is saved."""
        with self.relay.announce_lock:
            if self.relay.tapestop.running:
                return "busy", ANNOUNCE_MESSAGES["busy"]
            playing = self.fpp.announcement_slots()
            if playing and self.busy == "ignore":
                return "busy", ANNOUNCE_MESSAGES["busy"]
            for slot in playing:
                self.fpp.command("Stop Media Slot", str(slot))
            if self.mode == "tapestop":
                if playing:
                    self.relay.ducker.restore_soon(None)    # the one cut off had turned the show down
                try:
                    self.relay.tapestop.start(self, link, volume)
                    return "ok", TAPESTOP_MESSAGES[self.spec.get("after", "spinup")]
                except tapestop.NotPossible as e:
                    self.relay.log.info("tape stop not possible (%s); playing the announcement as usual", e)
            slot = 2
            generation = self.relay.ducker.duck(self.duck, self.restore)
            try:
                # Always set, 100 included: FPP starts an idle slot's next stream at the last level
                # it was given, so this clip never inherits another's (or a live test's) level.
                self.fpp.command("Set Slot Volume", str(slot), str(self.volume if volume is None else volume))
                self.fpp.command("Play Media", self.spec["file"], "1", "0", str(slot))
                for _ in range(32):
                    time.sleep(0.25)
                    if self.fpp.slot_playing(slot):
                        self.relay.ducker.watch(generation, slot)
                        return "ok", ANNOUNCE_MESSAGES["ok"]
            except FPPError:
                self.relay.ducker.restore_soon(generation)
                raise
            self.relay.ducker.restore_soon(generation)
            return "not_played", ANNOUNCE_MESSAGES["not_played"]


class Pause(Action):
    """Inserts a dark playlist for N minutes; FPP then continues the song where it left off.
    Optionally plays an announcement once the show is dark, e.g. "the show is taking a short break"."""
    type = "pause"
    uses_hours = True

    def validate(self):
        _need(self.spec, "minutes", int, lambda v: v > 0)
        _need(self.spec, "playlist", str, bool)
        self.then = None
        if "then" in self.spec:
            self.then = build(self.spec["then"], self.relay)
            if self.then.type not in ("aa", "announce"):
                raise ValueError("'then' must be an announcement")

    def run(self, link):
        r = self.relay
        with r.show_lock:
            status = self.fpp.status()
            if r.is_off(status):
                return "not_running", "The show isn't running right now."
            if r.is_paused(status):
                return "already_paused", "The show is already paused."
            if r.is_running_extra(status):
                return "refused", "Something else is on, so the show is already on hold."
            # If this runs past closing time, FPP finishes the song and closes normally.
            if not r.insert(self.spec["playlist"]):
                return "not_confirmed", "Pause was sent, but the show hasn't paused yet."
        if self.then:
            # Once the show is dark, so the explanation never talks over the music. The pause stands
            # even if the clip can't play (e.g. its file was deleted).
            try:
                result = self.then.run(link)[0] if self.then.ready() else "missing file"
                if result != "ok":
                    r.log.warning("show paused, but its announcement did not play: %s", result)
            except FPPError as e:
                r.log.warning("show paused, but its announcement failed: %s", e)
        return "ok", f"Show paused. It continues in {self.spec['minutes']} minutes."


class Resume(Action):
    """Ends a pause early, or a playlist button's playlist if this person may start it.

    Kept for settings made before pause and playlist buttons offered this themselves: while what
    they started is running, those buttons turn into "Resume show now" (Relay.resume_button)."""
    type = "resume"

    def run(self, link):
        return self.relay.resume(link)


class Playlist(Action):
    """Interrupts the show with a playlist, e.g. emergency lights. The show continues when it ends."""
    type = "playlist"
    risk = CAUTION

    def validate(self):
        _need(self.spec, "playlist", str, bool)

    def run(self, link):
        r, name = self.relay, self.spec["playlist"]
        label = r.label_for(self)
        with r.show_lock:
            status = self.fpp.status()
            if r.playing(status, {name}):
                return "already_on", f"{label} is already on."
            if r.playing(status, r.closing_playlists):
                return "refused", "The show is powering down, so that can't start now."
            if r.tapestop.running or r.tapestop.held(status):
                return "refused", "The show is stopped for an announcement. Resume it first."
            if r.insert(name):
                return "ok", f"{label} is on. Press Resume to end it."
            return "not_confirmed", f"{label} was sent, but it hasn't started yet."


class Stop(Action):
    """Ends the show. "graceful" lets the current song finish. "now" stops at once, then runs an
    optional closing playlist (a stop skips the show's own lead-out) and an optional announcement.
    "tapestop" is "now" after the music winds down like a tape machine switched off."""
    type = "stop"
    risk = CAUTION

    def validate(self):
        self.mode = self.spec.get("mode", "now")
        if self.mode not in ("now", "graceful", "tapestop"):
            raise ValueError("mode is 'now', 'graceful' or 'tapestop'")
        if self.mode == "tapestop":
            tapestop.check(self.spec, tapestop.STOP_KEYS)
        elif "tapestop" in self.spec:
            raise ValueError("'tapestop' settings only go with mode 'tapestop'")
        if "playlist" in self.spec:
            _need(self.spec, "playlist", str, bool)
        self.then = None
        if "then" in self.spec:
            if self.mode == "graceful":
                raise ValueError("'then' only works with mode 'now' or 'tapestop'")
            self.then = build(self.spec["then"], self.relay)
            if self.then.type not in ("aa", "announce"):
                raise ValueError("'then' must be an announcement")

    def run(self, link):
        r = self.relay
        with r.show_lock:
            if r.is_off(self.fpp.status()):
                return "not_running", "The show is already stopped."
            if self.mode == "graceful":
                self.fpp.command("Stop Gracefully")
                return "ok", "The show will stop when the current song ends."
            if self.mode == "tapestop":
                try:
                    r.tapestop.wind_down(self)
                except tapestop.NotPossible as e:
                    r.log.info("tape stop not possible (%s); stopping right away", e)
            outcome = r.end_show("Show stopped for tonight.", self.spec.get("playlist"))
            r.tapestop.forget()
        if self.then:
            # After the stop, not before: stopping the show also cuts off announcements. The stop
            # stands even if the clip can't play (e.g. its file was deleted).
            try:
                result = self.then.run(link)[0] if self.then.ready() else "missing file"
                if result != "ok":
                    r.log.warning("show stopped, but its announcement did not play: %s", result)
            except FPPError as e:
                r.log.warning("show stopped, but its announcement failed: %s", e)
        return outcome


class Command(Action):
    """Runs one FPP command with fixed arguments, like Big Buttons. FPP doesn't confirm the result."""
    type = "command"
    risk = CAUTION

    def validate(self):
        name = _need(self.spec, "command", str, bool)
        args = self.spec.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, (str, int, float)) for a in args):
            raise ValueError("args is a list of values")
        if not is_allowed(name):
            raise ValueError(f"the FPP command {name!r} can't be used behind a link")

    def run(self, link):
        name = self.spec["command"]
        if not is_allowed(name):      # settings files can be edited by hand; check again
            return "refused", "That button isn't allowed."
        self.fpp.command(name, *(str(a) for a in self.spec.get("args", [])))
        return "ok", "Sent."


class Effect(Action):
    """Turns one of FPP's effects (an .eseq file in its effects folder) on, off, or the other way
    from how it is now. On loops it in the background, over whatever else is playing."""
    type = "effect"
    risk = CAUTION
    DOS = ("on", "off", "toggle")

    def validate(self):
        name = _need(self.spec, "effect", str, bool)
        if "/" in name or name.startswith("."):
            raise ValueError("effect is the name of an effect in FPP's effects folder")
        if self.spec.get("do", "toggle") not in self.DOS:
            raise ValueError("do is 'on', 'off' or 'toggle'")

    def effect_name(self):
        """As FPP names it while it runs: without .eseq."""
        name = self.spec["effect"]
        return name[:-5] if name.lower().endswith(".eseq") else name

    def run(self, link):
        name, do = self.effect_name(), self.spec.get("do", "toggle")
        if do == "toggle":
            do = "off" if name in self.fpp.running_effects() else "on"
        if do == "on":
            # effect, start channel (the file's own), loop, in the background, only if not running, model
            self.fpp.command("Effect Start", name, "", "true", "true", "true", "")
            return "ok", f"{name} is on."
        self.fpp.command("Effect Stop", name)
        return "ok", f"{name} is off."


class Bass(Action):
    """Turns the bass down in the show's audio through FPP's EQ: until someone restores it, until
    the song ends, or for some minutes (see bass.py). While it's on, the button that turned it on
    becomes "Restore normal bass" on the phone. Hidden from people until FPP's EQ is set up."""
    type = "bass"
    uses_hours = True

    def validate(self):
        bass_mod.check_hold(self.spec, "")
        extra = set(self.spec) - {"type", "strength", "until", "minutes"}
        if extra:
            raise ValueError(f"unknown settings: {', '.join(sorted(extra))}")

    def ready(self):
        return self.relay.bass.ready()

    def run(self, link, seconds=None):
        """seconds: the owner's test from the Buttons tab, which turns it back to normal by itself."""
        s = self.spec
        try:
            if seconds is not None:
                return self.relay.bass.reduce(s.get("strength", bass_mod.DEFAULT_STRENGTH), "time", seconds=seconds,
                                              button=self.relay.button_of(self), source="test")
            return self.relay.bass.reduce(s.get("strength", bass_mod.DEFAULT_STRENGTH), s.get("until", "restore"),
                                          s.get("minutes"), button=self.relay.button_of(self))
        except bass_mod.NotReady as e:
            self.relay.log.warning("bass reduction not possible: %s", e)
            return "not_ready", "Bass reduction isn't working right now. Please tell the show's owner."


class Offline(Action):
    """Emergency off: takes the button page off the internet (every way in: Funnel, Cloudflare,
    port forwarding) until the owner clicks Make public. The show keeps running, and links keep
    working on the home network. Only allowed in a profile with a PIN (Relay._validate)."""
    type = "offline"
    risk = CAUTION
    DELAY = 3       # seconds: let the reply reach the phone before the tunnel it came through goes

    def run(self, link):
        cut = getattr(self.relay, "cut_off", None)
        if cut is None:
            return "error", "That button can't work here."
        cut(f"{link['name']} pressed {self.relay.label_for(self)}", self.DELAY)
        return "ok", ("Done. In a few seconds the buttons go off the internet; links work only on the home "
                      "network until the owner turns remote access back on in FPP.")


def is_allowed(command):
    return command in ALLOWED_COMMANDS


TYPES = {cls.type: cls for cls in (AnnouncementAssistant, Announcement, Pause, Resume, Playlist, Stop, Command,
                                       Effect, Bass, Offline)}


def build(spec, relay):
    if not isinstance(spec, dict) or spec.get("type") not in TYPES:
        raise ValueError(f"unknown action type {spec.get('type') if isinstance(spec, dict) else spec!r}")
    return TYPES[spec["type"]](spec, relay)
