"""The install, apply and uninstall scripts, run against a fake FPP layout with systemctl stubbed."""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
UNITS = ["fpp-remote-buttons.service", "fpp-remote-buttons-apply.service", "fpp-remote-buttons-apply.path",
         "fpp-remote-buttons-apply.timer",
         "fpp-remote-buttons-cloudflared.service", "fpp-remote-buttons-pf.service", "fpp-remote-buttons-pf.timer"]


HIDDEN = ("tailscale", "cloudflared", "tailscaled")
_system_path = []


def system_path():
    """The real PATH, minus a real tailscale or cloudflared (review item 28): a folder holding one is
    swapped for a folder of links to everything else in it, so the tests only ever see the fakes."""
    if _system_path:
        return _system_path[0]
    import tempfile
    dirs = []
    for d in os.environ["PATH"].split(os.pathsep):
        p = Path(d)
        if not p.is_dir() or not any((p / n).exists() for n in HIDDEN):
            dirs.append(d)
            continue
        shadow = Path(tempfile.mkdtemp(prefix="rb-path-"))
        for entry in p.iterdir():
            if entry.name not in HIDDEN:
                (shadow / entry.name).symlink_to(entry)
        dirs.append(str(shadow))
    _system_path.append(os.pathsep.join(dirs))
    return _system_path[0]


@pytest.fixture
def fpp(tmp_path):
    """A fake FPP: /opt/fpp/scripts/common, a media folder, a units folder, and stub commands."""
    fppdir, media, units, bin_ = (tmp_path / n for n in ("fpp", "media", "units", "bin"))
    for d in (fppdir / "scripts", media / "logs", media / "config", units, bin_):
        d.mkdir(parents=True)
    (fppdir / "scripts/common").write_text(f'MEDIADIR="{media}"\nLOGDIR="{media}/logs"\n')
    calls = tmp_path / "calls"
    active = tmp_path / "active"
    (bin_ / "systemctl").write_text(f'''#!/bin/bash
echo "systemctl $*" >> "{calls}"
# "active" makes every unit look running, until this script stops that unit (a marker per unit);
# stopping works unless a test says it doesn't (active.stop-fails).
last="${{@: -1}}"
case "$1" in
  stop) [ -f "{active}.stop-fails" ] || touch "{active}.stopped.${{last}}" ;;
  disable) if [ "$2" = --now ] && [ ! -f "{active}.stop-fails" ]; then touch "{active}.stopped.${{last}}"; fi ;;
  start|restart|enable) rm -f "{active}.stopped.${{last}}" ;;
esac
# fppd runs unless a test stops FPP (active.fppd-down) or it's still starting (active.fppd-activating).
if [ "$1" = is-active ] && [ "$last" = fppd.service ]; then
  if [ -f "{active}.fppd-down" ]; then s=inactive; elif [ -f "{active}.fppd-activating" ]; then s=activating; else s=active; fi
  [ "$2" = --quiet ] || echo "$s"; [ "$s" = active ]; exit
fi
case "$1" in is-active|is-enabled) [ -f "{active}" ] && [ ! -f "{active}.stopped.${{last}}" ] ;; *) exit 0 ;; esac
''')
    # install(1) with owner flags needs root; keep the copy and the mode, drop the owner.
    (bin_ / "install").write_text('''#!/bin/bash
args=(); while [ $# -gt 0 ]; do case "$1" in -o|-g) shift 2 ;; *) args+=("$1"); shift ;; esac; done
exec /usr/bin/install "${args[@]}"
''')
    (bin_ / "chown").write_text(f'#!/bin/bash\necho "chown $*" >> "{calls}"\n')
    (bin_ / "python3").write_text(f'#!/bin/bash\nexec "{sys.executable}" "$@"\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    env = {**os.environ, "FPPDIR": str(fppdir), "REMOTE_BUTTONS_UNITDIR": str(units),
           # No systemd-resolved unless a test makes one (so a Linux machine running it can't change results).
           "REMOTE_BUTTONS_RESOLVED_STUB": str(tmp_path / "stub-resolv.conf"),
           # The banner's folder in memory (/run on a player), and its tmpfiles.d entry.
           "REMOTE_BUTTONS_RUN_DIR": str(tmp_path / "run"),
           "REMOTE_BUTTONS_TMPFILES_DIR": str(tmp_path / "tmpfiles.d"),
           "PATH": f"{bin_}:{system_path()}"}
    for name in ("REMOTE_BUTTONS_CLOUDFLARED", "REMOTE_BUTTONS_TAILSCALE"):
        env.pop(name, None)

    class F:
        pass
    f = F()
    f.media, f.units, f.env, f.calls, f.active = media, units, env, calls, active
    f.data = media / "plugindata/fpp-remote-buttons"
    f.run_dir = tmp_path / "run"
    f.run_dir.mkdir()

    def run(script, **extra):
        out = subprocess.run(["bash", str(ROOT / "scripts" / script)], env={**env, **extra},
                             capture_output=True, text=True, timeout=60)
        return out

    def systemctl():
        return calls.read_text().splitlines() if calls.exists() else []
    f.run, f.systemctl = run, systemctl
    return f


def test_install_sets_up_but_starts_nothing(fpp):
    r = fpp.run("fpp_install.sh")
    assert r.returncode == 0, r.stderr
    assert json.loads((fpp.data / "settings.json").read_text())["schema"] == 1
    assert json.loads((fpp.data / "secrets.json").read_text()) == {}
    assert oct((fpp.data / "secrets.json").stat().st_mode & 0o777) == "0o600"
    for unit in UNITS:
        text = (fpp.units / unit).read_text()
        assert "@" not in text.replace("@anthropic", ""), unit
    assert str(fpp.media) in (fpp.units / "fpp-remote-buttons.service").read_text()
    calls = fpp.systemctl()
    assert "systemctl enable --now fpp-remote-buttons-apply.path" in calls
    assert not any("fpp-remote-buttons.service" in c and ("start" in c or "enable" in c) for c in calls
                   if "apply" not in c and "is-enabled" not in c)


def test_install_again_keeps_settings(fpp):
    fpp.run("fpp_install.sh")
    (fpp.data / "settings.json").write_text('{"schema": 1, "edited": true}')
    assert fpp.run("fpp_install.sh").returncode == 0
    assert json.loads((fpp.data / "settings.json").read_text())["edited"]


def test_install_refuses_without_packages(fpp, tmp_path):
    (tmp_path / "bin/python3").unlink()
    (tmp_path / "bin/python3").write_text("#!/bin/bash\nexit 1\n")
    (tmp_path / "bin/python3").chmod(0o755)
    r = fpp.run("fpp_install.sh")
    assert r.returncode == 1 and "FPP 10" in r.stdout


def test_apply_follows_the_setting(fpp):
    fpp.run("apply.sh")                                   # no config yet: stays off, quietly
    assert not any("restart" in c or "disable" in c for c in fpp.systemctl())
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsEnabled = "1"\nRemoteButtonsPort = "8099"\n')
    assert fpp.run("apply.sh").returncode == 0
    assert "systemctl restart fpp-remote-buttons.service" in fpp.systemctl()
    assert "button page on (port 8099)" in (fpp.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    fpp.active.touch()
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text("RemoteButtonsEnabled = 0\n")   # unquoted works too
    fpp.run("apply.sh")
    assert "systemctl disable --now fpp-remote-buttons.service" in fpp.systemctl()


def test_uninstall_removes_everything_and_can_run_twice(fpp):
    sys.path.insert(0, str(Path(__file__).parent))
    from fake_fpp import FakeFPP
    player = FakeFPP()
    sys.path.insert(0, str(ROOT))
    from remote_buttons.migrate import pause_playlist
    edited = pause_playlist("fpp-remote-buttons_Pause_5", 5)
    edited["leadIn"] = [{"type": "effect", "effectName": "Sign"}]          # the owner added to it: theirs now
    player.saved_playlists.update({"fpp-remote-buttons_Pause_10": pause_playlist("fpp-remote-buttons_Pause_10", 10),
                                   "RemoteButtons_Pause_3": pause_playlist("RemoteButtons_Pause_3", 3),
                                   "fpp-remote-buttons_Pause_5": edited, "Show": {}})
    player.playlists = list(player.saved_playlists)
    fpp.run("fpp_install.sh")
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsEnabled = "1"\n')
    for _ in range(2):
        assert fpp.run("fpp_uninstall.sh", REMOTE_BUTTONS_FPP_URL=player.url).returncode == 0
    assert not any((fpp.units / u).exists() for u in UNITS)
    assert not fpp.data.exists() and not (fpp.media / "config/plugin.fpp-remote-buttons").exists()
    assert not list((fpp.media / "logs").glob("plugin-fpp-remote-buttons.log*"))     # the log too
    assert sorted(player.saved_playlists) == ["Show", "fpp-remote-buttons_Pause_5"]   # only unchanged ones of ours
    player.server.shutdown()


def test_reinstall_keeps_buttons_and_links(fpp):
    fpp.run("fpp_install.sh")
    assert fpp.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1").returncode == 0
    assert (fpp.data / "settings.json").exists()
    assert not any((fpp.units / u).exists() for u in UNITS)
    assert (fpp.data / "restore-pending").exists()


def test_after_a_reinstall_nothing_faces_the_network_until_turned_back_on(fpp):
    fpp.run("fpp_install.sh")
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsEnabled = "1"\n')
    fpp.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1")
    fpp.calls.unlink()
    assert fpp.run("fpp_install.sh").returncode == 0           # the second half of the Reinstall
    assert "systemctl restart fpp-remote-buttons.service" not in fpp.systemctl()
    (fpp.data / "restore-pending").unlink()                     # "Turn back on"
    fpp.run("apply.sh")
    assert "systemctl restart fpp-remote-buttons.service" in fpp.systemctl()


def test_scripts_follow_fpp_rules():
    for script in (ROOT / "scripts").glob("*.sh"):
        text = script.read_text()
        assert "sudo" not in text and "reboot" not in text and "| bash" not in text, script.name
        assert os.access(script, os.X_OK), script.name
        assert subprocess.run(["bash", "-n", str(script)]).returncode == 0


def test_log_belongs_to_fpp(fpp):
    """The root scripts must not leave the log owned by root: the service (user fpp) writes to it."""
    log = str(fpp.media / "logs/plugin-fpp-remote-buttons.log")
    for script in ("fpp_install.sh", "apply.sh"):
        fpp.calls.unlink(missing_ok=True)
        assert fpp.run(script).returncode == 0
        assert f"chown -h fpp:fpp {log}" in fpp.systemctl(), script


P = "fpp-remote-buttons-"      # the sample clips' names in FPP's music folder (review items 12, 27)


def clips(fpp):
    music = fpp.media / "music"
    return sorted(p.name for p in music.iterdir() if p.is_file()) if music.exists() else []


def test_install_adds_the_sample_clips(fpp):
    assert fpp.run("fpp_install.sh").returncode == 0
    assert clips(fpp) == sorted(P + p.name for p in (ROOT / "audio").glob("*.mp3")) and clips(fpp)
    assert (fpp.media / f"music/{P}radio-down.mp3").read_bytes() == (ROOT / "audio/radio-down.mp3").read_bytes()


def test_install_never_overwrites_the_owners_clip(fpp):
    music = fpp.media / "music"
    music.mkdir(parents=True)
    (music / f"{P}radio-down.mp3").write_bytes(b"my own recording")
    assert fpp.run("fpp_install.sh").returncode == 0
    assert (music / f"{P}radio-down.mp3").read_bytes() == b"my own recording"
    assert fpp.run("fpp_install.sh").returncode == 0          # an update: still theirs
    assert (music / f"{P}radio-down.mp3").read_bytes() == b"my own recording"


def _old_install(fpp, changed=None):
    """What an older version left: clips in music/RemoteButtons/ and a button pointing at one."""
    old = fpp.media / "music/RemoteButtons"
    old.mkdir(parents=True)
    lines = []
    for src in sorted((ROOT / "audio").glob("*.mp3")):
        (old / src.name).write_bytes(src.read_bytes())
        crc = subprocess.run(["cksum"], input=src.read_bytes(), capture_output=True).stdout.decode().split()
        lines.append(f"{crc[0]} {crc[1]} {src.name}")
    fpp.data.mkdir(parents=True, exist_ok=True)
    (fpp.data / "sample-audio.cksum").write_text("\n".join(lines) + "\n")
    if changed:
        (old / changed).write_bytes(b"owner re-recorded it")
    (fpp.data / "settings.json").write_text(json.dumps({"buttons": [
        {"id": "a", "label": "Radio", "action": {"type": "announce", "file": "RemoteButtons/radio-down.mp3"}},
        {"id": "b", "label": "Driveways", "action": {"type": "announce", "file": "RemoteButtons/driveways.mp3"}},
        {"id": "c", "label": "Break", "action": {"type": "pause", "minutes": 10, "playlist": "RemoteButtons_Pause_10",
                                                 "then": {"type": "announce", "file": "RemoteButtons/show-break.mp3"}}}]}))
    return old


def test_an_update_moves_old_clips_and_points_buttons_at_them(fpp):
    old = _old_install(fpp, changed="driveways.mp3")
    assert fpp.run("fpp_install.sh").returncode == 0
    assert sorted(p.name for p in old.iterdir()) == ["driveways.mp3"]          # the owner's changed copy stays
    assert (fpp.media / f"music/{P}radio-down.mp3").read_bytes() == (ROOT / "audio/radio-down.mp3").read_bytes()
    buttons = json.loads((fpp.data / "settings.json").read_text())["buttons"]
    assert buttons[0]["action"]["file"] == f"{P}radio-down.mp3"
    assert buttons[1]["action"]["file"] == "RemoteButtons/driveways.mp3"       # still their own file
    assert buttons[2]["action"]["playlist"] == "fpp-remote-buttons_Pause_10"
    assert buttons[2]["action"]["then"]["file"] == f"{P}show-break.mp3"
    assert "Moved the sample clip to music/fpp-remote-buttons-radio-down.mp3" in (fpp.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    record = (fpp.data / "sample-audio.cksum").read_text()
    assert f" {P}radio-down.mp3" in record and " driveways.mp3" not in record and "Moved" not in record


def test_an_update_removes_the_empty_old_folder(fpp):
    old = _old_install(fpp)
    assert fpp.run("fpp_install.sh").returncode == 0
    assert not old.exists()


def test_an_update_brings_a_newer_clip_only_over_our_own_copy(fpp, tmp_path):
    assert fpp.run("fpp_install.sh").returncode == 0
    record = fpp.data / "sample-audio.cksum"
    # Pretend the installed copy came from an older release: our record matches what's on disk,
    # but the plugin now ships something different.
    old = fpp.media / f"music/{P}driveways.mp3"
    old.write_bytes(b"older clip")
    crc = subprocess.run(["cksum"], input=b"older clip", capture_output=True).stdout.decode().split()
    lines = [x for x in record.read_text().splitlines() if not x.endswith(f" {P}driveways.mp3")]
    record.write_text("\n".join(lines + [f"{crc[0]} {crc[1]} {P}driveways.mp3"]) + "\n")
    assert fpp.run("fpp_install.sh").returncode == 0
    assert old.read_bytes() == (ROOT / "audio/driveways.mp3").read_bytes()


def test_uninstall_removes_only_unchanged_clips(fpp):
    assert fpp.run("fpp_install.sh").returncode == 0
    music = fpp.media / "music"
    (music / f"{P}driveways.mp3").write_bytes(b"replaced by the owner")
    (music / "my-own.mp3").write_bytes(b"owner's extra clip")
    assert fpp.run("fpp_uninstall.sh").returncode == 0
    assert clips(fpp) == [f"{P}driveways.mp3", "my-own.mp3"]


def test_uninstall_leaves_the_music_folder(fpp):
    assert fpp.run("fpp_install.sh").returncode == 0
    assert fpp.run("fpp_uninstall.sh").returncode == 0
    assert (fpp.media / "music").is_dir() and clips(fpp) == []


def test_reinstall_keeps_the_clips(fpp):
    assert fpp.run("fpp_install.sh").returncode == 0
    assert fpp.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1").returncode == 0
    assert len(clips(fpp)) == 3


def test_after_an_os_upgrade_the_hook_puts_the_units_back_and_waits(fpp):
    fpp.run("fpp_install.sh")
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text('RemoteButtonsEnabled = "1"\n')
    assert fpp.run("postStart.sh").returncode == 0               # units there: nothing to do
    assert not (fpp.data / "restore-pending").exists()
    for u in UNITS:
        (fpp.units / u).unlink()                                # the OS upgrade replaced /etc
    fpp.calls.unlink()
    assert fpp.run("postStart.sh").returncode == 0
    assert (fpp.data / "restore-pending").exists()
    import time
    for _ in range(50):
        if all((fpp.units / u).exists() for u in UNITS):
            break
        time.sleep(0.2)
    assert all((fpp.units / u).exists() for u in UNITS)
    time.sleep(1)
    assert "systemctl restart fpp-remote-buttons.service" not in fpp.systemctl()


def test_plugin_info_privacy_texts_fit_fpps_limits():
    """PLUGININFO_FORMAT.md: the listing check warns over these lengths."""
    p = json.loads((ROOT / "pluginInfo.json").read_text())["privacy"]
    assert len(p["summary"]) <= 200
    assert all(len(s["what"]) <= 100 and len(s["why"]) <= 100 for s in p["sends"])
    assert all(len(c["what"]) <= 100 for c in p["collects"])
    assert all(len(c["what"]) <= 150 for c in p["systemChanges"])


def test_old_pause_playlists_are_renamed_through_fpps_api():
    sys.path[:0] = [str(Path(__file__).parent), str(ROOT)]
    from fake_fpp import FakeFPP
    from remote_buttons import migrate
    player = FakeFPP()
    edited = migrate.pause_playlist("RemoteButtons_Pause_7", 7)
    edited["mainPlaylist"][0]["duration"] = 30                   # the owner changed it
    player.saved_playlists.update({"RemoteButtons_Pause_10": migrate.pause_playlist("RemoteButtons_Pause_10", 10),
                                   "RemoteButtons_Pause_7": edited})
    os.environ["REMOTE_BUTTONS_FPP_URL"] = player.url
    try:
        said = []
        migrate.move_playlists({10, 7}, log=said.append)
    finally:
        del os.environ["REMOTE_BUTTONS_FPP_URL"]
        player.server.shutdown()
    assert sorted(player.saved_playlists) == ["RemoteButtons_Pause_7", "fpp-remote-buttons_Pause_10", "fpp-remote-buttons_Pause_7"]
    assert migrate.is_unchanged(player.saved_playlists["fpp-remote-buttons_Pause_10"], 10)
    assert "Removed the old playlist RemoteButtons_Pause_10." in said


def test_install_removes_the_old_record_stop_folder(fpp):
    old = fpp.data / "recordstop"
    old.mkdir(parents=True)
    (old / "slowdown.wav").write_bytes(b"RIFF")
    assert fpp.run("fpp_install.sh").returncode == 0
    assert not old.exists()


# An emergency off is never missed

def test_the_apply_service_has_no_start_limit():
    unit = (ROOT / "systemd/fpp-remote-buttons-apply.service.in").read_text()
    assert re.search(r"^\[Unit\][^\[]*^StartLimitIntervalSec=0$", unit, re.M | re.S)


def test_install_recovers_a_failed_watcher_and_adds_the_backstop(fpp):
    assert fpp.run("fpp_install.sh").returncode == 0
    calls = fpp.systemctl()
    reset = calls.index("systemctl reset-failed fpp-remote-buttons-apply.service fpp-remote-buttons-apply.path")
    assert reset < calls.index("systemctl enable --now fpp-remote-buttons-apply.path")
    assert "systemctl enable --now fpp-remote-buttons-apply.timer" in calls
    timer = (fpp.units / "fpp-remote-buttons-apply.timer").read_text()
    assert "OnUnitActiveSec=15min" in timer and "Unit=" not in timer        # same name: runs apply.service
    assert fpp.run("fpp_uninstall.sh").returncode == 0
    assert not (fpp.units / "fpp-remote-buttons-apply.timer").exists()
    assert "systemctl disable --now fpp-remote-buttons-apply.timer" in fpp.systemctl()


def test_a_failed_turn_off_keeps_being_retried():
    apply = (ROOT / "scripts/apply.sh").read_text()
    body = apply[apply.index("retry_later() {"):]
    body = body[:body.index("\n}\n")]
    assert "systemctl --no-block start fpp-remote-buttons-apply.service" in body   # the retry unit ends at once
    assert "|| true" not in body and "couldn't schedule a retry" in body


def test_the_banner_is_written_before_the_last_look_for_changes():
    apply = (ROOT / "scripts/apply.sh").read_text()
    last_look = apply.index('if [ "$(inputs)" != "$inputs_at_start" ]')
    assert apply.rindex("\nwrite_banner\ntrap - EXIT\n", 0, last_look) > apply.index("trap write_banner EXIT")


def test_when_fppd_stops_apply_looks_again_without_waiting(fpp):
    # FPP runs each plugin's scripts/postStop.sh when fppd stops; it must be quick and never wait.
    fpp.run("fpp_install.sh")
    fpp.calls.unlink()
    assert fpp.run("postStop.sh").returncode == 0
    assert fpp.systemctl() == ["systemctl start --no-block fpp-remote-buttons-apply.service"]
