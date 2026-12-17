"""Pushover alerts for presses the relay marked for one. Standard library only.

Sends to api.pushover.net only when the owner has entered Pushover keys.
"""
import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

log = logging.getLogger("remote-buttons")

API = "https://api.pushover.net/1/messages.json"
MAX_AGE = 3600   # after a long outage, don't send stale alerts


def build(entry, cfg):
    """The Pushover message for one log entry, or None if it needs no alert.

    The relay decides at press time, from the button's and profile's settings, and writes
    "alert": "normal" or "high" into the entry. This service never sees those settings.
    """
    alert = entry.get("alert")
    if alert not in ("normal", "high"):
        return None
    sent = datetime.fromisoformat(entry["time"]).timestamp()
    if time.time() - sent > MAX_AGE:
        return None
    urgent = alert == "high"
    if entry.get("title"):          # a message from the plugin itself, e.g. the safety switch
        return {"title": entry["title"], "message": entry.get("message", ""), "timestamp": int(sent),
                "priority": 1 if urgent else 0, **({"sound": "siren"} if urgent else {})}
    worked = entry["result"] == "ok"
    return {
        "title": f"{entry['who']}: {entry.get('button', entry['action'])}",
        "message": ("" if worked else "Did not work. ") + entry.get("message", entry["result"]),
        "timestamp": int(sent),
        "priority": 1 if urgent else 0,
        **({"sound": "siren"} if urgent else {}),
    }


def send(message, cfg, api=API, retry=True):
    """True once Pushover accepts it. Retries outages with backoff unless retry is False."""
    data = urllib.parse.urlencode({"token": cfg["api_token"], "user": cfg["user_key"], **message}).encode()
    delay = 5
    while True:
        try:
            urllib.request.urlopen(api, data, timeout=15).close()
            log.info("alert sent")
            return True
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:   # Pushover says never to repeat these
                log.warning("Pushover rejected an alert (HTTP %s); check the keys", e.code)
                return False
            error = e
        except OSError as e:
            error = e
        if not retry:
            log.warning("alert not sent: %s", type(error).__name__)
            return False
        log.warning("alert not sent, retrying in %ss: %s", delay, type(error).__name__)
        time.sleep(delay)
        delay = min(delay * 2, 300)


class Alerts:
    """Sends Pushover alerts from a background thread, so a slow network never delays a press.

    Does nothing until the owner enters Pushover keys (FPP plugin guidelines 14.2).
    """

    def __init__(self, api=API):
        self.api = api
        self.cfg = {}
        self.queue = queue.Queue(maxsize=100)
        threading.Thread(target=self._run, daemon=True).start()

    def configure(self, keys):
        keys = keys or {}
        self.cfg = {k: keys[k] for k in ("user_key", "api_token") if keys.get(k)}

    @property
    def enabled(self):
        return len(self.cfg) == 2

    def send(self, entry):
        message = build(entry, self.cfg) if self.enabled else None
        if message:
            try:
                self.queue.put_nowait((message, dict(self.cfg)))
            except queue.Full:
                log.warning("alert queue full; dropped an alert")

    def _run(self):
        while True:
            message, cfg = self.queue.get()
            send(message, cfg, self.api)
