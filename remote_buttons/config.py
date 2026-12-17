"""Loads settings: JSON written by the plugin's pages, or TOML edited by hand.

The original single-server format ([[users]] with `only`, and buttons with a `type`) is converted
on load, so an existing config.toml keeps working.
"""
import json
import re
import tomllib
from pathlib import Path

SCHEMA = 1


def load(path, secrets_path=None):
    path = Path(path)
    with open(path, "rb") as f:
        cfg = json.load(f) if path.suffix == ".json" else tomllib.load(f)
    if "schema" not in cfg and "users" in cfg:
        cfg = from_legacy(cfg)
    if cfg.get("schema") != SCHEMA:
        raise ValueError(f"settings schema {cfg.get('schema')!r} is not supported (expected {SCHEMA})")
    if secrets_path and Path(secrets_path).exists():
        merge_secrets(cfg, json.loads(Path(secrets_path).read_text()))
    return cfg


def merge_secrets(cfg, secrets):
    """Tokens, PIN hashes and Pushover keys live in a separate 0600 file in plugindata/."""
    for link in cfg["links"]:
        if link["id"] in secrets.get("tokens", {}):
            link["token"] = secrets["tokens"][link["id"]]
    for profile in cfg["profiles"]:
        if profile["id"] in secrets.get("pins", {}):
            profile["pin"] = secrets["pins"][profile["id"]]
    if secrets.get("pushover"):
        cfg["pushover"] = secrets["pushover"]


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "person"


def from_legacy(old):
    """Each person becomes a link with a profile of the buttons they could see."""
    buttons = []
    for b in old["buttons"]:
        kind = b["type"]
        if kind == "announce":
            action = {"type": "aa", "slot": b["slot"]}
        elif kind == "pause":
            action = {"type": "pause", "minutes": b["minutes"], "playlist": b["playlist"]}
        elif kind == "resume":
            action = {"type": "resume"}
        elif kind == "run":
            action = {"type": "playlist", "playlist": b["playlist"]}
        elif kind == "stop":
            action = {"type": "stop", "mode": "now"}
            if b.get("playlist"):
                action["playlist"] = b["playlist"]
            if "slot" in b:
                action["then"] = {"type": "aa", "slot": b["slot"]}
        else:
            raise ValueError(f"button {b['id']}: unknown type {kind}")
        new = {"id": b["id"], "label": b["label"], "action": action, "alert": True}
        if "confirm" in b:
            new["confirm"] = b["confirm"]
        if kind == "stop":
            new["priority"] = "high"
        buttons.append(new)
    known = {u["name"] for u in old["users"]}
    for b in old["buttons"]:
        unknown = set(b.get("only", [])) - known
        if unknown:
            raise ValueError(f"button {b['id']}: unknown people in 'only': {unknown}")
    profiles, links = [], []
    for u in old["users"]:
        pid = slug(u["name"])
        profiles.append({"id": pid, "name": u["name"],
                         "buttons": [b["id"] for b in old["buttons"] if u["name"] in b.get("only", [u["name"]])]})
        links.append({"id": pid, "name": u["name"], "profile": pid, "token": u["token"]})
    new = {k: v for k, v in old.items() if k not in ("users", "buttons")}
    return {**new, "schema": SCHEMA, "buttons": buttons, "profiles": profiles, "links": links}
