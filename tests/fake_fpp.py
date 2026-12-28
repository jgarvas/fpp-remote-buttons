"""Stand-in for FPP 10.4, so nothing here touches the real show.

Run it alone with:  python tests/fake_fpp.py   (listens on 127.0.0.1:8099)
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs


class FakeFPP:
    def __init__(self, port=0, announcement_seconds=8):
        self.announcement_seconds = announcement_seconds
        self.levels = 1                 # nested playlists; 0 = idle
        self.end = int(time.time()) + 3600
        self.stack = []                 # inserted playlists, newest last
        self.playlists = ["Main Show", "Neighbor_Pause", "Neighbor_Stop", "Emergency White"]
        self.audio = (0, 0)             # when the announcement starts and ends
        self.announcements_work = True
        self.effects = set()            # effects running now
        self.media = {}                 # media slot -> (start, end) of audio we were told to play
        self.volume = {1: 100}          # media slot -> volume
        self.media_works = True
        self.broken = False
        self.commands = []
        self.saved_levels = {}          # FPP's mixer levels, as /api/pipewire/audio/stream/volumes gives them
        self.settings = {"TimeZone": "America/New_York"}
        self.saved_playlists = {}       # FPP's playlist files, through /api/playlist/<name>
        self.song = "Jingle_Bell Rock.mp3"
        self.sequence = "Jingle_Bell Rock.fseq"
        # FPP's Advanced audio: output groups (as /api/pipewire/audio/groups), PipeWire sinks
        # ({name: index}), and every live EQ change the plugin asked for (see setup_eq).
        self.audio_groups = []
        self.sinks = {}
        self.eq_calls = []
        self.eq_status = "OK"
        self.song_started = time.time()
        self.paused_at = None           # song position while Pause Playlist holds it
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self, body, code=200):
                data = json.dumps(body).encode()
                try:
                    self.send_response(code)
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def do_GET(self):
                if fake.broken:
                    return self.reply("broken", 500)
                if self.path == "/api/fppd/status":
                    return self.reply(fake.status())
                if self.path == "/api/fppd/effects":
                    # FPP lists running effects by name (as started, without .eseq)
                    return self.reply({"Status": "OK", "runningEffects": [
                        {"id": i, "name": n} for i, n in enumerate(sorted(fake.effects))]})
                if self.path == "/api/playlists":
                    return self.reply(fake.playlists)
                if self.path == "/api/pipewire/audio/groups":
                    return self.reply({"groups": fake.audio_groups})
                if self.path == "/api/pipewire/audio/sinks":
                    return self.reply([{"index": str(i), "name": n, "driver": "PipeWire"} for n, i in fake.sinks.items()])
                if self.path == "/api/pipewire/audio/stream/volumes":
                    return self.reply({"slots": fake.saved_levels or []})
                if self.path.startswith("/api/playlist/"):
                    name = self.path[14:]
                    if name in fake.saved_playlists:
                        return self.reply(fake.saved_playlists[name])
                    return self.reply({"Status": "Error", "Message": "Playlist not found"}, 404)
                if self.path.startswith("/api/settings/") and self.path[14:] in fake.settings:
                    return self.reply({"name": self.path[14:], "value": fake.settings[self.path[14:]]})
                self.reply("Not Found", 404)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"]))
                if not fake.broken and self.path.startswith("/plugin.php?"):
                    slot = parse_qs(raw.decode())["slot"][0]
                    fake.commands.append(("announce", [slot]))
                    print("FPP: announce", slot, flush=True)
                    if fake.announcements_work:
                        now = time.time()
                        fake.audio = (now + 0.7, now + 0.7 + fake.announcement_seconds)
                    return self.reply({"status": "OK"})
                body = json.loads(raw)
                if not fake.broken and self.path == "/api/pipewire/audio/eq/update":
                    fake.eq_calls.append(body)
                    return self.reply({"status": fake.eq_status})
                if not fake.broken and self.path.startswith("/api/playlist/"):
                    fake.saved_playlists[self.path[14:]] = body
                    return self.reply({"Status": "OK"})
                if fake.broken or self.path != "/api/command":
                    return self.reply("broken", 500)
                fake.run(body["command"], body["args"])
                self.reply("ok")

            def do_DELETE(self):
                if self.path.startswith("/api/playlist/") and fake.saved_playlists.pop(self.path[14:], None):
                    return self.reply({"Status": "OK"})
                self.reply({"Status": "Error"}, 404)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def inserted(self):
        return self.stack[-1] if self.stack else None

    def status(self):
        now = time.time()
        aa = self.audio[0] <= now < self.audio[1]
        def on(slot):
            start, end = self.media.get(slot, (0, 0))
            return start <= now < end or (slot == 2 and aa)
        slots = [{"slot": 1, "status": "playing" if self.levels else "idle"}] + [
            {"slot": n, "status": "playing" if on(n) else "idle"} for n in range(2, 6)]
        if not self.levels:
            return {"status": 0, "streamSlots": slots, "scheduler": {"status": "idle"}}
        if self.paused_at is not None:
            slots[0]["status"] = "paused"
        position = self.paused_at if self.paused_at is not None else time.time() - self.song_started
        return {"status": 5 if self.paused_at is not None else 1, "streamSlots": slots,
                "current_sequence": self.sequence, "current_song": self.song,
                "milliseconds_elapsed": int(position * 1000), "seconds_remaining": "540" if self.inserted else "90",
                "current_playlist": {"playlist": self.inserted or "Main Show"},
                "scheduler": {"status": "playing", "currentPlaylist": {
                    "playlistName": "Main Show", "actualEndTime": self.end}}}

    FLAT = [{"type": "bq_lowshelf", "freq": 60, "gain": 0, "q": 0.7}, {"type": "bq_peaking", "freq": 250, "gain": 0, "q": 1},
            {"type": "bq_peaking", "freq": 1000, "gain": 0, "q": 1}, {"type": "bq_peaking", "freq": 4000, "gain": 0, "q": 1},
            {"type": "bq_highshelf", "freq": 12000, "gain": 0, "q": 0.7}]

    def setup_eq(self, conf_path, card="S3", name="Sound Blaster Play! 3", enabled=True, applied=True, bands=None):
        """Advanced mode with one output group holding this card, its EQ on and applied (as FPP's
        Save & Apply leaves it): writes FPP's generated PipeWire config to conf_path."""
        bands = bands if bands is not None else [dict(b) for b in self.FLAT]
        self.settings["MediaBackend"] = "pipewire"
        node, target = f"fpp_fx_g1_{card.lower()}", f"fpp_alsa_{card.lower()}"
        self.audio_groups = [{"enabled": True, "id": 1, "name": "Main Output", "members": [
            {"cardId": card, "cardName": name, "channels": 2, "nodeTarget": target,
             "eq": {"enabled": enabled, "bands": bands}}]}]
        self.sinks = {target: 38, node: 49}
        eq = "".join(f'          {{ type = builtin label = {b["type"]} name = eq_{ch}_{i} control = {{ "Freq" = {b["freq"]} }} }}\n'
                     for ch in "lr" for i, b in enumerate(bands)) if applied else ""
        conf_path.write_text(f"""context.modules = [
  {{ name = libpipewire-module-filter-chain
    args = {{
      filter.graph = {{
        nodes = [
          {{ type = builtin label = delay name = delay_l config = {{ "max-delay" = 5 }} control = {{ "Delay (s)" = 0 }} }}
{eq}        ]
      }}
      capture.props = {{
        node.name = "{node}"
        media.class = Audio/Sink
      }}
      playback.props = {{
        node.name = "{node}_out"
        node.target = "{target}"
      }}
    }}
  }}
]
""")

    def run(self, command, args):
        print("FPP:", command, args, flush=True)
        self.commands.append((command, args))
        if command == "Stop Now":
            self.levels = max(0, self.levels - 1)
            self.stack = self.stack[:-1]
            self.paused_at = None
        elif command == "Pause Playlist" and self.levels:
            self.paused_at = time.time() - self.song_started
        elif command == "Resume Playlist" and self.paused_at is not None:
            self.song_started = time.time() - self.paused_at
            self.paused_at = None
        elif command == "Insert Playlist Immediate":
            self.levels += 1
            self.stack.append(args[0])
        elif command == "Play Media" and self.media_works:
            now = time.time()
            self.media[int(args[3])] = (now + 0.3, now + 0.3 + self.announcement_seconds)
        elif command == "Stop Media Slot":
            self.media.pop(int(args[0]), None)
        elif command == "Effect Start":
            self.effects.add(args[0])
        elif command == "Effect Stop":
            self.effects.discard(args[0])
        elif command == "Set Slot Volume":
            self.volume[int(args[0])] = int(args[1])


if __name__ == "__main__":
    fake = FakeFPP(port=8099)
    print("Fake FPP on", fake.url, flush=True)
    threading.Event().wait()
