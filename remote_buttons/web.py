"""The guest side: secret-link pages and the small JSON API the page calls.

Only these routes exist. Everything else, including any wrong token, is a 404.
"""
import hmac
import logging
import math
import os
import secrets
import threading
import time
from pathlib import Path

from flask import Flask, abort, g, jsonify, redirect, render_template, request

from . import bass as bass_mod
from .alerts import Alerts
from .breaker import Breaker, is_public
from .config import load
from .fpp import FPPError
from .pins import COOKIE
from .relay import Relay, now_playing, up_next

log = logging.getLogger("remote-buttons")

DEFAULT_COLORS = {"aa": "#245c9c", "announce": "#245c9c", "pause": "#7a5200", "resume": "#1f6b43",
                  "playlist": "#e8edf2", "stop": "#a32626", "command": "#4b5563", "effect": "#5b3f99",
                  "bass": "#0f5e66", "offline": "#7f1d1d"}


def text_color(background):
    """White or near-black, whichever reads better on the button's color."""
    r, g_, b = (int(background[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = sum(w * (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
              for w, c in zip((0.2126, 0.7152, 0.0722), (r, g_, b)))
    return "#10151c" if lum > 0.35 else "#ffffff"


class MissGuard:
    """Slows down link guessing. An address that asks for LIMIT unknown links (or any page that
    doesn't exist) within WINDOW seconds gets 429 for everything for BLOCK_SECONDS. Links are
    43 random characters, so this is about scanners' load and noise more than real guessing.
    Loopback is never blocked: without a working proxy setup every tunnel visitor would be it."""
    LIMIT, WINDOW, BLOCK_SECONDS, MAX_TRACKED = 20, 600, 900, 5000

    def __init__(self, clock=time.monotonic):
        self.clock, self.lock = clock, threading.Lock()
        self.misses, self.until = {}, {}
        self.limit, self.block_seconds = self.LIMIT, self.BLOCK_SECONDS

    def configure(self, protect):
        self.limit, self.block_seconds = protect["miss_limit"], protect["block_minutes"] * 60

    @staticmethod
    def exempt(ip):
        return not ip or ip.startswith("127.") or ip == "::1"

    def blocked(self, ip):
        if self.exempt(ip):
            return False
        with self.lock:
            until = self.until.get(ip)
            if until and until > self.clock():
                return True
            self.until.pop(ip, None)
            return False

    def miss(self, ip):
        """Counts one miss. True when this miss starts a block."""
        if self.exempt(ip):
            return False
        now = self.clock()
        with self.lock:
            if len(self.misses) >= self.MAX_TRACKED:      # bound memory under a wide scan
                cutoff = now - self.WINDOW
                self.misses = {k: v for k, v in self.misses.items() if v and v[-1] > cutoff}
                self.until = {k: v for k, v in self.until.items() if v > now}
                if len(self.misses) >= self.MAX_TRACKED:
                    self.misses.clear()
            recent = [t for t in self.misses.get(ip, []) if t > now - self.WINDOW] + [now]
            if len(recent) >= self.limit:
                self.misses.pop(ip, None)
                self.until[ip] = now + self.block_seconds
                return True
            self.misses[ip] = recent
            return False


def create_app(config_path=None, secrets_path=None, data_dir=None, alerts=None,
               reload_seconds=2.0, purge_every=6 * 3600, safety=True, breaker_clock=None, breaker_cpu=None):
    """The guest app. Settings are re-read when their files change; a broken edit keeps the last
    good settings running."""
    path = Path(config_path or os.environ["REMOTE_BUTTONS_CONFIG"]).resolve()
    secrets_path = secrets_path or os.environ.get("REMOTE_BUTTONS_SECRETS")
    alerts = alerts or Alerts()

    def build(previous=None):
        cfg = load(path, secrets_path)
        if data_dir:
            cfg["data_dir"] = str(data_dir)
        alerts.configure(cfg.get("pushover"))
        relay = Relay(cfg, path.parent, previous=previous, alerts=alerts)
        relay.cut_off = cut_off
        return relay

    def cut_off(reason, delay):
        """The emergency off button. Waits a moment so the reply gets back through the tunnel first.
        Normal sound comes back too, in case bass reduction was the trouble."""
        def cut():
            app.breaker.cut(reason)
            app.relay.bass.restore("emergency off")
        timer = threading.Timer(delay, cut)
        timer.daemon = True
        timer.start()

    def stamp():
        return tuple(Path(f).stat().st_mtime_ns if f and Path(f).exists() else None
                     for f in (path, secrets_path))

    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 1024

    def log_exception(exc_info):
        # Flask's own message names the address, which holds the person's link code: name the page instead.
        log.error("error on the %s page [%s]", request.endpoint or "unknown", request.method,
                  exc_info=exc_info)
    app.log_exception = log_exception
    app.relay = build()
    app.relay.purge_audit()
    reload_lock = threading.Lock()
    seen = {"stamp": stamp(), "checked": time.monotonic()}

    @app.before_request
    def reload_if_changed(force=False):
        if not force and time.monotonic() - seen["checked"] < reload_seconds:
            return
        if not reload_lock.acquire(blocking=force):
            return
        try:
            seen["checked"] = time.monotonic()
            now = stamp()
            if now != seen["stamp"]:
                seen["stamp"] = now
                app.relay = build(app.relay)
                app.guard.configure(app.relay.protect)
                log.info("settings reloaded")
        except (ValueError, KeyError, TypeError, OSError) as e:
            log.error("new settings not loaded, still using the previous ones: %s", e)
        finally:
            reload_lock.release()

    if purge_every:
        def purge():
            while True:
                time.sleep(purge_every)
                try:
                    app.relay.purge_audit()
                except OSError as e:
                    log.error("could not purge old log entries: %s", e)
        threading.Thread(target=purge, daemon=True).start()

    # The owner's test presses from the plugin's Buttons tab (FPP's api.php, on this player, as the
    # same user) prove themselves with this key. It is new every start and only that user can read it.
    owner_key = secrets.token_urlsafe(32)
    if data_dir:
        key_file = Path(data_dir) / "owner.key"
        key_file.unlink(missing_ok=True)
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(owner_key)
    app.owner_key = owner_key

    guard = app.guard = MissGuard()
    guard.configure(app.relay.protect)

    def system_alert(title, message, urgent=True):
        # Logged with the presses, and sent through Pushover if keys are saved; never "quiet".
        relay = app.relay
        relay.audit("Safety switch", "safety", "off" if urgent else "on", message=message)
        if urgent:      # taken off the internet: whatever someone turned down comes back
            relay.bass.restore("the safety switch turned remote access off")
        alerts.send({"time": relay.now().isoformat(timespec="seconds"), "who": "Remote Buttons",
                     "action": "safety", "result": "off" if urgent else "on",
                     "title": title, "message": message, "alert": "high" if urgent else "normal"})

    app.breaker = Breaker(app.relay.data, lambda: app.relay.protect,
                          alert=system_alert, **({"clock": breaker_clock} if breaker_clock else {}),
                          **({"cpu": breaker_cpu} if breaker_cpu else {}))
    app.system_alert = system_alert
    if safety:
        threading.Thread(target=app.breaker.run, daemon=True).start()

    def visitor():
        """The visitor's address. Behind a tunnel on this player (a loopback peer), Cloudflare's
        Cf-Connecting-IP names the real visitor, set by Cloudflare's edge; anyone else's own header
        is ignored. Tailscale's X-Forwarded-For is already applied by the server (serve.py)."""
        peer = request.remote_addr or ""
        if peer in ("127.0.0.1", "::1") and request.headers.get("Cf-Connecting-IP"):
            return request.headers["Cf-Connecting-IP"].strip()[:64]
        return peer

    pf_visit = {"at": 0.0}

    def rb_test_open():
        """The port forwarding test page answers only while a test is pending: port forwarding is on and
        no visit from the internet has been seen yet (or the owner clicked Test again, which forgets it).
        Once the Remote access tab is green it is a plain "Not found", like any unknown address."""
        pf = Path(app.relay.data) / "portforward"
        return (pf / "listen").exists() and not (pf / "last-visit").exists()

    @app.before_request
    def count_for_breaker():
        app.breaker.hit(request.headers, request.remote_addr)
        g.rb_test_open = request.path == "/rb-test" and rb_test_open()      # before this visit is noted
        last = Path(app.relay.data) / "portforward" / "last-visit"
        if is_public(request.remote_addr) and (time.time() - pf_visit["at"] > 60 or not last.exists()):
            # Port forwarding: the settings page shows "reached from the internet" from this.
            pf_visit["at"] = time.time()
            try:
                last.write_text(f"{pf_visit['at']:.0f}\n")
            except OSError:
                pass

    @app.get("/rb-test")
    def reachable():
        # The owner's port forwarding test. It never names the plugin, so it doesn't tell a stranger what
        # runs here. Many routers loop a request for their own address straight back inside, so from the
        # home network it proves nothing: say so, and stay open.
        if not g.rb_test_open:
            abort(404)
        page = "<!doctype html><meta name=viewport content='width=device-width'><title>Test</title>"
        if request.remote_addr not in ("127.0.0.1", "::1") and not is_public(request.remote_addr):
            return (page + "<h1>Not tested yet</h1><p>This request came from inside your home network, so it doesn't "
                    "show whether the internet can reach this address. Turn your phone's Wi-Fi off and open this page "
                    "again over mobile data.</p>")
        return page + "<h1>It works</h1><p>This address is reachable from the internet. You can close this page.</p>"

    @app.before_request
    def refuse_guessers():
        if guard.blocked(visitor()):
            return "Too many requests. Try again later.", 429

    @app.after_request
    def count_misses(resp):
        if resp.status_code == 404 and guard.miss(visitor()):
            log.warning("blocked an address for %d minutes after %d unknown links",
                        guard.block_seconds // 60, guard.limit)
        return resp

    @app.errorhandler(404)
    @app.errorhandler(405)
    def not_found(e):
        # The same few bytes for every miss: nothing that tells a scanner what answers here.
        return "Not found\n", 404, {"Content-Type": "text/plain; charset=utf-8"}

    @app.get("/favicon.ico")
    def favicon():
        # Browsers ask for this on every visit; answer so it never counts as a miss.
        return "", 204

    def require_user(token):
        link = app.relay.user(token)
        if link is None:
            abort(404)
        return link

    def client_ip():
        # For the log only; never used to grant access.
        header = app.relay.client_ip_header
        return (request.headers.get(header) if header else None) or visitor()

    def audit(link, action, result, **kw):
        app.relay.audit(link["name"], action, result, client_ip(), profile=link["profile"], **kw)

    def view(relay, link, b):
        kind = relay.actions[b["id"]].type
        bg = b.get("color") or DEFAULT_COLORS[kind]
        return {"id": b["id"], "label": b["label"], "confirm": b.get("confirm", ""), "kind": kind,
                "bg": bg, "fg": text_color(bg), "pin": relay.needs_pin(link, b["id"])}

    @app.get("/<token>")
    def add_slash(token):
        require_user(token)
        return redirect(f"{token}/")   # relative, so it works behind any proxy prefix

    @app.get("/<token>/")
    def index(token):
        relay = app.relay
        link = require_user(token)
        audit(link, "open_page", "ok")
        g.nonce = secrets.token_urlsafe(16)
        return render_template("index.html", title=relay.title, notice=relay.notice, nonce=g.nonce,
                               buttons=[view(relay, link, b) for b in relay.visible(link)])

    @app.get("/<token>/api/status")
    def status(token):
        relay = app.relay
        link = require_user(token)
        try:
            s = relay.fpp.status()
        except FPPError:
            return jsonify(state="offline")
        # announcing: an announcement (any slot but the show's) or a tape stop is still going, so the
        # phone keeps "Announcement is playing." up until it ends.
        announcing = relay.tapestop.running or any(
            x.get("slot", 1) > 1 and x.get("status") == "playing" for x in s.get("streamSlots") or [])

        # lit: this person's effect buttons whose effect FPP is running now (the phone lights them).
        lit = []
        effects = [b["id"] for b in relay.visible(link) if relay.actions[b["id"]].type == "effect"]
        if effects:
            try:
                running = set(relay.fpp.running_effects())
                lit = [i for i in effects if relay.actions[i].effect_name() in running]
            except FPPError:
                pass

        # bass: while bass is reduced, what the phone shows, and which of this person's buttons is
        # "Restore normal bass" (restore_with; None if they can't restore it).
        bass = relay.bass.state(s)
        if bass:
            bass["restore_with"] = relay.bass_restore_with(link)

        def answer(**kw):
            if bass:
                kw["bass"] = bass
            return jsonify(announcing=bool(announcing), lit=lit, **kw)
        # resume_with: which of this person's buttons shows "Resume show now" (see Relay.resume_button).
        if relay.tapestop.held(s):
            # Paused by a tape stop: it doesn't continue by itself.
            return answer(state="paused", resume_in=0, held=True,
                          can_resume=not relay.tapestop.running, resume_with=relay.resume_button(link, s))
        if relay.is_paused(s):
            return answer(state="paused", resume_in=int(s.get("seconds_remaining") or 0),
                          can_resume=True, resume_with=relay.resume_button(link, s))
        if relay.is_running_extra(s):
            return answer(state="lights", can_resume=relay.can_resume(link, s),
                          resume_with=relay.resume_button(link, s))
        if relay.is_off(s):
            return answer(state="stopped")
        try:
            left = max(0, int(float(s.get("seconds_remaining") or 0)))
        except (TypeError, ValueError):
            left = 0
        return answer(state="playing", now_playing=now_playing(s), remaining=left, next=up_next(relay, s))

    def https():
        return request.is_secure or request.headers.get("X-Forwarded-Proto") == "https"

    @app.post("/<token>/api/pin")
    def pin(token):
        relay = app.relay
        link = require_user(token)
        profile = relay.profile(link)
        if "pin" not in profile:
            abort(404)
        body = request.get_json(silent=True)
        entered = str(body.get("pin", "")) if isinstance(body, dict) else ""
        outcome, extra = relay.pins.try_pin(link, profile, entered)
        if outcome == "ok":
            audit(link, "pin", "ok")
            resp = jsonify(ok=True, message="PIN accepted.")
            resp.set_cookie(COOKIE, relay.pins.cookie(link, profile),
                            max_age=profile.get("pin_minutes", 15) * 60,
                            httponly=True, samesite="Strict", secure=https())
            return resp
        if outcome == "wrong":
            audit(link, "pin", "wrong")
            tries = "1 try" if extra == 1 else f"{extra} tries"
            return jsonify(ok=False, message=f"Wrong PIN. {tries} left."), 403
        minutes = math.ceil(extra / 60)
        wait = f"{minutes} min" if minutes < 120 else f"{math.ceil(minutes / 60)} hours"
        if outcome == "locked_now":
            # Always alert, even for quiet links: someone may be guessing.
            audit(link, "pin", "locked", alert="high",
                  message=f"Too many wrong PINs. Locked for {wait}.")
        return jsonify(ok=False, message=f"Too many wrong PINs. Try again in {wait}."), 429

    @app.post("/<token>/api/trigger/<button_id>")
    def trigger(token, button_id):
        relay = app.relay
        link = require_user(token)
        if not relay.allowed(link, button_id):
            abort(404)
        button = relay.buttons[button_id]
        if request.args.get("restore_bass") == "1":
            # "Restore normal bass": anyone with a bass button, or the button that turned it on. No PIN,
            # and it never counts toward a wait or hourly cap, like "Resume show now".
            if not relay.can_restore_bass(link, button_id):
                return jsonify(ok=False, message="Bass is already back to normal.")
            alert = relay.alert_for(link, button_id)
            relay.bass.restore(f"{link['name']} pressed Restore normal bass")
            message = "Normal bass is back."
            audit(link, "bass-restore", "ok", button="Restore normal bass", message=message, alert=alert)
            return jsonify(ok=True, message=message)
        if request.args.get("resume") == "1":
            # A pause, playlist or tape-stop button showing "Resume show now". Anyone who can start
            # the interruption can end it: no PIN, and it never counts toward a wait or hourly cap.
            action = relay.actions[button_id]
            if action.type not in ("pause", "playlist") and getattr(action, "mode", None) != "tapestop":
                abort(404)
            alert = relay.alert_for(link, button_id)
            try:
                result, message = relay.resume(link)
            except FPPError as e:
                message = "Couldn't confirm that with the show. Try again, or tell the show's owner."
                audit(link, "resume", "error", detail=str(e), button="Resume show now", message=message, alert=alert)
                return jsonify(ok=False, message=message), 502
            audit(link, "resume", result, button="Resume show now", message=message, alert=alert)
            return jsonify(ok=result == "ok", message=message)
        if relay.needs_pin(link, button_id):
            wait = relay.pins.locked_for(link["id"])
            if wait:
                return jsonify(ok=False, message=(
                    f"Too many wrong PINs. Try again in {math.ceil(wait / 60)} min.")), 429
            if not relay.pins.valid(link, relay.profile(link), request.cookies.get(COOKIE)):
                return jsonify(ok=False, pin_required=True,
                               message="Enter the PIN to use this button."), 403
        alert = relay.alert_for(link, button_id)
        try:
            result, message = relay.press(link, button_id)
        except FPPError as e:
            message = "Couldn't confirm that with the show. Try again, or tell the show's owner."
            audit(link, button_id, "error", detail=str(e), button=button["label"], message=message,
                  alert=alert)
            return jsonify(ok=False, message=message), 502
        audit(link, button_id, result, button=button["label"], message=message, alert=alert)
        return jsonify(ok=result == "ok", message=message)

    def from_this_player_with_key():
        proxied = any(h in request.headers for h in ("Cf-Connecting-IP", "X-Forwarded-For", "Forwarded",
                                                      "Tailscale-User-Login", "X-Forwarded-Host"))
        key = request.headers.get("X-Remote-Buttons-Owner", "")
        return (request.remote_addr in ("127.0.0.1", "::1") and not proxied
                and hmac.compare_digest(key.encode(), app.owner_key.encode()))

    @app.get("/rb-owner/alive")
    def owner_alive():
        """apply.sh's check that a port is this button page, and not FPP or something else. Same rules
        as the owner's test press: only from this player, with the key; anything else is a 404."""
        if not from_this_player_with_key():
            abort(404)
        return "ok\n", 200, {"Content-Type": "text/plain"}

    @app.post("/rb-owner/trigger/<button_id>")
    def owner_trigger(button_id):
        """A test press from the Buttons tab. Only from this player itself, never through a tunnel
        (which would carry a forwarding header), and only with the key. Anything else is a 404."""
        if not from_this_player_with_key():
            abort(404)
        reload_if_changed(force=True)       # the owner may have saved a moment ago
        relay = app.relay
        if button_id not in relay.buttons:
            return jsonify(ok=False, message="That button isn't saved yet. Save, then try again."), 404
        button = relay.buttons[button_id]
        link = relay.owner_link()
        body = request.get_json(silent=True) or {}
        volume = body.get("volume") if isinstance(body, dict) else None
        if not (isinstance(volume, int) and not isinstance(volume, bool) and 0 <= volume <= 100):
            volume = None
        try:
            result, message = relay.test_press(button_id, volume)
        except FPPError as e:
            message = "Couldn't confirm that with the show."
            relay.audit(link["name"], button_id, "error", "this player", detail=str(e),
                        button=button["label"], message=message)
            return jsonify(ok=False, message=message), 502
        relay.audit(link["name"], button_id, result, "this player", button=button["label"], message=message)
        return jsonify(ok=result == "ok", result=result, message=message)

    @app.get("/rb-owner/now")
    def owner_now():
        """For the Buttons tab, on this player only, with the key: what its buttons should show now,
        as on the phone. "bass": the reduction on ({"strength", "until", "button", "source", "left"})
        or null. "resume": {"button", "kind", "left"} while a pause, a held tape stop or a playlist
        button's playlist is on, "button" being the one that shows "Resume show now" (the Buttons
        tab sees every button), or null."""
        if not from_this_player_with_key():
            abort(404)
        relay = app.relay
        try:
            status = relay.fpp.status()
        except FPPError:
            return jsonify(ok=True, bass=relay.bass.state(), resume=None)
        resume = None
        button = relay.resume_button(relay.owner_link(), status)
        if button:
            held = relay.tapestop.held(status)
            kind = "paused" if relay.is_paused(status) else "playlist"
            resume = {"button": button, "kind": kind,
                      "left": None if held else int(float(status.get("seconds_remaining") or 0))}
        return jsonify(ok=True, bass=relay.bass.state(status), resume=resume)

    @app.post("/rb-owner/bass")
    def owner_bass():
        """From the settings page, on this player only, with the key (as a test press):
        {"strength"} tests a strength for a few seconds, before the button is saved;
        {"restore": true} puts normal bass back."""
        if not from_this_player_with_key():
            abort(404)
        relay = app.relay
        body = request.get_json(silent=True) or {}
        body = body if isinstance(body, dict) else {}
        if body.get("restore"):
            done = relay.bass.restore("the owner restored it from the settings page")
            return jsonify(ok=True, message="Normal bass is back." if done else "Bass was already normal.")
        strength = body.get("strength")
        if strength not in bass_mod.STRENGTHS:
            return jsonify(ok=False, message="Choose a strength."), 400
        current = relay.bass.state()
        if current and current.get("source") != "test":
            return jsonify(ok=False, message="A button has the bass turned down right now. Restore normal bass first.")
        try:
            result, message = relay.bass.reduce(strength, "time", seconds=bass_mod.TEST_SECONDS, source="test")
        except bass_mod.NotReady as e:
            return jsonify(ok=False, message=str(e))
        except FPPError as e:
            return jsonify(ok=False, message=f"FPP didn't take the change: {e}"), 502
        relay.audit("Owner (test)", "bass-test", result, "this player", message=message)
        return jsonify(ok=result == "ok", message=message)

    @app.after_request
    def headers(resp):
        nonce = g.get("nonce", "")
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Content-Security-Policy"] = (
            f"default-src 'none'; connect-src 'self'; script-src 'nonce-{nonce}'; "
            f"style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        return resp

    return app
