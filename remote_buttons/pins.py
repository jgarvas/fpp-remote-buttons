"""The optional 4-digit PIN that guards a profile's caution buttons.

Four digits are only safe with a limit on guesses: after MAX_TRIES wrong PINs, that link's
caution buttons are locked for LOCK_SECONDS, and each lockout after that doubles the wait, up to a
day (MAX_LOCK_SECONDS), until the right PIN is entered. At five guesses a day, trying every PIN would
take years. Lockouts are kept on disk, so restarting the button page (or FPP) doesn't reset them.
Safe buttons keep working. A correct PIN is
remembered on that device with a signed cookie that only works for the same link.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

PIN = re.compile(r"^\d{4}$")
ROUNDS = 100_000
MAX_TRIES = 5
LOCK_SECONDS = 15 * 60
MAX_LOCK_SECONDS = 24 * 3600
COOKIE = "rb_pin"


def hash_pin(pin, salt=None, rounds=ROUNDS):
    """What the settings file stores: never the PIN itself."""
    if not PIN.match(pin or ""):
        raise ValueError("a PIN is 4 digits")
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), rounds).hex()
    return f"pbkdf2_sha256${rounds}${salt}${digest}"


def valid_hash(stored):
    parts = str(stored).split("$")
    return len(parts) == 4 and parts[0] == "pbkdf2_sha256" and parts[1].isdigit()


def check_pin(pin, stored):
    if not PIN.match(pin or "") or not valid_hash(stored):
        return False
    _, rounds, salt, digest = stored.split("$")
    return hmac.compare_digest(hash_pin(pin, salt, int(rounds)).split("$")[3], digest)


class PinGuard:
    def __init__(self, data):
        keyfile = data / "secret.key"
        if not keyfile.exists():
            fd = os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32))
        self.key = bytes.fromhex(keyfile.read_text().strip())
        self.lock = threading.Lock()
        self.fails = {}          # link id -> wrong tries since the last success or lockout
        self.file = data / "pin-lockouts.json"
        # link id -> {"until": wall-clock time, "count": lockouts since the last right PIN}
        try:
            saved = json.loads(self.file.read_text())
            self.lockouts = {k: v for k, v in saved.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            self.lockouts = {}

    def _save(self):
        tmp = self.file.with_name(self.file.name + ".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.lockouts, f)
            os.replace(tmp, self.file)
        except OSError:
            pass                 # still enforced in memory until the next restart

    def forget_others(self, link_ids):
        """Drops wrong tries and lockouts of links that no longer exist."""
        with self.lock:
            for gone in set(self.fails) - set(link_ids):
                del self.fails[gone]
            gone = set(self.lockouts) - set(link_ids)
            for link_id in gone:
                del self.lockouts[link_id]
            if gone:
                self._save()

    def locked_for(self, link_id):
        """Seconds left on a lockout, or 0."""
        until = (self.lockouts.get(link_id) or {}).get("until", 0)
        return max(0, until - time.time())

    def try_pin(self, link, profile, pin):
        """Returns ("ok", None), ("wrong", tries left), ("locked_now", seconds) or ("locked", seconds)."""
        with self.lock:
            wait = self.locked_for(link["id"])
            if wait:
                return "locked", wait
            if check_pin(pin, profile.get("pin", "")):
                self.fails.pop(link["id"], None)
                if self.lockouts.pop(link["id"], None) is not None:
                    self._save()
                return "ok", None
            fails = self.fails.get(link["id"], 0) + 1
            if fails >= MAX_TRIES:
                self.fails.pop(link["id"], None)
                count = int((self.lockouts.get(link["id"]) or {}).get("count", 0)) + 1
                seconds = min(MAX_LOCK_SECONDS, LOCK_SECONDS * 2 ** min(count - 1, 20))
                self.lockouts[link["id"]] = {"until": time.time() + seconds, "count": count}
                self._save()
                return "locked_now", seconds
            self.fails[link["id"]] = fails
            return "wrong", MAX_TRIES - fails

    def _sign(self, link, profile, expires):
        # Signed over the PIN's hash too, so changing the PIN ends every remembered device.
        message = f"{link['id']}.{profile.get('pin', '')}.{expires}"
        return hmac.new(self.key, message.encode(), hashlib.sha256).hexdigest()

    def cookie(self, link, profile):
        expires = int(time.time()) + profile.get("pin_minutes", 15) * 60
        return f"{expires}.{self._sign(link, profile, expires)}"

    def valid(self, link, profile, value):
        expires, _, signature = (value or "").partition(".")
        if not expires.isdigit() or int(expires) < time.time():
            return False
        return hmac.compare_digest(signature, self._sign(link, profile, int(expires)))
