"""Helpers for the plugin's PHP pages, so the rules live in one place (the Python code).

Input is JSON (or text) on stdin, output is JSON on stdout. Secrets never go on a command line.

    validate     {"settings": {...}, "secrets": {...}}  -> {"ok": true} | {"ok": false, "error": "..."}
    qr           the text to encode                     -> an SVG image
    test-alert   {"user_key": "...", "api_token": "..."} -> {"ok": true|false}
"""
import json
import sys
import tempfile
from pathlib import Path


def validate(payload):
    from .config import SCHEMA, merge_secrets
    from .relay import Relay
    settings = payload.get("settings")
    if not isinstance(settings, dict):
        return {"ok": False, "error": "no settings"}
    if settings.get("schema") != SCHEMA:
        return {"ok": False, "error": f"settings schema must be {SCHEMA}"}
    cfg = json.loads(json.dumps(settings))          # a copy, never the caller's object
    merge_secrets(cfg, payload.get("secrets") or {})
    with tempfile.TemporaryDirectory() as tmp:      # nothing is written to the real data folder
        cfg["data_dir"] = tmp
        try:
            Relay(cfg, Path(tmp))
        except (ValueError, KeyError, TypeError) as e:
            return {"ok": False, "error": str(e).strip("'\"")}
    return {"ok": True}


def qr(text):
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, border=2)
    return img.to_string(encoding="unicode")


def test_alert(keys):
    from .alerts import send
    if not isinstance(keys, dict) or not (keys.get("user_key") and keys.get("api_token")):
        return {"ok": False, "error": "Enter and save your Pushover keys first."}
    ok = send({"title": "Remote Buttons", "message": "Alerts are working.", "priority": 0},
              {"user_key": keys["user_key"], "api_token": keys["api_token"]}, retry=False)
    return {"ok": ok} if ok else {"ok": False, "error": "Pushover didn't accept the alert. Check the keys."}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else ""
    data = sys.stdin.read()
    if command == "qr":
        sys.stdout.write(qr(data.strip()))
        return 0
    if command not in ("validate", "test-alert"):
        print(json.dumps({"ok": False, "error": f"unknown command {command!r}"}))
        return 2
    try:
        payload = json.loads(data or "{}")
    except ValueError:
        print(json.dumps({"ok": False, "error": "not JSON"}))
        return 2
    result = validate(payload) if command == "validate" else test_alert(payload)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
