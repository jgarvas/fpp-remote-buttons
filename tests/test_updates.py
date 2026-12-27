"""A newer Tailscale or cloudflared: remote_buttons/updates.py (the daily check), the banner line, the
Remote access tab's fields, apply.sh turning the check on and off, and pkg-update.sh's refusals."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import banner, updates  # noqa: E402
from test_scripts import fpp  # noqa: E402,F401  (the fake FPP fixture)

ROOT = Path(__file__).parents[1]
TS_JSON = json.dumps({"Tarballs": {"arm64": "tailscale_1.106.6_arm64.tgz"}, "TarballsVersion": "1.106.6", "Version": "1.106.6"})
CF_INDEX = "Package: cloudflared\nVersion: 2026.12.2\nArchitecture: arm64\n"


@pytest.fixture
def player(tmp_path, monkeypatch):
    """A media folder, plugin data, and fake tailscale and cloudflared that report a version."""
    media = tmp_path / "media"
    data = media / "plugindata" / "fpp-remote-buttons"
    (media / "config").mkdir(parents=True)
    data.mkdir(parents=True)
    bins = {}
    for pkg, out in (("tailscale", "1.104.2\n  tailscale commit: abc\n"), ("cloudflared", "cloudflared version 2026.10.0 (built 2026-10-01)\n")):
        exe = tmp_path / pkg
        # tailscale status --json: connected, unless the test writes another state to ts-state.
        status = (f'if [ "$1" = status ]; then printf \'{{"BackendState": "%s"}}\' "$(cat {tmp_path}/ts-state 2>/dev/null || echo Running)"; exit 0; fi\n'
                  if pkg == "tailscale" else "")
        exe.write_text(f"#!/bin/sh\n{status}printf '{out}'\n")
        exe.chmod(0o755)
        bins[pkg] = exe
        monkeypatch.setenv("REMOTE_BUTTONS_" + pkg.upper(), str(exe))
    monkeypatch.setattr(updates, "arch", lambda: "arm64")
    apt = tmp_path / "apt"
    (apt / "sources.list.d").mkdir(parents=True)
    monkeypatch.setenv("REMOTE_BUTTONS_APT_DIR", str(apt))
    monkeypatch.setenv("REMOTE_BUTTONS_DPKG_INSTALLED", "")
    monkeypatch.setenv("REMOTE_BUTTONS_RUN_DIR", str(data))        # the banner's folder in memory

    class P:
        pass
    p = P()
    p.media, p.data, p.bins, p.apt = media, data, bins, apt

    def conf(**kv):
        (media / "config" / "plugin.fpp-remote-buttons").write_text("".join(f'{k} = "{v}"\n' for k, v in kv.items()))
    p.conf = conf
    return p


def answers(url):
    if "tailscale" in url:
        return TS_JSON
    assert url == "https://pkg.cloudflare.com/cloudflared/dists/any/main/binary-arm64/Packages"
    return CF_INDEX


def test_versions_compare_as_numbers():
    assert updates.newer("1.106.6", "1.104.2") and updates.newer("1.106.10", "1.106.9")
    assert updates.newer("2026.12.2", "2026.10.0")
    assert not updates.newer("1.106.6", "1.106.6") and not updates.newer("1.104.0", "1.106.6")
    assert not updates.newer(None, "1.0") and not updates.newer("1.2", None) and not updates.newer("junk", "1.0")


def test_installed_versions_are_read_from_the_programs(player):
    assert updates.installed_version("tailscale") == "1.104.2"
    assert updates.installed_version("cloudflared") == "2026.10.0"


def test_newest_versions_from_each_package_source(monkeypatch):
    monkeypatch.setattr(updates, "arch", lambda: "arm64")
    assert updates.latest_version("tailscale", answers) == "1.106.6"
    many = "Version: 2026.9.0\n\nVersion: 2026.12.2\n\nVersion: 2026.11.1\n"
    assert updates.latest_version("cloudflared", lambda url: many) == "2026.12.2"
    with pytest.raises(ValueError):
        updates.latest_version("tailscale", lambda url: "{}")


def test_checks_only_the_way_in_in_use(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")
    assert updates.check(player.data, player.media, get=answers) is None
    assert not (player.data / "tailscale" / "latest.json").exists()
    assert not (player.data / "cloudflare" / "latest.json").exists()
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")
    r = updates.check(player.data, player.media, get=answers, now=1_800_000_000)
    assert r == {"package": "cloudflared", "checked": 1_800_000_000, "installed": "2026.10.0",
                 "latest": "2026.12.2", "error": None}
    assert json.loads((player.data / "cloudflare" / "latest.json").read_text()) == r
    assert not (player.data / "tailscale" / "latest.json").exists()


def test_not_on_this_player_means_no_check(player, monkeypatch):
    monkeypatch.setenv("REMOTE_BUTTONS_TAILSCALE", str(player.media / "nowhere"))
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    assert updates.check(player.data, player.media, get=answers) is None


def test_a_failed_check_is_saved_not_raised(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")

    def down(url):
        raise OSError("Network is unreachable")
    r = updates.check(player.data, player.media, get=down)
    assert r["latest"] is None and "Couldn't check for a newer Tailscale: Network is unreachable" in r["error"]
    assert updates.status(player.data, "tailscale")["latest_error"] == r["error"]


def test_the_check_puts_a_newer_version_in_the_banner(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    updates.check(player.data, player.media, get=answers)
    text = (player.data / "banner.txt").read_text()
    assert "A newer Tailscale is available (1.106.6; this player has 1.104.2)" in text
    assert not set("<>&") & set(text)


def test_no_banner_once_up_to_date_or_for_another_way_in(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    updates.check(player.data, player.media, get=answers)
    assert updates.notice(player.data, "portforward") is None          # chose another way in since
    assert updates.notice(player.data, "cloudflare") is None
    current = TS_JSON.replace("1.106.6", "1.104.2")
    updates.check(player.data, player.media, get=lambda url: current)
    assert (player.data / "banner.txt").read_text() == ""


def test_turn_back_on_comes_before_the_update_notice(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    updates.check(player.data, player.media, get=answers)
    (player.data / "restore-pending").touch()
    out = banner.messages(player.data, "tailscale", False)
    assert len(out) == 1 and "Turn back on" in out[0]


def test_who_installed_it(player):
    assert updates.how_installed("tailscale", player.data) == "other"       # a copied program, no package
    os.environ["REMOTE_BUTTONS_DPKG_INSTALLED"] = "tailscale,cloudflared"
    for pkg in ("tailscale", "cloudflared"):                                # installing the package replaces the file
        replace_program(player.bins[pkg], "1.0\\n")
    assert updates.how_installed("tailscale", player.data) == "other"       # a package, but no vendor source
    (player.apt / "sources.list.d" / "tailscale.list").write_text("deb https://pkgs.tailscale.com/stable/debian trixie main\n")
    (player.apt / "sources.list.d" / "old.list").write_text("# deb https://pkg.cloudflare.com/cloudflared any main\n")
    assert updates.how_installed("tailscale", player.data) == "apt"
    assert updates.how_installed("cloudflared", player.data) == "other"     # its source is commented out
    (player.data / "tailscale").mkdir(exist_ok=True)
    (player.data / "tailscale" / "installed-by-plugin").touch()
    assert updates.how_installed("tailscale", player.data) == "plugin"


def test_the_tab_gets_the_newest_version_and_who_installed_it(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")
    updates.check(player.data, player.media, get=answers, now=1_800_000_000)
    assert updates.status(player.data, "cloudflared") == {
        "latest": "2026.12.2", "latest_checked": 1_800_000_000, "latest_error": None, "newer": True, "how_installed": "other"}
    assert updates.status(player.data, "tailscale")["latest"] is None


# apply.sh: the daily check runs only while Tailscale or Cloudflare is the way in and on this player.

def fake_program(fpp, name):
    exe = fpp.media.parent / "bin" / name
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)


def conf(fpp, **kv):
    (fpp.media / "config/plugin.fpp-remote-buttons").write_text("".join(f'{k} = "{v}"\n' for k, v in kv.items()))


def test_apply_turns_the_daily_check_on_and_off(fpp):
    fpp.data.mkdir(parents=True, exist_ok=True)
    conf(fpp, RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")
    fpp.run("apply.sh")
    assert not any("updates" in c and " is-" not in c for c in fpp.systemctl())   # cloudflared isn't installed
    fake_program(fpp, "cloudflared")
    fpp.run("apply.sh")
    calls = fpp.systemctl()
    assert "systemctl enable --now fpp-remote-buttons-updates.timer" in calls
    assert "systemctl start --no-block fpp-remote-buttons-updates.service" in calls   # checks straight away
    assert (fpp.data / "updates.watching").read_text().strip() == "cloudflared"
    before = len([c for c in fpp.systemctl() if "updates.service" in c])
    fpp.run("apply.sh")
    assert len([c for c in fpp.systemctl() if "updates.service" in c]) == before     # not again on every run
    conf(fpp, RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")
    fpp.run("apply.sh")
    assert "systemctl disable --now fpp-remote-buttons-updates.timer" in fpp.systemctl()
    assert not (fpp.data / "updates.watching").exists()


def test_no_daily_check_while_remote_buttons_is_off(fpp):
    fpp.data.mkdir(parents=True, exist_ok=True)
    fake_program(fpp, "cloudflared")
    conf(fpp, RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")
    fpp.run("apply.sh")
    assert (fpp.data / "updates.watching").exists()
    conf(fpp, RemoteButtonsEnabled="0", RemoteButtonsAccess="cloudflare")         # turned off
    fpp.run("apply.sh")
    assert "systemctl disable --now fpp-remote-buttons-updates.timer" in fpp.systemctl()
    assert not (fpp.data / "updates.watching").exists()


def test_the_check_itself_stands_down_while_not_running(player, tmp_path):
    asked = []
    player.conf(RemoteButtonsEnabled="0", RemoteButtonsAccess="cloudflare")       # cloudflared stops when off
    assert updates.check(player.data, get=lambda *a, **k: asked.append(a)) is None and asked == []
    (tmp_path / "ts-state").write_text("Stopped")                                 # Tailscale disconnected
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    assert updates.check(player.data, get=lambda *a, **k: asked.append(a)) is None and asked == []
    (tmp_path / "ts-state").write_text("Running")
    (player.data / "restore-pending").touch()                                     # waiting for Turn back on
    assert updates.check(player.data, get=lambda *a, **k: asked.append(a)) is None and asked == []


def test_a_connected_tailscale_is_checked_even_with_remote_buttons_off(player):
    # The owner may keep Tailscale connected to reach the player: it's still running, so still checked.
    player.conf(RemoteButtonsEnabled="0", RemoteButtonsAccess="tailscale")
    r = updates.check(player.data, player.media, get=answers)
    assert r and r["package"] == "tailscale"


def test_install_and_uninstall_handle_the_timer(fpp):
    fpp.run("fpp_install.sh")
    assert (fpp.units / "fpp-remote-buttons-updates.timer").exists()
    service = (fpp.units / "fpp-remote-buttons-updates.service").read_text()
    assert "User=fpp" in service and "remote_buttons.updates check" in service and "@" not in service.split("ExecStart=")[1].split()[0]
    fpp.run("fpp_uninstall.sh")
    assert not (fpp.units / "fpp-remote-buttons-updates.timer").exists()
    assert not (fpp.units / "fpp-remote-buttons-updates.service").exists()


# pkg-update.sh: a copy something else installed is updated only from the vendor's package source.

def run_update(tmp_path, pkg, installed_by_plugin=False, dpkg_installed=True, source=None, status="install ok installed"):
    bin_, data = tmp_path / "bin", tmp_path / "data"
    bin_.mkdir()
    data.mkdir()
    if installed_by_plugin:
        (data / "installed-by-plugin").touch()
    calls = tmp_path / "calls"
    (bin_ / "dpkg-query").write_text("#!/bin/bash\n" + (f"case \"$*\" in *Status*) printf '{status}';; *) printf '1.0';; esac\n"
                                                        if dpkg_installed else "exit 1\n"))
    for name in ("apt-get", "systemctl"):
        (bin_ / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{calls}"\n')
    (bin_ / pkg).write_text("#!/bin/sh\nexit 0\n")
    for f in bin_.iterdir():
        f.chmod(0o755)
    script = (ROOT / "scripts/pkg-update.sh").read_text()
    if source is not None:                                   # point the source search at a test folder
        lists = tmp_path / "lists"
        lists.mkdir()
        if source:
            (lists / "vendor.list").write_text(source)
        script = script.replace("/etc/apt/sources.list.d", str(lists))
    (tmp_path / "pkg-update.sh").write_text(script)
    out = subprocess.run(["bash", str(tmp_path / "pkg-update.sh"), pkg, str(data)], capture_output=True, text=True,
                         env={**os.environ, "PATH": f"{bin_}:/usr/bin:/bin"}, timeout=30)
    return out, (calls.read_text() if calls.exists() else "")


def test_a_removed_package_with_config_left_counts_as_not_installed(tmp_path):
    out, calls = run_update(tmp_path, "cloudflared", source="deb https://pkg.cloudflare.com/cloudflared any main\n",
                            status="deinstall ok config-files")
    assert out.returncode == 1 and "wasn't installed from a package" in out.stdout and "apt-get" not in calls


def test_update_refuses_a_copy_not_installed_from_a_package(tmp_path):
    out, calls = run_update(tmp_path, "cloudflared", dpkg_installed=False, source="")
    assert out.returncode == 1 and "wasn't installed from a package" in out.stdout and "apt-get" not in calls


def test_update_refuses_a_package_without_the_vendor_source(tmp_path):
    out, calls = run_update(tmp_path, "tailscale", source="")
    assert out.returncode == 1 and "doesn't come from pkgs.tailscale.com" in out.stdout and "apt-get" not in calls
    assert "as you confirmed" not in out.stdout


def test_update_updates_another_copy_from_the_vendor_source(tmp_path):
    out, calls = run_update(tmp_path, "tailscale", source="deb https://pkgs.tailscale.com/stable/debian trixie main\n")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "wasn't installed by Remote Buttons" in out.stdout
    assert "--only-upgrade" in calls and "vendor.list" in calls
    assert "systemctl start --no-block fpp-remote-buttons-updates.service" in calls     # the page follows


# An update made outside the plugin (apt upgrade, another plugin) counts straight away.

def replace_program(exe, version_line):
    import time as _t
    _t.sleep(0.01)                                           # a new modification time, as a real update makes
    exe.write_text(f"#!/bin/sh\nprintf '{version_line}'\n")
    exe.chmod(0o755)


def test_a_manual_update_clears_the_notice_and_the_banner(player):
    player.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    updates.check(player.data, player.media, get=answers)
    assert "A newer Tailscale" in (player.data / "banner.txt").read_text()
    replace_program(player.bins["tailscale"], "1.106.6\\n")   # the owner ran apt upgrade
    assert updates.notice(player.data, "tailscale") is None
    s = updates.status(player.data, "tailscale")               # the Remote access tab reads status
    assert s["newer"] is False
    assert (player.data / "banner.txt").read_text() == ""      # and the banner follows at once
    assert json.loads((player.data / "tailscale" / "latest.json").read_text())["installed"] == "1.106.6"


def test_the_version_is_asked_only_when_the_program_changes(player):
    exe, count = player.bins["cloudflared"], player.data / "asked"
    exe.write_text(f"#!/bin/sh\necho x >> '{count}'\nprintf 'cloudflared version 2026.10.0 (built)\\n'\n")
    exe.chmod(0o755)
    for _ in range(3):
        assert updates.live_version("cloudflared", player.data) == "2026.10.0"
    assert count.read_text().count("x") == 1
    replace_program(exe, "cloudflared version 2026.12.2 (built)\\n")
    assert updates.live_version("cloudflared", player.data) == "2026.12.2"


def test_dpkg_is_asked_once_per_program_file_and_not_at_all_without_one(player, monkeypatch):
    asked = []
    monkeypatch.setattr(updates, "dpkg_installed", lambda pkg: asked.append(pkg) or True)
    for _ in range(3):
        updates.how_installed("cloudflared", player.data)
    assert asked == ["cloudflared"]
    monkeypatch.setenv("REMOTE_BUTTONS_TAILSCALE", str(player.media / "nowhere"))
    assert updates.how_installed("tailscale", player.data) == "other" and asked == ["cloudflared"]
