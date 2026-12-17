import json
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
from remote_buttons import alerts as notify  # noqa: E402

CFG = {"user_key": "u", "api_token": "t"}


def entry(who="Sam", action="pause", result="ok", age=0, alert="normal"):
    when = datetime.now(timezone.utc) - timedelta(seconds=age)
    return {"time": when.isoformat(), "who": who, "action": action, "result": result,
            "button": "Pause show", "message": "Show paused.", **({"alert": alert} if alert else {})}


@pytest.fixture
def pushover():
    got, codes = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            code = codes.pop(0) if codes else 200
            if code == 200:
                got.append({k: v[0] for k, v in body.items()})
            self.send_response(code)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.got, server.codes, server.url = got, codes, f"http://127.0.0.1:{server.server_port}"
    yield server
    server.shutdown()


def test_who_and_what():
    m = notify.build(entry(), CFG)
    assert m["title"] == "Sam: Pause show" and m["message"] == "Show paused." and m["priority"] == 0
    assert notify.build(entry(action="stop", alert="high"), CFG)["priority"] == 1
    assert notify.build(entry(result="error"), CFG)["message"].startswith("Did not work.")
    for quiet in (entry(alert=None), entry(action="open_page", alert=None), entry(age=7200)):
        assert notify.build(quiet, CFG) is None


def test_alerts_are_off_until_keys_are_entered(pushover):
    sender = notify.Alerts(api=pushover.url)
    sender.send(entry())
    sender.configure({"user_key": "u", "api_token": ""})
    sender.send(entry())
    time.sleep(0.3)
    assert pushover.got == []


def test_alerts_send_in_the_background(pushover):
    sender = notify.Alerts(api=pushover.url)
    sender.configure({"user_key": "u", "api_token": "t"})
    sender.send(entry())
    sender.send(entry(who="Owner", alert=None))
    sender.send(entry(who="Alex", action="stop", alert="high"))
    deadline = time.time() + 5
    while len(pushover.got) < 2 and time.time() < deadline:
        time.sleep(0.05)
    assert [m["title"].split(":")[0] for m in pushover.got] == ["Sam", "Alex"]
    assert pushover.got[1]["priority"] == "1" and pushover.got[0]["token"] == "t"


def test_retries_outages_but_not_rejections(pushover, monkeypatch):
    monkeypatch.setattr(notify.time, "sleep", lambda s: None)
    pushover.codes[:] = [500, 503]
    assert notify.send(notify.build(entry(), CFG), CFG, pushover.url)
    pushover.codes[:] = [400]
    assert not notify.send(notify.build(entry(), CFG), CFG, pushover.url)
    assert len(pushover.got) == 1
