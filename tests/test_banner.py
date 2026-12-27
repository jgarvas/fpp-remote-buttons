"""FPP's banner: the messages remote_buttons/banner.py writes for the banner relay in fppd
(banner/RemoteButtonsBanner.cpp, built and tested on a player), apply.sh writing them, and
callbacks.sh asking fppd to load the relay only when it was built."""
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import banner  # noqa: E402
from test_scripts import fpp  # noqa: E402,F401  (the fake FPP fixture)

ROOT = Path(__file__).parents[1]


def trip(data, **state):
    (data / "breaker.json").write_text(json.dumps({"tripped": True, **state}))


def test_nothing_to_say(tmp_path):
    assert banner.messages(tmp_path, "portforward", True) == []


def test_waiting_for_turn_back_on_comes_first_and_alone(tmp_path):
    (tmp_path / "restore-pending").touch()
    trip(tmp_path, manual=True)
    out = banner.messages(tmp_path, "portforward", False)
    assert len(out) == 1 and "Turn back on" in out[0]


def test_emergency_off(tmp_path):
    trip(tmp_path, manual=True, reason="Turned off with the emergency button")
    [msg] = banner.messages(tmp_path, "cloudflare", True)
    assert "emergency button" in msg and "Make public" in msg


def test_safety_switch_that_comes_back_by_itself(tmp_path):
    until = time.time() + 1800
    trip(tmp_path, reason="Too many requests: 412 in a minute (limit 300).", until=until)
    [msg] = banner.messages(tmp_path, "tailscale", True)
    assert "safety switch" in msg and "Too many requests: 412 in a minute (limit 300)." in msg
    assert time.strftime("%H:%M", time.localtime(until)) in msg and "by itself" in msg


def test_safety_switch_that_stays_off(tmp_path):
    trip(tmp_path, reason="The Cloudflare tunnel publishes more than the button page (fpp.example.com -> http://localhost:80)",
         until=None, tunnel=True)
    [msg] = banner.messages(tmp_path, "cloudflare", True)
    assert "fpp.example.com" in msg and "stays off until you click Make public" in msg
    assert "fpp.example.com to http://localhost:80" in msg and not set("<>&") & set(msg)


def test_no_trip_banner_without_a_public_way_in_or_when_off(tmp_path):
    trip(tmp_path, manual=True)
    assert banner.messages(tmp_path, "home", True) == []
    assert banner.messages(tmp_path, "portforward", False) == []


def test_a_turn_off_that_failed(tmp_path):
    (tmp_path / "cloudflare").mkdir()
    (tmp_path / "cloudflare" / "stop.err").write_text("The Cloudflare tunnel didn't stop...\n")
    [msg] = banner.messages(tmp_path, "home", True)
    assert "may still be public" in msg


def test_written_in_one_step_and_only_when_it_changes(tmp_path, monkeypatch):
    monkeypatch.setenv("REMOTE_BUTTONS_RUN_DIR", str(tmp_path))
    assert banner.write(tmp_path, ["one", "two\nlines"]) is True
    assert (tmp_path / "banner.txt").read_text() == "one\ntwo lines\n"
    assert banner.write(tmp_path, ["one", "two\nlines"]) is False
    assert banner.write(tmp_path, []) is True and (tmp_path / "banner.txt").read_text() == ""
    assert not (tmp_path / "banner.txt.tmp").exists()


def test_the_banner_lives_in_memory_and_a_missing_folder_is_no_error(tmp_path, monkeypatch):
    monkeypatch.delenv("REMOTE_BUTTONS_RUN_DIR", raising=False)
    assert banner.run_dir() == Path("/run/fpp-remote-buttons")
    monkeypatch.setenv("REMOTE_BUTTONS_RUN_DIR", str(tmp_path / "missing"))
    assert banner.write(tmp_path, ["x"]) is False
    src = (Path(__file__).parents[1] / "banner/RemoteButtonsBanner.cpp").read_text()
    assert '"/run/fpp-remote-buttons/banner.txt"' in src and "O_NOFOLLOW" in src and "plugindata" not in src


def test_install_makes_the_folder_at_boot_and_uninstall_removes_it(fpp, tmp_path):
    fpp.data.mkdir(parents=True, exist_ok=True)
    (fpp.data / "banner.txt").write_text("old\n")
    assert fpp.run("fpp_install.sh").returncode == 0
    conf = (tmp_path / "tmpfiles.d/fpp-remote-buttons.conf").read_text()
    assert conf == f"d {fpp.run_dir} 0755 fpp fpp -\n"
    assert not (fpp.data / "banner.txt").exists()                     # the old file on the SD card goes
    assert fpp.run("fpp_uninstall.sh").returncode == 0
    assert not (tmp_path / "tmpfiles.d/fpp-remote-buttons.conf").exists() and not fpp.run_dir.exists()


def test_apply_writes_the_banner_however_it_ends(fpp):
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text(
        'RemoteButtonsEnabled = "1"\nRemoteButtonsAccess = "portforward"\n')
    fpp.data.mkdir(parents=True, exist_ok=True)
    trip(fpp.data, manual=True)
    fpp.run("apply.sh")
    assert "emergency button" in (fpp.run_dir / "banner.txt").read_text()
    (fpp.data / "breaker.json").write_text(json.dumps({"tripped": False}))
    fpp.run("apply.sh")
    assert (fpp.run_dir / "banner.txt").read_text() == ""


def test_fppd_is_asked_to_load_the_relay_only_once_it_is_built(tmp_path):
    plugin = tmp_path / "fpp-remote-buttons"
    plugin.mkdir()
    script = plugin / "callbacks.sh"
    script.write_bytes((ROOT / "callbacks.sh").read_bytes())
    script.chmod(0o755)
    listed = lambda: subprocess.run([str(script), "--list"], capture_output=True, text=True).stdout.strip()
    assert listed() == ""                                     # not built: fppd leaves it alone
    (plugin / "libfpp-remote-buttons.so").write_bytes(b"")
    assert listed() == "c++"


def test_the_build_outputs_stay_out_of_git():
    ignored = (ROOT / ".gitignore").read_text().split()
    assert "*.o" in ignored and "*.so" in ignored
