"""Who may press what, the rules around each press, and the show-state helpers actions share."""
import hmac
import json
import logging
import os
import re
import threading
import time
from collections import deque
from datetime import datetime
from datetime import time as clock
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import actions
from . import bass as bass_mod
from .tapestop import TapeStop
from .effects import EffectKeeper
from . import effects as effects_mod
from .fpp import FPP, IDLE, FPPError
from .breaker import limits as breaker_limits
from .pins import PinGuard, valid_hash

log = logging.getLogger("remote-buttons")

ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")      # button ids appear in URLs and CSS
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")


def local_zone(fpp=None):
    """The player's timezone, e.g. ZoneInfo("America/New_York"), or None to use the system's local
    time. FPP's own TimeZone setting comes first, read through FPP's API: on some players
    /etc/timezone is missing and /etc/localtime is a copy rather than a link, so neither names it."""
    names = [fpp.setting("TimeZone") if fpp else None]
    try:
        names.append(Path("/etc/timezone").read_text().strip())
    except OSError:
        pass
    try:
        target = str(Path("/etc/localtime").resolve())
        if "zoneinfo/" in target:
            names.append(target.split("zoneinfo/", 1)[1])
    except OSError:
        pass
    for name in names:
        if not isinstance(name, str) or not name:
            continue
        try:
            return ZoneInfo(name)
        except (ValueError, KeyError, ZoneInfoNotFoundError):
            continue
    return None



# The visitors' note the plugin writes, in its old and current wording. Only these follow the owner's
# "keep the log for" setting; a note the owner wrote is shown as written.
DEFAULT_NOTICE = re.compile(r"^(Button presses are logged with your name|"
                            r"Page openings, button presses and PIN attempts are logged with your name) and kept for \d+ days?\.$")


def default_notice(notice, days):
    if isinstance(notice, str) and DEFAULT_NOTICE.match(notice.strip()) and isinstance(days, int):
        return f"Page openings, button presses and PIN attempts are logged with your name and kept for {days} day{'s' if days != 1 else ''}."
    return notice

class Relay:
    log = log

    def __init__(self, cfg, base, previous=None, alerts=None):
        """previous: the Relay these settings replace, so locks, PIN lockouts, an announcement's
        volume restore and cooldowns carry over a settings reload."""
        self.title = cfg.get("title", "Remote Buttons")
        self.protect = breaker_limits(cfg)      # safety switch and link-guessing limits
        self.log_days = cfg.get("log_days", 30)
        self.notice = default_notice(cfg.get("notice", ""), self.log_days)
        self.playlist_cache = {}                # playlist name -> (fetched at, file), for up_next
        if not isinstance(self.log_days, int) or isinstance(self.log_days, bool) or not 1 <= self.log_days <= 365:
            raise ValueError("log_days is 1-365")
        # Advanced: keep ffmpeg in memory for tape stops (slow players only; see tapestop.py).
        self.tapestop_warm = cfg.get("tapestop_warm", True)     # on unless the owner turned it off
        if not isinstance(self.tapestop_warm, bool):
            raise ValueError("tapestop_warm is true or false")
        self.hours = None   # no hours: buttons work around the clock
        if "hours" in cfg:
            self.hours = tuple(clock.fromisoformat(cfg["hours"][k]) for k in ("start", "end"))
        self.client_ip_header = cfg.get("client_ip_header")   # set by the tunnel in use, if any
        self.fpp = FPP(**cfg["fpp"])
        self.data = base / cfg.get("data_dir", "data")
        self.data.mkdir(parents=True, exist_ok=True)
        # FPP's media folder: its config/ holds the mixer levels the owner set for each audio slot.
        media = cfg.get("media_dir") or os.environ.get("MEDIADIR")
        if not media and self.data.parent.name == "plugindata":
            media = self.data.parent.parent
        self.media_dir = Path(media or "/home/fpp/media")
        self.eq_conf = cfg.get("eq_conf") or bass_mod.CONF     # FPP's generated audio config (tests override)
        if cfg.get("timezone"):
            self.tz = ZoneInfo(cfg["timezone"])
        elif previous and previous.tz is not None:
            self.tz = previous.tz               # found once; settings reloads don't ask FPP again
        else:
            self.tz = local_zone(self.fpp)
        if previous:
            self.show_lock, self.announce_lock, self.audit_lock = (
                previous.show_lock, previous.announce_lock, previous.audit_lock)
        else:
            self.show_lock = threading.Lock()   # one show change at a time
            self.announce_lock = threading.Lock()
            self.audit_lock = threading.Lock()
        self.alerts = alerts

        self.buttons = {}
        for b in cfg["buttons"]:
            if not ID.match(str(b.get("id", ""))):
                raise ValueError(f"button id {b.get('id')!r}: use lowercase letters, digits, - and _")
            if b["id"] in self.buttons:
                raise ValueError("button ids must be unique")
            self.buttons[b["id"]] = b
        self.actions = {}
        for bid, b in self.buttons.items():
            try:
                self.actions[bid] = actions.build(b.get("action"), self)
            except ValueError as e:
                raise ValueError(f"button {bid}: {e}") from None
        self.profiles = {p["id"]: p for p in cfg["profiles"]}
        self.links = cfg["links"]
        self._validate(cfg)

        def playlists(kind):
            return {a.spec["playlist"] for a in self.actions.values() if a.type == kind and a.spec.get("playlist")}
        self.pause_playlists = playlists("pause")
        self.run_playlists = playlists("playlist")
        self.closing_playlists = {a.spec["playlist"] for a in self.actions.values()
                                  if a.type == "stop" and a.spec.get("playlist")}
        if previous:
            self.last_press, self.ducker, self.pins = previous.last_press, previous.ducker, previous.pins
            self.recent = previous.recent
            self.ducker.relay = self
            self.tapestop = previous.tapestop
            self.tapestop.relay = self
            self.effects = previous.effects
            self.effects.relay = self
            self.bass = previous.bass
            self.bass.relay = self
        else:
            self.last_press = {}
            self.recent = {}                    # link id -> times of that person's recent presses
            self.ducker = Ducker(self)
            self.tapestop = TapeStop(self)
            self.pins = PinGuard(self.data)
            self.effects = EffectKeeper(self)
            self.bass = bass_mod.BassKeeper(self)
        # A removed person's lockout and hourly count go with them, so a new person whose link gets
        # the same id (ids come from names) doesn't start out locked or capped.
        known = {link.get("id") for link in self.links}
        self.pins.forget_others(known)
        for gone in set(self.recent) - known:
            del self.recent[gone]
        self.tapestop.keep_warm()

    def _validate(self, cfg):
        for bid, b in self.buttons.items():
            if not isinstance(b.get("label"), str) or not b["label"].strip():
                raise ValueError(f"button {bid}: needs a label")
            if "color" in b and not COLOR.match(str(b["color"])):
                raise ValueError(f"button {bid}: color is like #245c9c")
            if b.get("priority", "normal") not in ("normal", "high"):
                raise ValueError(f"button {bid}: priority is 'normal' or 'high'")
            cooldown = b.get("cooldown", 0)
            if not isinstance(cooldown, (int, float)) or isinstance(cooldown, bool) or cooldown < 0:
                raise ValueError(f"button {bid}: cooldown is a number of seconds")
            if "effect" in b:
                try:
                    effects_mod.check(b["effect"], self.actions[bid].type)
                except ValueError as e:
                    raise ValueError(f"button {bid}: {e}") from None
            if "bass" in b:
                try:
                    bass_mod.check_option(b["bass"], self.actions[bid].type)
                except ValueError as e:
                    raise ValueError(f"button {bid}: {e}") from None
        if not self.profiles:
            raise ValueError("keep at least one profile")
        if len(self.profiles) != len(cfg["profiles"]):
            raise ValueError("profile ids must be unique")
        for pid, p in self.profiles.items():
            unknown = set(p.get("buttons", [])) - set(self.buttons)
            if unknown:
                raise ValueError(f"profile {pid}: unknown buttons {sorted(unknown)}")
            if "pin" not in p and any(self.actions[b].type == "offline" for b in p.get("buttons", [])):
                raise ValueError(f"profile {p.get('name') or pid}: an emergency off button needs a PIN on its profile")
            if "pin" in p and not valid_hash(p["pin"]):
                raise ValueError(f"profile {pid}: pin must be stored hashed (see pins.hash_pin)")
            if not 1 <= p.get("pin_minutes", 15) <= 1440:
                raise ValueError(f"profile {pid}: pin_minutes is 1-1440")
            per_hour = p.get("max_per_hour", 0)
            if not isinstance(per_hour, int) or isinstance(per_hour, bool) or not 0 <= per_hour <= 1000:
                raise ValueError(f"profile {pid}: max_per_hour is 0 (no limit) to 1000")
        tokens = [link.get("token", "") for link in self.links]
        if any(len(t) < 32 for t in tokens) or len(set(tokens)) != len(tokens):
            raise ValueError("each link needs a unique token of at least 32 characters")
        ids = [link.get("id") for link in self.links]
        if len(set(ids)) != len(ids) or not all(ids):
            raise ValueError("each link needs a unique id")
        for link in self.links:
            if link.get("profile") not in self.profiles:
                raise ValueError(f"link {link['id']}: unknown profile {link.get('profile')!r}")

    def now(self):
        """The time here, with its UTC offset: in the player's zone, or the system's local time."""
        return datetime.now(self.tz) if self.tz else datetime.now().astimezone()

    # Who may press what

    def user(self, token):
        """The link this token belongs to, or None. Compares every token, in constant time each."""
        found = None
        for link in self.links:
            if hmac.compare_digest(link["token"].encode(), token.encode()):
                found = link
        return found

    def profile(self, link):
        if link["profile"] is None:          # the owner testing from the Buttons tab: every button
            return {"buttons": list(self.buttons)}
        return self.profiles[link["profile"]]

    @staticmethod
    def owner_link():
        """Stands in for a person's link when the owner tests a button from the plugin's Buttons tab."""
        return {"id": "_owner", "name": "Owner (test)", "profile": None, "token": ""}

    def allowed(self, link, button_id):
        return (button_id in self.buttons and button_id in self.profile(link).get("buttons", [])
                and self.actions[button_id].ready())

    def visible(self, link):
        """This link's buttons, in the order the profile lists them, leaving out any that aren't ready."""
        return [self.buttons[b] for b in self.profile(link).get("buttons", []) if self.actions[b].ready()]

    def needs_pin(self, link, button_id):
        return "pin" in self.profile(link) and self.actions[button_id].risk == actions.CAUTION

    def alert_for(self, link, button_id):
        """'normal', 'high', or None: whether this press should send an alert."""
        if link.get("quiet"):
            return None
        button = self.buttons[button_id]
        if self.actions[button_id].type == "offline":
            return "high"           # always, even for a quiet person: it changes who can reach the show
        if button.get("alert") or self.profile(link).get("alert_all"):
            return button.get("priority", "normal")
        return None

    def label_for(self, action):
        return next((self.buttons[b]["label"] for b, a in self.actions.items() if a is action), "That")

    def button_of(self, action):
        return next((b for b, a in self.actions.items() if a is action), None)

    # Rules around a press

    def is_open(self):
        if self.hours is None:
            return True
        start, end = self.hours
        now = self.now().time()
        if start <= end:
            return start <= now < end
        return now >= start or now < end

    def press(self, link, button_id):
        button, action = self.buttons[button_id], self.actions[button_id]
        if button.get("hours", action.uses_hours) and not self.is_open():
            start, end = self.hours
            return "closed", f"This button works from {start:%H:%M} to {end:%H:%M}."
        now = time.monotonic()
        cooldown = button.get("cooldown", 0)
        waited = now - self.last_press.get(button_id, float("-inf"))
        if cooldown and waited < cooldown:
            return "cooldown", f"That was just used. It can be pressed again in {wait_text(cooldown - waited)}."
        per_hour = self.profile(link).get("max_per_hour", 0)
        if per_hour:
            recent = self.recent.setdefault(link["id"], deque())
            while recent and recent[0] <= now - 3600:
                recent.popleft()
            if len(recent) >= per_hour:
                return "limit", (f"You've used your {per_hour} presses for this hour. "
                                 f"You can press again in {wait_text(recent[0] + 3600 - now)}.")
        result, message = action.run(link)
        if result == "ok":
            self.effects.pressed(button_id)
            self.bass.pressed(button_id)
            self.last_press[button_id] = now
            if per_hour:
                self.recent[link["id"]].append(now)
        return result, message

    def test_press(self, button_id, volume=None):
        """The owner's Trigger on the Buttons tab: a real press, exactly as a phone's would run (a bass
        reduction lasts its full time), but it ignores the button's hours, its wait and hourly caps,
        and doesn't start its wait for guests. A button showing "Resume show now" or "Restore normal
        bass" on the phone does that here too. volume: an
        announcement's level from the editor's slider, not yet saved."""
        action = self.actions[button_id]
        if not action.ready():
            if action.type == "bass":
                return "not_ready", ("Bass reduction isn't set up in FPP. Open the setup guide from the "
                                     "checklist on the Status tab.")
            return "missing file", "Its audio file isn't in FPP's music folder."
        if self.resume_button(self.owner_link(), self.fpp.status()) == button_id:
            return self.resume(self.owner_link())       # it is "Resume show now" on the phone too
        if action.type == "bass" and self.bass.active_for(button_id):
            # It is "Restore normal bass" on the phone, and on the Buttons tab, while its reduction is on.
            done = self.bass.restore("the owner pressed Restore normal bass")
            return "ok", "Normal bass is back." if done else "Bass was already normal."
        if volume is not None and action.type == "announce":
            result, message = action.run(self.owner_link(), volume=volume)
        else:
            result, message = action.run(self.owner_link())
        if result == "ok":
            self.effects.pressed(button_id)
            self.bass.pressed(button_id)
        return result, message

    def audit(self, who, action, result, ip=None, detail=None, button=None, message=None,
              profile=None, alert=None):
        entry = {"time": self.now().isoformat(timespec="seconds"), "who": who,
                 "profile": profile, "action": action, "result": result, "ip": ip,
                 "detail": detail, "button": button, "message": message, "alert": alert}
        entry = {k: v for k, v in entry.items() if v is not None}
        # Names and addresses go only to this file, which is purged after log_days: never to the
        # runtime log (FPP plugin guidelines 1.3 and 14.5).
        with self.audit_lock, open(self.data / "audit.log", "a") as f:
            f.write(json.dumps(entry) + "\n")
        if alert and self.alerts:
            self.alerts.send(entry)

    def purge_audit(self):
        """Drop log entries older than log_days. Returns how many were removed."""
        path = self.data / "audit.log"
        cutoff = self.now().timestamp() - self.log_days * 86400
        with self.audit_lock:
            if not path.exists():
                return 0
            keep, dropped = [], 0
            for line in path.read_text().splitlines():
                try:
                    if datetime.fromisoformat(json.loads(line)["time"]).timestamp() < cutoff:
                        dropped += 1
                        continue
                except (ValueError, KeyError, TypeError):
                    dropped += 1          # unreadable lines are dropped too
                    continue
                keep.append(line)
            if dropped:
                tmp = path.with_suffix(".tmp")
                tmp.write_text("".join(x + "\n" for x in keep))
                tmp.replace(path)
            return dropped

    # Show state, shared by the actions

    @staticmethod
    def playing(status, playlists):
        name = (status.get("current_playlist") or {}).get("playlist")
        return status["status"] != IDLE and name in playlists

    def is_paused(self, status):
        """A pause button's dark playlist is on, or a tape stop has the show paused."""
        return self.playing(status, self.pause_playlists) or self.tapestop.held(status)

    def is_running_extra(self, status):
        """A playlist button's playlist is on, e.g. emergency lights."""
        return self.playing(status, self.run_playlists)

    def can_resume(self, link, status):
        """Anyone may end a pause. Ending a playlist button's playlist takes someone who can start it."""
        if self.is_paused(status):
            return True
        name = (status.get("current_playlist") or {}).get("playlist")
        return self.is_running_extra(status) and any(
            self.actions[b].type == "playlist" and self.actions[b].spec["playlist"] == name
            for b in self.profile(link).get("buttons", []))

    def resume_button(self, link, status):
        """The id of this link's button that is "Resume show now" right now, or None: while paused,
        the first pause button it has; while a playlist button's playlist runs, that button."""
        visible = [b["id"] for b in self.visible(link)]
        if self.tapestop.held(status):
            held_by = (self.tapestop.state() or {}).get("button")
            return held_by if held_by in visible else None
        if self.is_paused(status):
            return next((b for b in visible if self.actions[b].type == "pause"), None)
        if self.is_running_extra(status):
            name = (status.get("current_playlist") or {}).get("playlist")
            return next((b for b in visible if self.actions[b].type == "playlist"
                         and self.actions[b].spec["playlist"] == name), None)
        return None

    def bass_restore_with(self, link):
        """While bass is reduced: the id of this link's button that restores it, or None. The button
        that turned it on, if this person has it; otherwise their first bass button."""
        st = self.bass.state()
        if not st:
            return None
        visible = [b["id"] for b in self.visible(link)]
        if st["button"] in visible:
            return st["button"]
        return next((b for b in visible if self.actions[b].type == "bass"), None)

    def can_restore_bass(self, link, button_id):
        """A press of "Restore normal bass": with a bass button, or the button that turned it on."""
        if not self.bass.state() or not self.allowed(link, button_id):
            return False
        return self.actions[button_id].type == "bass" or self.bass.active_for(button_id)

    def resume(self, link):
        """Ends a pause, or a playlist button's playlist this person may start. Never counts toward
        a button's wait or a profile's hourly cap, and needs no PIN: ending an interruption is safe."""
        with self.show_lock:
            status = self.fpp.status()
            if self.tapestop.held(status):
                return self.tapestop.resume()
            for _ in range(4):   # more than one only if, say, lights were put over a pause
                if not (self.is_paused(status) or self.is_running_extra(status)):
                    return "not_paused", "Nothing is paused right now."
                if not self.can_resume(link, status):
                    return "refused", "Someone else turned that on, so it stays on."
                if int(status.get("seconds_remaining") or 0) > 1:
                    # Ends only the inserted playlist; FPP then continues the show. In the
                    # last second it could end the show itself, so let the pause run out.
                    self.fpp.command("Stop Now")
                for _ in range(12):
                    time.sleep(0.25)
                    status = self.fpp.status()
                    if not (self.is_paused(status) or self.is_running_extra(status)):
                        if status["status"] == IDLE:
                            return "ok", "Done. There was no show to go back to."
                        return "ok", "The show is back on."
            return "not_confirmed", "That was sent, but the show hasn't continued yet."

    def is_off(self, status):
        """Idle, or only running the closing steps, which must not be interrupted."""
        return status["status"] == IDLE or self.playing(status, self.closing_playlists)

    def insert(self, playlist):
        """Interrupt whatever is on with a playlist. True once FPP reports it running."""
        if playlist not in self.fpp.playlists():
            raise FPPError(f"playlist {playlist!r} does not exist in FPP")
        self.fpp.insert(playlist)
        for _ in range(12):
            time.sleep(0.25)
            if self.playing(self.fpp.status(), {playlist}):
                return True
        return False

    def _stop_until_idle(self):
        # "Stop Now" ends one playlist level; an inserted playlist hands back to its parent.
        for _ in range(5):
            self.fpp.command("Stop Now")
            for _ in range(4):
                time.sleep(0.25)
                if self.fpp.status()["status"] == IDLE:
                    return
        raise FPPError("show still running after repeated stops")

    def end_show(self, message, closing=None):
        """Stop, then run the closing playlist, since a stop skips the show's own lead-out.

        It is inserted rather than started: "Start Playlist" would clear FPP's record
        that the show was stopped on purpose, and the scheduler would bring it back.
        """
        self._stop_until_idle()
        if closing:
            for attempt in range(3):
                try:
                    if closing not in self.fpp.playlists():
                        raise FPPError(f"playlist {closing!r} does not exist in FPP")
                    self.fpp.insert(closing)
                    break
                except FPPError as e:
                    log.warning("closing playlist, attempt %d: %s", attempt + 1, e)
                    time.sleep(1)
            else:
                return "ok_but_closing_steps_failed", (
                    "The show is stopped, but its power-down steps didn't run. Please tell the owner.")
        return "ok", message


class Ducker:
    """Turns the show down for an announcement and always puts it back.

    The level to go back to is the one the owner set on FPP's mixer for the show's slot (FPP keeps it in
    config/pipewire-stream-slots.json; with none saved, FPP uses 100). It is saved to a file before
    turning anything down, so a crash or restart mid-announcement still restores it. A newer
    announcement takes over the restore. While the show is playing, the volume fades down and back
    up in small steps rather than jumping.
    """
    SHOW_SLOT = "1"
    FADE_DOWN = 0.8     # seconds
    FADE_UP = 1.5
    FADE_STEPS = 8

    def __init__(self, relay):
        self.relay = relay
        self.file = relay.data / "ducked.json"
        self.lock = threading.Lock()
        self.generation = 0
        if self.file.exists():
            self.restore_soon(None)

    def saved_level(self):
        """The show slot's level on FPP's mixer, or 100 (FPP's own default) if none is saved."""
        try:
            level = self.relay.fpp.slot_volumes().get(self.SHOW_SLOT)
        except FPPError:
            level = None
        if isinstance(level, int) and not isinstance(level, bool) and 0 <= level <= 100:
            return level
        return 100

    def _set(self, start, end, seconds):
        """Set the show slot's volume, fading in steps if the show is playing."""
        fpp = self.relay.fpp
        try:
            playing = seconds > 0 and start != end and fpp.slot_playing(int(self.SHOW_SLOT))
        except FPPError:
            playing = False
        if playing:
            for i in range(1, self.FADE_STEPS):
                fpp.command("Set Slot Volume", self.SHOW_SLOT, str(round(start + (end - start) * i / self.FADE_STEPS)))
                time.sleep(seconds / self.FADE_STEPS)
        fpp.command("Set Slot Volume", self.SHOW_SLOT, str(end))

    def duck(self, level, restore=None):
        """Turn the show down to level. restore: the level to go back to; None means FPP's saved level."""
        with self.lock:
            self.generation += 1
            if self.file.exists():          # already ducked: keep the original level
                back = json.loads(self.file.read_text())["restore"]
            else:
                back = self.saved_level() if restore is None else restore
            level = min(level, back)
            self.file.write_text(json.dumps({"restore": back, "level": level}))
            generation = self.generation
        self._set(back, level, self.FADE_DOWN)
        return generation

    def restore(self, generation=None):
        """Put the show's volume back. Raises FPPError if FPP can't be reached (try again later)."""
        with self.lock:
            if generation is not None and generation != self.generation:
                return                      # a newer announcement owns the volume now
            if not self.file.exists():
                return
            saved = json.loads(self.file.read_text())
            level = saved["restore"]
            self._set(saved.get("level", level), level, self.FADE_UP)
            self.file.unlink()
            log.info("show volume restored to %s", level)

    def restore_soon(self, generation):
        """Restore now if possible, otherwise keep trying in the background."""
        try:
            self.restore(generation)
        except FPPError as e:
            log.warning("could not restore the show volume yet: %s", e)
            threading.Thread(target=self._keep_trying, args=(generation,), daemon=True).start()

    def _keep_trying(self, generation, delay=5):
        while self.file.exists() and (generation is None or generation == self.generation):
            time.sleep(delay)
            try:
                self.restore(generation)
                return
            except FPPError as e:
                log.warning("could not restore the show volume yet: %s", e)

    def watch(self, generation, slot, limit=600):
        """Restore once the announcement on this slot ends. Stop it if it runs past the limit."""
        def wait():
            deadline = time.monotonic() + limit
            while time.monotonic() < deadline:
                time.sleep(0.5)
                if generation != self.generation:
                    return
                try:
                    if not self.relay.fpp.slot_playing(slot):
                        break
                except FPPError:
                    continue
            else:
                try:
                    self.relay.fpp.command("Stop Media Slot", str(slot))
                except FPPError as e:
                    log.warning("could not stop a long announcement: %s", e)
            self.restore_soon(generation)
        threading.Thread(target=wait, daemon=True).start()


# Playlist entries that aren't songs; up_next looks past a few of them. Any other kind it doesn't
# know (a sub-playlist, a branch) means it can't tell what comes next.
NOT_SONGS = {"pause", "command", "script", "url", "volume", "effect", "event", "image", "remap"}
SONGS = {"both", "sequence", "media"}


def song_name(file):
    return Path(file or "").stem.replace("_", " ").strip()


def up_next(relay, status, now=None):
    """The next song's name, or "" when FPP can't know it yet: shuffle, the end of the playlist,
    a branch or sub-playlist, or the show stopping. Reads the playlist file (cached a minute) and
    FPP's position in it, which counts lead-in, main and lead-out together from 1."""
    if str(status.get("random") or 0) not in ("0", "False") or "stopping" in str(status.get("status_name", "")):
        return ""
    current = status.get("current_playlist") or {}
    name = current.get("playlist") or ""
    try:
        index = int(current.get("index") or 0)
    except (TypeError, ValueError):
        return ""
    if not name or index < 1:
        return ""
    now = time.time() if now is None else now
    fetched, plist = relay.playlist_cache.get(name, (0, None))
    if now - fetched > 60:
        try:
            plist = relay.fpp.playlist(name)
        except FPPError:
            plist = None
        relay.playlist_cache[name] = (now, plist)
    if not isinstance(plist, dict):
        return ""
    lead_in, main, lead_out = ([e for e in plist.get(k) or [] if isinstance(e, dict)]
                               for k in ("leadIn", "mainPlaylist", "leadOut"))
    following = (lead_in + main + lead_out)[index:]
    position = index - len(lead_in)             # 1-based place in the main section
    if 1 <= position <= len(main) and str(status.get("repeat_mode") or 0) not in ("0", "False"):
        following = main[position:] + main      # a repeating show goes round again
    for entry in following[:6]:
        kind = entry.get("type")
        if kind in SONGS:
            return song_name(entry.get("sequenceName") or entry.get("mediaName"))
        if kind not in NOT_SONGS:
            return ""
    return ""


def wait_text(seconds):
    """A friendly wait, e.g. "1 minute 40 seconds" or "about 12 minutes"."""
    seconds = max(1, int(seconds + 0.999))
    if seconds < 60:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = (seconds + 59) // 60
    return f"about {minutes} minute{'s' if minutes != 1 else ''}"


def now_playing(status):
    """Sequence name for display, e.g. "Jingle_Bells.fseq" becomes "Jingle Bells"."""
    return song_name(status.get("current_sequence") or status.get("current_song"))
