"""Helpers for the plugin's PHP pages, so the rules live in one place (the Python code).

Input is JSON (or text) on stdin, output is JSON on stdout. Secrets never go on a command line.

    validate     {"settings": {...}, "secrets": {...}}  -> {"ok": true} | {"ok": false, "error": "..."}
    qr           the text to encode                     -> an SVG image
    test-alert   {"user_key": "...", "api_token": "..."} -> {"ok": true|false}
    bass-status  {"fpp": {"url": ...}}                  -> {"ok": true, "ready", "reason", "steps", "cards",
                                                            "strengths": {name: label}}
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


def bass_status(payload):
    """Whether FPP's EQ is set up for bass reduction, for the settings page's editor and checklist."""
    from . import bass
    from .fpp import FPP
    fpp = payload.get("fpp") if isinstance(payload.get("fpp"), dict) else {}
    result = bass.readiness(FPP(fpp.get("url") or "http://127.0.0.1", fpp.get("username"), fpp.get("password")), bass.CONF)
    STRENGTHS, describe = bass.STRENGTHS, bass.describe
    return {"ok": True, **result, "strengths": {k: describe(k) for k in STRENGTHS}}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    command = argv[0] if argv else ""
    data = sys.stdin.read()
    if command == "qr":
        sys.stdout.write(qr(data.strip()))
        return 0
    if command not in ("validate", "test-alert", "bass-status"):
        print(json.dumps({"ok": False, "error": f"unknown command {command!r}"}))
        return 2
    try:
        payload = json.loads(data or "{}")
    except ValueError:
        print(json.dumps({"ok": False, "error": "not JSON"}))
        return 2
    result = {"validate": validate, "test-alert": test_alert, "bass-status": bass_status}[command](payload)
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
