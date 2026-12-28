"""Minimal Falcon Player client. Behavior notes were checked against FPP 10.4."""
import time
from urllib.parse import quote

import requests

IDLE = 0


class FPPError(Exception):
    pass


class FPP:
    def __init__(self, url, username=None, password=None):
        self.url = url.rstrip("/")
        self.auth = (username, password or "") if username else None

    def _request(self, method, path, timeout=(3, 5), **kw):
        r = requests.request(method, self.url + path, auth=self.auth, timeout=timeout,
                             allow_redirects=False, **kw)
        if r.status_code != 200:
            raise FPPError(f"HTTP {r.status_code} from {path}: {r.text[:200]}")
        return r

    def _json(self, path):
        try:
            return self._request("GET", path).json()
        except (requests.RequestException, ValueError) as e:
            raise FPPError(str(e)) from e

    def status(self):
        s = self._json("/api/fppd/status")
        if not isinstance(s, dict) or not isinstance(s.get("status"), int):
            raise FPPError("unexpected status response")
        return s

    def running_effects(self):
        """Names of the effects (.eseq) FPP is running now, without the extension."""
        r = self._json("/api/fppd/effects")
        names = []
        for e in (r.get("runningEffects") if isinstance(r, dict) else None) or []:
            name = e.get("name") if isinstance(e, dict) else e
            if isinstance(name, str):
                names.append(name[:-5] if name.lower().endswith(".eseq") else name)
        return names

    def setting(self, name):
        """One of FPP's settings, through its API (FPP plugin guidelines 3.4), or None."""
        try:
            value = self._json(f"/api/settings/{name}")
        except FPPError:
            return None
        return value.get("value") if isinstance(value, dict) else None

    def slot_volumes(self):
        """The levels saved on FPP's mixer for each media slot, e.g. {"1": 80}; {} if none."""
        slots = self._json("/api/pipewire/audio/stream/volumes").get("slots")
        return slots if isinstance(slots, dict) else {}

    def audio_groups(self):
        """FPP's Advanced audio output groups, as saved (each member may have an "eq"); [] if none."""
        groups = self._json("/api/pipewire/audio/groups")
        groups = groups.get("groups") if isinstance(groups, dict) else None
        return groups if isinstance(groups, list) else []

    def audio_sinks(self):
        """PipeWire's audio sinks now: {node name: index}. A sink's index changes when FPP's audio restarts."""
        sinks = self._json("/api/pipewire/audio/sinks")
        return {s["name"]: str(s.get("index")) for s in sinks if isinstance(s, dict) and isinstance(s.get("name"), str)} \
            if isinstance(sinks, list) else {}

    def eq_update(self, group, card, channels, bands):
        """Change a card's running EQ at once, without restarting FPP's audio and without saving it."""
        try:
            reply = self._request("POST", "/api/pipewire/audio/eq/update",
                                  json={"groupId": group, "cardId": card, "channels": channels, "bands": bands}).json()
        except (requests.RequestException, ValueError) as e:
            raise FPPError(str(e)) from e
        if not isinstance(reply, dict) or reply.get("status") != "OK":
            raise FPPError(f"FPP didn't change the EQ: {reply.get('message') if isinstance(reply, dict) else reply}")

    def command(self, name, *args):
        try:
            self._request("POST", "/api/command", json={"command": name, "args": list(args)})
        except requests.RequestException as e:
            raise FPPError(str(e)) from e

    def announcement_slots(self):
        """Media slots playing extra audio. The show uses slot 1, announcements 2-5."""
        return [s["slot"] for s in self.status().get("streamSlots") or []
                if s.get("slot", 1) > 1 and s.get("status") == "playing"]

    def announcing(self):
        """Is any announcement playing, ours or Announcement Assistant's?"""
        return bool(self.announcement_slots())

    def slot_playing(self, slot):
        return any(s.get("slot") == slot and s.get("status") == "playing"
                   for s in self.status().get("streamSlots") or [])

    def announce(self, slot):
        """Start Announcement Assistant slot 1-6. Returns "ok", "busy" or "not_played".

        This uses the plugin's web trigger, not its FPP command. The command holds one of
        FPP's few web threads until the audio ends, and the plugin's own calls back to FPP
        can land on that thread. They then time out, get retried, and run twice: repeated
        announcements, or show volume left low.

        The plugin doesn't notice overlaps on FPP 10, so check for them here.
        """
        if self.announcing():
            return "busy"
        try:
            reply = self._request("POST", "/plugin.php", params={
                "plugin": "fpp-AnnouncementAssistant", "page": "www/trigger.php", "nopage": "1",
            }, data={"action": "play", "slot": str(slot - 1)}).json()
        except (requests.RequestException, ValueError) as e:
            raise FPPError(str(e)) from e
        if reply.get("status") != "OK":
            raise FPPError(f"announcement refused: {reply.get('message')}")
        for _ in range(16):
            time.sleep(0.5)
            if self.announcing():
                return "ok"
        return "not_played"

    def playlists(self):
        return self._json("/api/playlists")

    def playlist(self, name):
        """One playlist file: {"leadIn": [...], "mainPlaylist": [...], "leadOut": [...]}."""
        return self._json("/api/playlist/" + quote(name, safe=""))

    def insert(self, playlist):
        """Interrupt the show with another playlist.

        FPP blanks the lights, then resumes the song at the same spot afterwards.
        """
        self.command("Insert Playlist Immediate", playlist, "0", "0", "false")
