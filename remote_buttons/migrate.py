"""Names the plugin uses in FPP's shared folders, and moving older installs to them.

FPP's music folder has no subfolders that work well in its File Manager, and things the plugin puts
in shared places start with its repo name (FPP plugin-list review). So:

  - sample clips:   music/fpp-remote-buttons-<name>.mp3     (was music/RemoteButtons/<name>.mp3)
  - pause playlists: fpp-remote-buttons_Pause_<minutes>      (was RemoteButtons_Pause_<minutes>)

    python3 -m remote_buttons.migrate <settings.json> <music folder>
        Run by fpp_install.sh as fpp, after it has moved the unchanged clips: points buttons at the
        clips' new names (only where the old file is gone and the new one is there), renames the
        pause buttons' playlists, and makes those playlists through FPP's API, removing an old one
        only if it is still exactly what the plugin made.
    python3 -m remote_buttons.migrate ours <playlist name>     (exit 0 if it's an unchanged one of ours)
"""
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

OLD_DIR = "RemoteButtons"
CLIP_PREFIX = "fpp-remote-buttons-"
PAUSE = re.compile(r"^(?:fpp-remote-buttons|RemoteButtons)_Pause_(\d+)$")
OLD_PAUSE = re.compile(r"^RemoteButtons_Pause_(\d+)$")


def pause_name(minutes):
    return f"fpp-remote-buttons_Pause_{int(minutes)}"


def pause_playlist(name, minutes):
    """The dark playlist a pause button inserts (the same as api.php makes)."""
    seconds = int(minutes) * 60
    return {"name": name, "version": 4, "repeat": 0, "loopCount": 0,
            "desc": f"Remote Buttons: {int(minutes)} dark minutes", "random": 0,
            "leadIn": [], "leadOut": [],
            "mainPlaylist": [{"type": "pause", "enabled": 1, "playOnce": 0, "duration": seconds}],
            "playlistInfo": {"total_duration": seconds, "total_items": 1}}


def is_unchanged(playlist, minutes):
    """Still exactly the playlist the plugin made: its description and one pause of that length."""
    if not isinstance(playlist, dict):
        return False
    items = (playlist.get("leadIn") or []) + (playlist.get("mainPlaylist") or []) + (playlist.get("leadOut") or [])
    return (playlist.get("desc") == f"Remote Buttons: {int(minutes)} dark minutes" and len(items) == 1
            and items[0].get("type") == "pause" and int(items[0].get("duration") or 0) == int(minutes) * 60)


def fpp(method, path, body=None):
    base = os.environ.get("REMOTE_BUTTONS_FPP_URL", "http://127.0.0.1")
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            text = r.read().decode(errors="replace")
            return r.status, (json.loads(text) if text.strip() else None)
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError):
        return None, None


def actions(node):
    """Every action dict in a button's action, including nested ones (a pause's "then")."""
    if isinstance(node, dict):
        if "type" in node:
            yield node
        for v in node.values():
            yield from actions(v)
    elif isinstance(node, list):
        for v in node:
            yield from actions(v)


def migrate_settings(settings, music):
    """Returns (changed, pause minutes renamed)."""
    changed, renamed = False, set()
    for button in settings.get("buttons") or []:
        for a in actions(button.get("action")):
            f = a.get("file")
            if isinstance(f, str) and f.startswith(OLD_DIR + "/") and "/" not in f[len(OLD_DIR) + 1:]:
                name = f[len(OLD_DIR) + 1:]
                if not (music / OLD_DIR / name).exists() and (music / (CLIP_PREFIX + name)).exists():
                    a["file"] = CLIP_PREFIX + name
                    changed = True
            m = OLD_PAUSE.match(str(a.get("playlist") or ""))
            if a.get("type") == "pause" and m:
                a["playlist"] = pause_name(m.group(1))
                renamed.add(int(m.group(1)))
                changed = True
    return changed, renamed


def move_playlists(minutes_list, log=print):
    for minutes in sorted(minutes_list):
        new, old = pause_name(minutes), f"RemoteButtons_Pause_{minutes}"
        code, _ = fpp("GET", "/api/playlist/" + urllib.parse.quote(new))
        if code == 404:
            code, _ = fpp("POST", "/api/playlist/" + urllib.parse.quote(new), pause_playlist(new, minutes))
            log(f"Made the playlist {new}." if code == 200 else f"Couldn't make the playlist {new}; saving the buttons makes it.")
        code, old_pl = fpp("GET", "/api/playlist/" + urllib.parse.quote(old))
        if code == 200 and is_unchanged(old_pl, minutes):
            fpp("DELETE", "/api/playlist/" + urllib.parse.quote(old))
            log(f"Removed the old playlist {old}.")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ours"] and len(argv) == 2:
        m = PAUSE.match(argv[1])
        if not m:
            return 1
        code, pl = fpp("GET", "/api/playlist/" + urllib.parse.quote(argv[1]))
        return 0 if code == 200 and is_unchanged(pl, m.group(1)) else 1
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    path, music = Path(argv[0]), Path(argv[1])
    try:
        settings = json.loads(path.read_text())
    except (OSError, ValueError):
        return 0
    changed, renamed = migrate_settings(settings, music)
    if changed:
        tmp = path.with_name(path.name + ".migrate.tmp")
        tmp.write_text(json.dumps(settings, indent=2) + "\n")
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
        os.replace(tmp, path)
        print("Pointed buttons at the new names of the sample clips and pause playlists.")
    move_playlists(renamed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
