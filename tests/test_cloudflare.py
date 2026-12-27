"""Cloudflare Tunnel for the Remote access tab: cfctl (reads, as fpp) and apply.sh / uninstall (root).
A fake `cloudflared` on PATH; nothing here can reach Cloudflare."""
import base64
import json
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import cfctl  # noqa: E402
from test_scripts import fpp  # noqa: E402,F401  (the fake FPP fixture)

TUNNEL = "6ff42ae2-765d-4adf-8112-31c55c1551ef"
TOKEN = base64.b64encode(json.dumps({"a": "0123abcd", "t": TUNNEL, "s": "c2VjcmV0c2VjcmV0"}).encode()).decode()
UNIT = "fpp-remote-buttons-cloudflared.service"


def config(*rules):
    """What cloudflared's local /config answers: its current remotely managed configuration."""
    return {"ingress": list(rules) + [{"service": "http_status:404"}]}


def tunnel(monkeypatch, connections, conf):
    """Stands in for cloudflared's local status address (/ready and /config)."""
    answers = {"/ready": {"status": 200, "readyConnections": connections},
               "/config": {"version": 3, "config": conf} if conf is not None else None}
    monkeypatch.setattr(cfctl, "metrics", lambda path: answers.get(path))


OURS = {"hostname": "lights.example.com", "service": "http://127.0.0.1:8098", "originRequest": {}}
FPP_UI = {"hostname": "fpp.example.com", "service": "http://localhost:80"}


# cfctl: reading the tunnel's state

def test_only_the_button_page_counts_as_ours():
    assert cfctl.is_ours("http://127.0.0.1:8098", 8098) and cfctl.is_ours("http://localhost:8098/", 8098)
    assert not cfctl.is_ours("http://127.0.0.1:80", 8098)
    assert not cfctl.is_ours("http://192.168.1.50:8098", 8098)       # another machine
    assert not cfctl.is_ours("http://127.0.0.1:80980", 8098)


def test_routes_finds_our_address_and_flags_everything_else():
    url, others = cfctl.routes({"ingress": [FPP_UI, OURS, {"service": "http_status:404"}]}, 8098)
    assert url == "https://lights.example.com/"
    assert others == [{"hostname": "fpp.example.com", "path": "", "service": "http://localhost:80"}]
    url, others = cfctl.routes({"ingress": [dict(OURS, path="/admin")]}, 8098)   # only part of the page
    assert url is None and others == []                                         # not public, nothing else published


def test_a_second_name_for_the_button_page_is_no_problem():
    second = dict(OURS, hostname="buttons2.example.com")
    url, others, also = cfctl.scan(config(OURS, second, dict(OURS, hostname="x.example.com", path="/rb")), 8098)
    assert url == "https://lights.example.com/" and others == []
    assert also == ["buttons2.example.com", "x.example.com /rb"]
    url, others, also = cfctl.scan(config(second, FPP_UI), 8098)                 # still: anything else is flagged
    assert url == "https://buttons2.example.com/" and others[0]["service"] == "http://localhost:80"


def test_live_reads_cloudflareds_local_status(monkeypatch):
    tunnel(monkeypatch, 4, config(OURS))
    connections, conf = cfctl.live()
    assert connections == 4 and conf["ingress"][0]["hostname"] == "lights.example.com"
    monkeypatch.setattr(cfctl, "metrics", lambda path: None)              # not running
    assert cfctl.live() == (0, None)


def test_a_route_to_another_device_on_the_home_network_is_not_the_button_page():
    url, others = cfctl.published(config(OURS, {"hostname": "nas.example.com", "service": "http://192.168.1.20:5000"}), 8098)
    assert url == "https://lights.example.com/" and others[0]["service"] == "http://192.168.1.20:5000"


def test_decode_token():
    assert cfctl.decode_token(TOKEN)["t"] == TUNNEL
    assert cfctl.decode_token(TOKEN.replace("+", "-").replace("/", "_").rstrip("=")) is not None
    assert cfctl.decode_token("eyJub3QiOiJhIHRva2VuIn0") is None


@pytest.fixture
def cf(fpp, tmp_path):
    """Adds a fake cloudflared, systemd-run and apt-get to the fake FPP."""
    bin_ = tmp_path / "bin"
    calls = fpp.calls
    (bin_ / "cloudflared").write_text(f'#!/bin/bash\necho "cloudflared $*" >> "{calls}"\n'
                                      'echo "cloudflared version 2026.12.0 (built 2026-12-01)"\n')
    for name in ("systemd-run", "apt-get"):
        (bin_ / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{calls}"\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    (tmp_path / "os-release").write_text('ID=debian\nVERSION_CODENAME=trixie\nPRETTY_NAME="Debian 13"\n')
    fpp.env["REMOTE_BUTTONS_OS_RELEASE"] = str(tmp_path / "os-release")
    fpp.env["REMOTE_BUTTONS_CLOUDFLARED"] = str(bin_ / "cloudflared")
    fpp.cf_dir = fpp.data / "cloudflare"
    fpp.cf_dir.mkdir(parents=True)

    def conf(**kv):
        (fpp.media / "config/plugin.fpp-remote-buttons").write_text(
            "".join(f'{k} = "{v}"\n' for k, v in kv.items()))
    fpp.conf = conf
    fpp.token = lambda: (fpp.cf_dir / "token.env").write_text(f"TUNNEL_TOKEN={TOKEN}\n")
    fpp.calls_of = lambda prefix: [c for c in fpp.systemctl() if c.startswith(prefix)]
    fpp.log = lambda: (fpp.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    return fpp


def test_status_never_returns_the_token(cf, monkeypatch):
    cf.token()
    monkeypatch.setenv("REMOTE_BUTTONS_CLOUDFLARED", cf.env["REMOTE_BUTTONS_CLOUDFLARED"])
    monkeypatch.setattr(cfctl, "job_active", lambda name: name == UNIT)
    tunnel(monkeypatch, 1, config(OURS, FPP_UI))
    s = cfctl.status(cf.data, 8098)
    assert s["token"] == {"saved": True, "tunnel": TUNNEL} and TOKEN not in json.dumps(s)
    assert s["on"] and s["url"] == "https://lights.example.com/" and s["version"] == "2026.12.0"
    assert s["others"][0]["service"] == "http://localhost:80"


def test_cloudflared_version_is_asked_once_until_the_program_changes(cf, monkeypatch):
    exe = Path(cf.env["REMOTE_BUTTONS_CLOUDFLARED"])
    monkeypatch.setenv("REMOTE_BUTTONS_CLOUDFLARED", str(exe))
    cache = cf.cf_dir / "version.json"
    asked = lambda: Path(cf.calls).read_text().count("cloudflared --version") if Path(cf.calls).exists() else 0
    assert cfctl.version(cache) == "2026.12.0" and asked() == 1
    assert cfctl.version(cache) == "2026.12.0" and asked() == 1        # kept
    exe.write_text(exe.read_text().replace("2026.12.0", "2027.1.0") + "\n")   # an update replaces the program
    assert cfctl.version(cache) == "2027.1.0" and asked() == 2


def test_status_connected_without_a_route_is_not_public(cf, monkeypatch):
    cf.token()
    monkeypatch.setenv("REMOTE_BUTTONS_CLOUDFLARED", cf.env["REMOTE_BUTTONS_CLOUDFLARED"])
    monkeypatch.setattr(cfctl, "job_active", lambda name: name == UNIT)
    tunnel(monkeypatch, 1, None)
    s = cfctl.status(cf.data, 8098)
    assert s["connections"] == 1 and not s["on"] and s["url"] is None


def test_status_not_installed(cf, monkeypatch, tmp_path):
    monkeypatch.setenv("REMOTE_BUTTONS_CLOUDFLARED", str(tmp_path / "nothing"))
    s = cfctl.status(cf.data, 8098)
    assert not s["installed"] and not s["on"] and s["token"]["saved"] is False


# apply.sh as root

def test_install_only_when_asked(cf, tmp_path):
    (tmp_path / "bin/cloudflared").rename(tmp_path / "cloudflared-hidden")   # not installed
    cf.conf(RemoteButtonsEnabled="0")
    cf.run("apply.sh")
    assert cf.calls_of("systemd-run") == []
    cf.conf(RemoteButtonsEnabled="0", RemoteButtonsCloudflareInstall="1")
    cf.run("apply.sh")
    run = cf.calls_of("systemd-run")
    assert len(run) == 1 and "--unit=fpp-remote-buttons-cf-install" in run[0]
    assert "scripts/cloudflared-install.sh" in run[0]
    assert "installing cloudflared from pkg.cloudflare.com" in cf.log()


def test_install_refused_on_other_systems(cf, tmp_path):
    (tmp_path / "bin/cloudflared").rename(tmp_path / "cloudflared-hidden")
    (tmp_path / "os-release").write_text('ID=ubuntu\nVERSION_CODENAME=noble\nPRETTY_NAME="Ubuntu 24.04"\n')
    cf.conf(RemoteButtonsCloudflareInstall="1")
    cf.run("apply.sh")
    assert cf.calls_of("systemd-run") == [] and "Ubuntu 24.04" in (cf.cf_dir / "install.out").read_text()


def test_tunnel_starts_only_with_a_token_and_remote_buttons_on(cf):
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    assert f"systemctl restart {UNIT}" not in cf.systemctl()           # no token yet
    cf.token()
    cf.run("apply.sh")
    assert f"systemctl enable {UNIT}" in cf.systemctl() and f"systemctl restart {UNIT}" in cf.systemctl()
    assert "Cloudflare tunnel on" in cf.log()


def test_tunnel_restarts_only_for_a_new_token(cf):
    cf.token()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    cf.active.touch()                                                   # now running
    cf.run("apply.sh")
    assert cf.systemctl().count(f"systemctl restart {UNIT}") == 1
    other = base64.b64encode(json.dumps({"a": "x", "t": TUNNEL.replace("6", "7"), "s": "y"}).encode()).decode()
    (cf.cf_dir / "token.env").write_text(f"TUNNEL_TOKEN={other}\n")
    cf.run("apply.sh")
    assert cf.systemctl().count(f"systemctl restart {UNIT}") == 2


@pytest.mark.parametrize("why, settings, tripped", [
    ("turned off", {"RemoteButtonsCloudflare": "0", "RemoteButtonsEnabled": "1"}, False),
    ("Remote Buttons off", {"RemoteButtonsCloudflare": "1", "RemoteButtonsEnabled": "0"}, False),
    ("safety switch", {"RemoteButtonsCloudflare": "1", "RemoteButtonsEnabled": "1"}, True),
])
def test_tunnel_stops(cf, why, settings, tripped):
    cf.token()
    cf.active.touch()
    cf.conf(**settings)
    (cf.data / "breaker.json").write_text(json.dumps({"tripped": tripped}))
    cf.run("apply.sh")
    assert f"systemctl disable --now {UNIT}" in cf.systemctl(), why
    if tripped:
        assert "Cloudflare tunnel off by the safety switch" in cf.log()


# Review item 3: private network routes (WARP) can't be seen from the player since cloudflared
# 2023.9, so the tunnel runs blocked from the home network instead.

BLOCK = "IPAddressDeny=10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16 100.64.0.0/10 fc00::/7 fe80::/10"


def block_file(cf):
    return cf.units / f"{UNIT}.d" / "home-network-block.conf"


def test_the_tunnel_is_blocked_from_the_home_network(cf, tmp_path):
    stub = Path(cf.env["REMOTE_BUTTONS_RESOLVED_STUB"])
    stub.write_text("nameserver 127.0.0.53\n")
    cf.token()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    text = block_file(cf).read_text()
    assert BLOCK in text and f"BindReadOnlyPaths={stub}:/etc/resolv.conf" in text   # name lookups through systemd-resolved
    calls = cf.systemctl()
    assert calls.index("systemctl daemon-reload") < calls.index(f"systemctl restart {UNIT}")
    assert "Cloudflare tunnel: blocked from the home network" in cf.log()


def test_a_running_tunnel_restarts_to_get_the_block(cf):
    """An update that adds the block, to a tunnel already running with the same token."""
    cf.token()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    cf.active.touch()
    assert cf.systemctl().count(f"systemctl restart {UNIT}") == 1 and not block_file(cf).exists()
    Path(cf.env["REMOTE_BUTTONS_RESOLVED_STUB"]).write_text("nameserver 127.0.0.53\n")
    cf.run("apply.sh")
    assert cf.systemctl().count(f"systemctl restart {UNIT}") == 2 and block_file(cf).exists()
    cf.run("apply.sh")                                                  # unchanged: no restart
    assert cf.systemctl().count(f"systemctl restart {UNIT}") == 2


def test_without_systemd_resolved_there_is_no_block(cf):
    """The router's own DNS would be blocked too, and the tunnel couldn't find Cloudflare."""
    block_file(cf).parent.mkdir(parents=True)
    block_file(cf).write_text("left from before\n")
    cf.token()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    assert not block_file(cf).exists() and f"systemctl restart {UNIT}" in cf.systemctl()
    assert "not blocked from the home network (systemd-resolved isn't running)" in cf.log()


def test_status_says_whether_the_tunnel_is_blocked(cf, monkeypatch):
    monkeypatch.setenv("REMOTE_BUTTONS_UNITDIR", str(cf.units))
    assert cfctl.status(cf.data, 8098)["home_blocked"] is False
    block_file(cf).parent.mkdir(parents=True)
    block_file(cf).write_text(BLOCK + "\n")
    assert cfctl.status(cf.data, 8098)["home_blocked"] is True


def test_uninstall_removes_the_block(cf):
    block_file(cf).parent.mkdir(parents=True)
    block_file(cf).write_text(BLOCK + "\n")
    assert cf.run("fpp_uninstall.sh").returncode == 0
    assert not block_file(cf).parent.exists()


def test_tunnel_changes_dont_restart_the_button_page(cf):
    cf.token()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    cf.active.touch()
    before = cf.systemctl().count("systemctl restart fpp-remote-buttons.service")
    cf.conf(RemoteButtonsCloudflare="0", RemoteButtonsEnabled="1")
    cf.run("apply.sh")
    assert cf.systemctl().count("systemctl restart fpp-remote-buttons.service") == before


# Uninstall

def test_uninstall_removes_cloudflared_it_installed(cf):
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    assert cf.run("fpp_uninstall.sh").returncode == 0
    assert "apt-get -o DPkg::Lock::Timeout=60 purge -y -qq cloudflared" in cf.calls_of("apt-get")
    assert f"systemctl disable --now {UNIT}" in cf.systemctl()
    assert not cf.data.exists()                                         # the token went with it


@pytest.mark.parametrize("left", [False, True])
def test_uninstall_says_if_a_program_couldnt_be_removed(cf, tmp_path, left):
    # dpkg's answer after the purge, not apt-get's exit code.
    (tmp_path / "bin/dpkg-query").write_text("#!/bin/bash\n" + (
        'echo -n "install ok installed"\n' if left else 'echo -n "deinstall ok config-files"\n'))
    (tmp_path / "bin/dpkg-query").chmod(0o755)
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    out = cf.run("fpp_uninstall.sh")
    assert out.returncode == 0
    said = "Couldn't remove cloudflared. Remove it yourself (apt purge cloudflared, as root)."
    assert (said in out.stdout) is left                  # shown in Plugin Manager's uninstall output


def test_uninstall_leaves_the_owners_cloudflared_alone(cf):
    cf.token()
    assert cf.run("fpp_uninstall.sh").returncode == 0
    assert cf.calls_of("apt-get") == [] and not cf.data.exists()


def test_reinstall_removes_cloudflared_but_keeps_the_token(cf):
    """FPP plugin guidelines 2.12: a Reinstall keeps only the plugin's settings and data folder.
    "Turn back on" reinstalls cloudflared and reconnects with the kept token."""
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    assert cf.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1").returncode == 0
    assert cf.calls_of("apt-get") == ["apt-get -o DPkg::Lock::Timeout=60 purge -y -qq cloudflared"]
    assert (cf.cf_dir / "token.env").exists() and (cf.cf_dir / "removed-by-reinstall").exists()
    assert not (cf.cf_dir / "installed-by-plugin").exists()           # goes with the package (item 11)
    assert (cf.data / "restore-pending").exists()


def test_turn_back_on_reinstalls_cloudflared_only_for_the_chosen_way_in(cf, tmp_path):
    (tmp_path / "bin/cloudflared").rename(tmp_path / "cloudflared-hidden")   # removed by the Reinstall
    cf.token()
    (cf.cf_dir / "removed-by-reinstall").touch()
    installs = lambda: [c for c in cf.calls_of("systemd-run") if "--unit=fpp-remote-buttons-cf-install" in c]
    cf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")      # another way in: not needed
    cf.run("apply.sh")
    assert installs() == []
    cf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")       # chosen (now or later): it comes back
    cf.run("apply.sh")
    assert len(installs()) == 1


def test_reinstall_leaves_the_owners_cloudflared_alone(cf):
    cf.token()
    assert cf.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1").returncode == 0
    assert cf.calls_of("apt-get") == [] and (cf.cf_dir / "token.env").exists()


def test_a_tunnel_that_wont_stop_is_reported_and_tried_again(cf, tmp_path):
    # The plugin-list review (FalconChristmas/fpp-data#335), item 1.
    cf.token()
    cf.active.touch()
    Path(f"{cf.active}.stop-fails").touch()
    Path(f"{cf.active}.stopped.fpp-remote-buttons-apply-retry.timer").touch()   # no retry on its way yet
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    (cf.data / "breaker.json").write_text(json.dumps({"tripped": True}))
    cf.run("apply.sh")
    assert "didn't stop" in (cf.cf_dir / "stop.err").read_text()
    assert any("--unit=fpp-remote-buttons-apply-retry" in c for c in cf.calls_of("systemd-run"))
    Path(f"{cf.active}.stop-fails").unlink()
    cf.run("apply.sh")
    assert not (cf.cf_dir / "stop.err").exists() and "Cloudflare tunnel off by the safety switch" in cf.log()


def test_a_retry_already_on_its_way_isnt_asked_for_again(cf, tmp_path):
    cf.token()
    cf.active.touch()                                    # every unit runs, the retry timer included
    Path(f"{cf.active}.stop-fails").touch()
    cf.conf(RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    (cf.data / "breaker.json").write_text(json.dumps({"tripped": True}))
    cf.run("apply.sh")
    assert not any("--unit=fpp-remote-buttons-apply-retry" in c for c in cf.calls_of("systemd-run"))
    assert "couldn't schedule a retry" not in cf.log()


def test_uninstall_leaves_cloudflared_that_has_a_service_of_its_own(cf, tmp_path):
    # The plugin-list review (FalconChristmas/fpp-data#335), item 11.
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    real = (tmp_path / "bin/systemctl").read_text()
    (tmp_path / "bin/systemctl").write_text(real.replace(
        'echo "systemctl $*" >>', 'if [ "$1" = list-unit-files ]; then echo "cloudflared.service enabled"; exit 0; fi\necho "systemctl $*" >>', 1))
    r = cf.run("fpp_uninstall.sh")
    assert "Left cloudflared installed, because a cloudflared service of its own is set up" in r.stdout
    assert "apt-get -o DPkg::Lock::Timeout=60 purge -y -qq cloudflared" not in cf.calls_of("apt-get")


def test_the_tunnel_has_its_own_settings_file():
    unit = (Path(__file__).parents[1] / "systemd/fpp-remote-buttons-cloudflared.service.in").read_text()
    assert "--config /run/fpp-remote-buttons-cloudflared.yml" in unit
    assert "BindReadOnlyPaths=@PLUGINDIR@/cloudflare/cloudflared.yml:" in unit
    assert (Path(__file__).parents[1] / "cloudflare/cloudflared.yml").read_text().strip().endswith("no-autoupdate: true")


# The plugin-list review (FalconChristmas/fpp-data#335), items 3 and 4: the routes are watched all the
# time, from cloudflared's own status, however long the tunnel has been up.

def _breaker(tmp_path):
    from remote_buttons.breaker import Breaker
    sent = []
    b = Breaker(tmp_path, lambda: {}, alert=lambda title, message, *a: sent.append(title))
    b.port = 8098
    return b, sent


def test_watchdog_stops_a_tunnel_that_publishes_fpp(tmp_path, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.INFO)
    b, sent = _breaker(tmp_path)
    tunnel(monkeypatch, 4, config(OURS))
    assert b.check_tunnel() is None and not b.state().get("tripped")
    assert "Cloudflare tunnel connected (4 connections), button page at https://lights.example.com/" in caplog.text
    tunnel(monkeypatch, 4, config(OURS, FPP_UI))                   # someone adds FPP in Cloudflare
    assert b.check_tunnel() == "tripped"
    st = b.state()
    assert st["tripped"] and st["until"] is None and "fpp.example.com" in st["reason"]
    assert sent == ["Cloudflare tunnel stopped"]
    assert b.check_tunnel() is None and sent == ["Cloudflare tunnel stopped"]     # once




def test_watchdog_is_quiet_when_there_is_no_tunnel(tmp_path, monkeypatch, caplog):
    b, sent = _breaker(tmp_path)
    monkeypatch.setattr(cfctl, "metrics", lambda path: None)
    assert b.check_tunnel() is None and caplog.text == "" and not b.state()


def test_the_tunnel_logs_only_warnings_to_the_journal():
    unit = (Path(__file__).parents[1] / "systemd/fpp-remote-buttons-cloudflared.service.in").read_text()
    assert "--metrics 127.0.0.1:20249" in unit and "--loglevel warn" in unit
    assert "tunnel.log" not in unit and "StandardError=journal" in unit


def test_a_real_cloudflared_on_this_machine_is_never_seen(cf, tmp_path):
    # Review item 28: a machine with cloudflared installed must not change the results.
    real = tmp_path / "realbin"
    real.mkdir()
    (real / "cloudflared").write_text("#!/bin/sh\necho REAL\n")
    (real / "cloudflared").chmod(0o755)
    import test_scripts
    saved = list(test_scripts._system_path)
    try:
        test_scripts._system_path.clear()
        import os
        os.environ["PATH"] = f"{real}:{os.environ['PATH']}"
        path = test_scripts.system_path()
    finally:
        os.environ["PATH"] = os.environ["PATH"].split(":", 1)[1]
        test_scripts._system_path[:] = saved
    assert str(real) not in path.split(":") and not any((Path(d) / "cloudflared").exists() for d in path.split(":")[:1])


def test_uninstall_ignores_the_packages_own_marker_folder(cf, tmp_path):
    # Found on a BeagleBone Black: the cloudflared package makes /usr/local/etc/cloudflared holding only
    # an empty .installedFromPackageManager. That isn't the owner's settings: remove cloudflared, and
    # the folder and the dangling /usr/local/bin link the package left.
    etc, local = tmp_path / "etc-cloudflared", tmp_path / "local-etc-cloudflared"
    local.mkdir()
    (local / ".installedFromPackageManager").write_text("")
    link = tmp_path / "local-bin-cloudflared"
    link.symlink_to(tmp_path / "gone")
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    env = {"REMOTE_BUTTONS_CF_ETC": f"{etc} {local}", "REMOTE_BUTTONS_CF_LINK": str(link)}
    assert cf.run("fpp_uninstall.sh", **env).returncode == 0
    assert "apt-get -o DPkg::Lock::Timeout=60 purge -y -qq cloudflared" in cf.calls_of("apt-get")
    assert not local.exists() and not link.is_symlink()


def test_uninstall_keeps_cloudflared_with_the_owners_settings(cf, tmp_path):
    local = tmp_path / "local-etc-cloudflared"
    local.mkdir()
    (local / ".installedFromPackageManager").write_text("")
    (local / "config.yml").write_text("tunnel: theirs\n")
    cf.token()
    (cf.cf_dir / "installed-by-plugin").touch()
    r = cf.run("fpp_uninstall.sh", REMOTE_BUTTONS_CF_ETC=str(local))
    assert cf.calls_of("apt-get") == [] and "Left cloudflared installed" in r.stdout
    assert (local / "config.yml").exists()


def test_closing_the_home_network_restarts_the_page(cf):
    cf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare")
    cf.run("apply.sh")
    cf.active.touch()
    before = cf.systemctl().count("systemctl restart fpp-remote-buttons.service")
    cf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="cloudflare", RemoteButtonsHomeNetwork="closed")
    cf.run("apply.sh")
    assert cf.systemctl().count("systemctl restart fpp-remote-buttons.service") == before + 1
    assert "closed to the home network" in cf.log()
    cf.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="home", RemoteButtonsHomeNetwork="closed")
    cf.run("apply.sh")                                   # no tunnel: the setting doesn't apply, open again
    assert cf.systemctl().count("systemctl restart fpp-remote-buttons.service") == before + 2


# cloudflared's warnings go to the plugin's log (and so FPP's Support Zip)

class FakeJournal:
    def __init__(self):
        self.entries, self.asked = [], []

    def add(self, msg, priority=4):
        self.entries.append({"__CURSOR": f"c{len(self.entries)}", "MESSAGE": msg, "PRIORITY": str(priority)})

    def run(self, args, **kw):
        self.asked.append(args)
        if "--after-cursor" in args:
            n = int(args[args.index("--after-cursor") + 1][1:]) + 1
            rows = self.entries[n:]
        elif "--since" in args:
            rows = self.entries
        else:
            rows = self.entries[-1:]
        return type("R", (), {"stdout": "".join(json.dumps(r) + "\n" for r in rows), "returncode": 0})


def test_new_warnings_are_read_once_from_where_the_last_read_stopped(tmp_path, monkeypatch):
    j = FakeJournal()
    monkeypatch.setattr(cfctl.subprocess, "run", j.run)
    j.add("old warning from before")
    assert cfctl.new_warnings(tmp_path) == []                    # the first look only notes the place
    j.add("Connection terminated", 3)
    j.add("Registered tunnel connection", 6)                     # info: not copied
    j.add("Retrying connection in up to 2s", 4)
    assert cfctl.new_warnings(tmp_path) == ["Connection terminated", "Retrying connection in up to 2s"]
    assert cfctl.new_warnings(tmp_path) == []                    # nothing twice
    for i in range(30):
        j.add(f"failure {i}", 3)
    got = cfctl.new_warnings(tmp_path)
    assert len(got) == 21 and got[0] == "failure 0" and got[-1].startswith("(and 10 more; see: journalctl")


def test_an_empty_journal_notes_the_time_so_the_first_warnings_are_kept(tmp_path, monkeypatch):
    j = FakeJournal()                                            # after a boot: nothing logged yet
    monkeypatch.setattr(cfctl.subprocess, "run", j.run)
    assert cfctl.new_warnings(tmp_path) == []
    assert (tmp_path / "cloudflare/journal.cursor").read_text().startswith("since:")
    j.add("Connection terminated", 3)
    assert cfctl.new_warnings(tmp_path) == ["Connection terminated"]
    assert "--since" in j.asked[-1]
    assert cfctl.new_warnings(tmp_path) == [] and "--after-cursor" in j.asked[-1]


def test_the_safety_switch_copies_them_to_the_log(tmp_path, caplog):
    from remote_buttons.breaker import Breaker
    b = Breaker(tmp_path, lambda: {})
    b.copy_tunnel_warnings(new=lambda d: ["should not be asked"])  # the tunnel check is off: nothing
    assert "cloudflared:" not in caplog.text
    b.port = 8098
    with caplog.at_level("WARNING"):
        b.copy_tunnel_warnings(new=lambda d: ["Connection terminated"])
    assert "cloudflared: Connection terminated" in caplog.text


def test_the_tunnel_is_stopped_once_fpp_is_down_but_not_while_it_starts(cf):
    cf.token()
    cf.active.touch()                                    # the tunnel (and everything) is running
    cf.conf(RemoteButtonsAccess="cloudflare", RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    Path(f"{cf.active}.fppd-activating").touch()          # still starting: left alone
    cf.run("apply.sh")
    assert f"systemctl stop {UNIT}" not in cf.systemctl()
    Path(f"{cf.active}.fppd-activating").unlink()
    Path(f"{cf.active}.fppd-down").touch()                # down for good: stopped, if systemd didn't
    cf.run("apply.sh")
    assert f"systemctl stop {UNIT}" in cf.systemctl()
    assert "Cloudflare tunnel stopped while FPP is stopped" in cf.log()
