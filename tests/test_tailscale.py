"""Tailscale for the Remote access tab: tsctl (reads, as fpp) and apply.sh / uninstall (root).
A fake `tailscale` on PATH answers from JSON files; nothing here can reach a real Tailscale."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]
from remote_buttons import tsctl  # noqa: E402
from test_scripts import fpp  # noqa: E402,F401  (the fake FPP fixture)

DNS = "fpp-dev.tailabc.ts.net"
RUNNING = {"BackendState": "Running", "Version": "1.106.6", "AuthURL": "",
           "Self": {"DNSName": DNS + ".", "HostName": "fpp-dev"}, "CurrentTailnet": {"Name": "owner@example.com"}}
OURS_443 = {"TCP": {"443": {"HTTPS": True}},
            "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8098"}}}},
            "AllowFunnel": {f"{DNS}:443": True}}
THEIRS_443 = {"TCP": {"443": {"HTTPS": True}},
              "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}}


FAKE_TAILSCALE = '''
import json, subprocess, sys
from pathlib import Path
fake, args = Path("{fake}"), sys.argv[1:]
with open("{calls}", "a") as f:
    f.write("tailscale " + " ".join(args) + "\\n")
if args[:2] == ["status", "--json"]:
    # A test can change something while apply.sh runs: on-status runs once, at the first look.
    hook = fake / "on-status"
    if hook.exists():
        hook.rename(fake / "on-status.ran")
        subprocess.run(["bash", str(fake / "on-status.ran")])
    print((fake / "status.json").read_text())
elif args[:2] == ["serve", "status"]:
    print((fake / "serve.json").read_text())
elif args[:1] in (["down"], ["up"]) and (fake / "status.json").exists():
    # "down" disconnects, keeping the sign-in; "up" connects again a player that was signed in.
    status = json.loads((fake / "status.json").read_text())
    if args[0] == "down" and status.get("BackendState") == "Running":
        status["BackendState"] = "Stopped"
    elif args[0] == "up" and status.get("BackendState") == "Stopped":
        status["BackendState"] = "Running"
    (fake / "status.json").write_text(json.dumps(status))
elif args[:1] == ["funnel"] and args[-1:] == ["off"]:
    if (fake / "funnel-off-fails").exists():
        sys.exit(1)
    port = args[1].split("=", 1)[1]
    serve = json.loads((fake / "serve.json").read_text())
    serve.get("TCP", {{}}).pop(port, None)
    serve["Web"] = {{k: v for k, v in serve.get("Web", {{}}).items() if not k.endswith(":" + port)}}
    (fake / "serve.json").write_text(json.dumps(serve))
'''


@pytest.fixture
def ts(fpp, tmp_path):
    """Adds a fake tailscale, systemd-run and apt-get to the fake FPP."""
    fake = tmp_path / "ts"
    fake.mkdir()
    bin_ = tmp_path / "bin"
    calls = fpp.calls
    (bin_ / "tailscale").write_text(f'#!{sys.executable}\n' + FAKE_TAILSCALE.format(calls=calls, fake=fake))
    # The button page answers apply.sh's check on its port (8098 unless page-port says otherwise).
    (bin_ / "curl").write_text(f'''#!/bin/bash
echo "curl $*" >> "{calls}"
port="$(cat "{fake}/page-port" 2>/dev/null || echo 8098)"
for a in "$@"; do
  [ "$a" = "http://127.0.0.1:$port/rb-owner/alive" ] && echo ok
done
exit 0
''')
    (bin_ / "sleep").write_text("#!/bin/bash\nexit 0\n")        # apply.sh's waits: none in tests
    # iptables/ip6tables: only the jump from mangle INPUT is tracked (a file per family).
    for ipt in ("iptables", "ip6tables"):
        (bin_ / ipt).write_text(f'''#!/bin/bash
echo "{ipt} $*" >> "{calls}"
on="{fake}/{ipt}-on"
case " $* " in
  *" -C INPUT "*) [ -f "$on" ] ;;
  *" -I INPUT "*) touch "$on" ;;
  *" -D INPUT "*) [ -f "$on" ] && rm -f "$on" ;;
  *) exit 0 ;;
esac
''')
    for name in ("systemd-run", "apt-get"):
        (bin_ / name).write_text(f'#!/bin/bash\necho "{name} $*" >> "{calls}"\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    (tmp_path / "os-release").write_text('ID=debian\nVERSION_CODENAME=trixie\nPRETTY_NAME="Debian 13"\n')
    fpp.env["REMOTE_BUTTONS_OS_RELEASE"] = str(tmp_path / "os-release")
    fpp.env["REMOTE_BUTTONS_TAILSCALE"] = str(bin_ / "tailscale")

    def state(status=None, serve=None):
        (fake / "status.json").write_text(json.dumps(status or {"BackendState": "NeedsLogin"}))
        (fake / "serve.json").write_text(json.dumps(serve or {}))
    state()
    fpp.state = state
    fpp.fake = fake
    fpp.ts_dir = fpp.data / "tailscale"
    fpp.data.mkdir(parents=True)

    def conf(**kv):
        (fpp.media / "config/plugin.fpp-remote-buttons").write_text(
            "".join(f'{k} = "{v}"\n' for k, v in kv.items()))
    fpp.conf = conf

    def calls_of(prefix):
        return [c for c in fpp.systemctl() if c.startswith(prefix)]
    fpp.calls_of = calls_of
    return fpp


# tsctl: reading Tailscale's state

def test_ours_is_only_the_entry_for_the_button_page():
    assert tsctl.ours(OURS_443, 8098) == [443]
    assert tsctl.ours(THEIRS_443, 8098) == []
    assert tsctl.ours(OURS_443, 8099) == []


def test_funnel_port_avoids_the_owners_own_entries():
    assert tsctl.funnel_port({}, 8098) == 443
    assert tsctl.funnel_port(THEIRS_443, 8098) == 8443
    assert tsctl.funnel_port(OURS_443, 8098) == 443
    full = {"TCP": {"443": {}, "8443": {}, "10000": {}}}
    assert tsctl.funnel_port(full, 8098) is None


def run_status(ts, tmp_path, port=8098):
    os.environ["REMOTE_BUTTONS_TAILSCALE"] = ts.env["REMOTE_BUTTONS_TAILSCALE"]
    try:
        return tsctl.status(ts.data, port)
    finally:
        del os.environ["REMOTE_BUTTONS_TAILSCALE"]


def test_status_not_installed(monkeypatch, tmp_path):
    monkeypatch.setattr(tsctl, "tailscale_bin", lambda: None)
    s = tsctl.status(tmp_path, 8098)
    assert s["installed"] is False and s["funnel"]["on"] is False


def test_status_needs_login_shows_the_link(ts, tmp_path):
    ts.state({"BackendState": "NeedsLogin", "AuthURL": "https://login.tailscale.com/a/abc123"})
    s = run_status(ts, tmp_path)
    assert s["installed"] and s["state"] == "NeedsLogin" and s["auth_url"] == "https://login.tailscale.com/a/abc123"


def test_status_funnel_on(ts, tmp_path):
    ts.state(RUNNING, OURS_443)
    s = run_status(ts, tmp_path)
    assert s["state"] == "Running" and s["dns_name"] == DNS and s["tailnet"] == "owner@example.com"
    assert s["funnel"]["on"] and s["funnel"]["url"] == f"https://{DNS}/"


def test_status_funnel_on_another_port(ts, tmp_path):
    serve = {"TCP": {"8443": {}}, "Web": {f"{DNS}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8098"}}}},
             "AllowFunnel": {f"{DNS}:8443": True}}
    ts.state(RUNNING, serve)
    assert run_status(ts, tmp_path)["funnel"]["url"] == f"https://{DNS}:8443/"


def test_status_served_only_inside_the_tailnet_is_not_public(ts, tmp_path):
    serve = dict(OURS_443, AllowFunnel={})
    ts.state(RUNNING, serve)
    assert run_status(ts, tmp_path)["funnel"]["on"] is False


# apply.sh as root

def test_install_only_when_asked(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")     # not installed
    ts.conf(RemoteButtonsEnabled="0")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []
    ts.conf(RemoteButtonsEnabled="0", RemoteButtonsTailscaleInstall="1")
    ts.run("apply.sh")
    run = ts.calls_of("systemd-run")
    assert len(run) == 1 and "--unit=fpp-remote-buttons-ts-install" in run[0]
    assert "scripts/tailscale-install.sh trixie" in run[0]
    assert "installing Tailscale from pkgs.tailscale.com" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()


def test_install_refused_on_other_systems(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")
    (tmp_path / "os-release").write_text('ID=ubuntu\nVERSION_CODENAME=noble\nPRETTY_NAME="Ubuntu 24.04"\n')
    ts.conf(RemoteButtonsTailscaleInstall="1")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []
    assert "Ubuntu 24.04" in (ts.ts_dir / "install.out").read_text()


def test_installed_already_is_left_alone(ts):
    ts.conf(RemoteButtonsTailscaleInstall="1")
    ts.state(RUNNING)
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == [] and ts.calls_of("apt-get") == []


def test_connect_once_per_click_and_only_when_needed(ts):
    ts.state({"BackendState": "NeedsLogin"})
    ts.conf(RemoteButtonsTailscaleConnect="1001")
    ts.run("apply.sh")
    ts.run("apply.sh")                                          # same click: nothing new
    run = ts.calls_of("systemd-run")
    assert len(run) == 1 and "--unit=fpp-remote-buttons-ts-up" in run[0] and run[0].endswith("tailscale up")
    ts.state(RUNNING)
    ts.conf(RemoteButtonsTailscaleConnect="1002")               # already connected: nothing
    ts.run("apply.sh")
    assert len(ts.calls_of("systemd-run")) == 1


def test_connect_ignores_odd_values(ts):
    ts.conf(RemoteButtonsTailscaleConnect="1; rm -rf /")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []


def test_funnel_on_uses_a_free_port(ts):
    ts.state(RUNNING, THEIRS_443)
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsPort="8098", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    run = ts.calls_of("systemd-run")
    assert len(run) == 1 and "--unit=fpp-remote-buttons-ts-funnel" in run[0]
    assert run[0].endswith("tailscale funnel --bg --https=8443 http://127.0.0.1:8098")
    assert (ts.ts_dir / "funnel.port").read_text().strip() == "8443"


def test_funnel_on_when_already_on_does_nothing(ts):
    ts.state(RUNNING, OURS_443)
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []


def test_funnel_waits_until_connected(ts):
    ts.state({"BackendState": "NeedsLogin"})
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []


def test_funnel_comes_on_once_a_just_installed_tailscale_connects(ts):
    # Turn back on reinstalls Tailscale, which runs apply.sh again while it's still connecting:
    # Funnel must not be left off for good.
    ts.state({"BackendState": "Starting"})
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")
    ts.run("apply.sh", REMOTE_BUTTONS_TS_WAIT="0")
    runs = ts.calls_of("systemd-run")
    assert any("--unit=fpp-remote-buttons-apply-retry" in c for c in runs)
    assert not any("--unit=fpp-remote-buttons-ts-funnel" in c for c in runs)
    ts.run("apply.sh", REMOTE_BUTTONS_TS_WAIT="0")                   # still connecting: logged once
    assert (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text().count("Tailscale is still connecting") == 1
    ts.state(RUNNING)                                                # the retry a minute later
    ts.run("apply.sh", REMOTE_BUTTONS_TS_WAIT="0")
    assert any("--unit=fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))
    assert not (ts.ts_dir / "funnel.wait").exists()


def test_funnel_off_removes_only_ours(ts):
    serve = {"TCP": {"443": {}, "8443": {}},
             "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}},
                     f"{DNS}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8098"}}}}}
    ts.state(RUNNING, serve)
    ts.conf(RemoteButtonsFunnel="0")
    ts.run("apply.sh")
    offs = [c for c in ts.calls_of("tailscale") if c.endswith(" off")]
    assert offs == ["tailscale funnel --https=8443 off"]


def test_tailscale_changes_dont_restart_the_button_page(ts):
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsPort="8098")
    ts.run("apply.sh")
    ts.active.touch()                                          # now running
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsPort="8098", RemoteButtonsTailscaleConnect="5")
    ts.run("apply.sh")
    restarts = [c for c in ts.systemctl() if c == "systemctl restart fpp-remote-buttons.service"]
    assert len(restarts) == 1
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsPort="8099")
    ts.run("apply.sh")
    assert len([c for c in ts.systemctl() if c == "systemctl restart fpp-remote-buttons.service"]) == 2


# Uninstall

def test_uninstall_removes_only_our_funnel_and_keeps_their_tailscale(ts):
    serve = {"TCP": {"443": {}, "8443": {}},
             "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}},
                     f"{DNS}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8098"}}}}}
    ts.state(RUNNING, serve)
    ts.conf(RemoteButtonsEnabled="1")
    assert ts.run("fpp_uninstall.sh").returncode == 0
    t = ts.calls_of("tailscale")
    assert "tailscale funnel --https=8443 off" in t and "tailscale funnel --https=443 off" not in t
    assert "tailscale logout" not in t and ts.calls_of("apt-get") == []


def test_uninstall_removes_tailscale_it_installed(ts):
    ts.state(RUNNING, OURS_443)
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    state = ts.ts_dir.parent.parent / "var-lib-tailscale"
    (state / "files").mkdir(parents=True)
    (state / "tailscaled.state").write_text("{}")
    assert ts.run("fpp_uninstall.sh", TS_STATE_DIR=str(state)).returncode == 0
    assert "tailscale logout" in ts.calls_of("tailscale")
    assert ts.calls_of("apt-get") == ["apt-get -o DPkg::Lock::Timeout=60 purge -y -qq tailscale"]
    assert not state.exists()


def test_uninstall_leaves_the_owners_tailscale_state_alone(ts):
    ts.state(RUNNING, OURS_443)
    state = ts.ts_dir.parent.parent / "var-lib-tailscale"
    state.mkdir(parents=True)
    (state / "tailscaled.state").write_text("{}")
    assert ts.run("fpp_uninstall.sh", TS_STATE_DIR=str(state)).returncode == 0
    assert (state / "tailscaled.state").exists() and ts.calls_of("apt-get") == []


def test_reinstall_removes_tailscale_but_keeps_its_identity(ts):
    """FPP plugin guidelines 2.12: a Reinstall keeps only the plugin's settings and data folder."""
    ts.state(RUNNING, OURS_443)
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    state = ts.ts_dir.parent.parent / "var-lib-tailscale"
    state.mkdir(parents=True)
    (state / "tailscaled.state").write_text('{"key": "machine"}')
    assert ts.run("fpp_uninstall.sh", FPP_PLUGIN_REINSTALL="1", TS_STATE_DIR=str(state)).returncode == 0
    assert "tailscale logout" not in ts.calls_of("tailscale")            # same device afterwards
    assert ts.calls_of("apt-get") == ["apt-get -o DPkg::Lock::Timeout=60 purge -y -qq tailscale"] and not state.exists()
    assert (ts.ts_dir / "identity/tailscaled.state").read_text() == '{"key": "machine"}'
    assert (ts.data / "restore-pending").exists()
    # The marker goes with the package, so a Tailscale the owner installs later is never taken for
    # ours; removed-by-reinstall tells "Turn back on" to install it again.
    assert not (ts.ts_dir / "installed-by-plugin").exists() and (ts.ts_dir / "removed-by-reinstall").exists()


def test_after_a_reinstall_tailscale_waits_for_turn_back_on(ts):
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    (ts.data / "restore-pending").touch()
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsTailscaleInstall="1", RemoteButtonsFunnel="1")
    env = {"REMOTE_BUTTONS_TAILSCALE": "/nonexistent"}
    path = ts.env["PATH"]
    (Path(path.split(":")[0]) / "tailscale").unlink()           # removed by the Reinstall
    ts.run("apply.sh", **env)
    assert not ts.calls_of("systemd-run")                       # nothing installed yet
    (ts.data / "restore-pending").unlink()
    ts.run("apply.sh", **env)
    assert any("fpp-remote-buttons-ts-install" in c for c in ts.calls_of("systemd-run"))


def test_backs_up_the_identity_of_a_tailscale_it_installed(ts):
    ts.state(RUNNING, OURS_443)
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    state = ts.ts_dir.parent.parent / "var-lib-tailscale"
    state.mkdir(parents=True)
    (state / "tailscaled.state").write_text("id")
    ts.conf(RemoteButtonsEnabled="1")
    ts.run("apply.sh", TS_STATE_DIR=str(state))
    assert (ts.ts_dir / "identity/tailscaled.state").read_text() == "id"


def test_safety_switch_takes_funnel_off_and_back(ts):
    ts.state(RUNNING, OURS_443)
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    (ts.data / "breaker.json").write_text(json.dumps({"tripped": True, "reason": "flood"}))
    ts.run("apply.sh")
    assert "tailscale funnel --https=443 off" in ts.calls_of("tailscale")
    assert "Funnel off by the safety switch" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    assert 'RemoteButtonsFunnel = "1"' in (ts.media / "config/plugin.fpp-remote-buttons").read_text()   # unchanged
    ts.state(RUNNING, {})                                       # now off
    (ts.data / "breaker.json").write_text(json.dumps({"tripped": False}))
    ts.run("apply.sh")
    assert any("fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))


def test_turning_remote_buttons_off_takes_funnel_off_and_on_puts_it_back(ts):
    ts.state(RUNNING, OURS_443)
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="0")
    ts.run("apply.sh")
    assert "tailscale funnel --https=443 off" in ts.calls_of("tailscale")
    assert "because Remote Buttons is off" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    ts.state(RUNNING, {})
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert any("fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))


# Items from the plugin-list review (FalconChristmas/fpp-data#335)

def test_funnel_never_publishes_anything_but_the_button_page(ts):
    ts.state(RUNNING)
    for port in ("80", "32322", "4200", "9000"):        # FPP's own ports, and one where nothing of ours answers
        ts.conf(RemoteButtonsFunnel="1", RemoteButtonsPort=port, RemoteButtonsEnabled="1")
        ts.run("apply.sh")
        assert ts.calls_of("systemd-run") == [], port
    assert "isn't answering on port 9000" in (ts.ts_dir / "funnel.out").read_text()


def test_funnel_off_that_fails_is_reported_and_tried_again(ts, tmp_path):
    ts.state(RUNNING, OURS_443)
    (tmp_path / "ts/funnel-off-fails").touch()
    ts.conf(RemoteButtonsFunnel="0")
    ts.run("apply.sh")
    assert len([c for c in ts.calls_of("tailscale") if c.endswith(" off")]) == 3
    assert "didn't turn Funnel off" in (ts.ts_dir / "funnel-off.err").read_text()
    assert any("--unit=fpp-remote-buttons-apply-retry" in c for c in ts.calls_of("systemd-run"))
    assert run_status(ts, tmp_path)["funnel"]["off_error"].startswith("Tailscale didn't turn Funnel off")
    (tmp_path / "ts/funnel-off-fails").unlink()                 # works next time: the message goes
    ts.run("apply.sh")
    assert not (ts.ts_dir / "funnel-off.err").exists()


def test_emergency_off_during_a_run_still_takes_effect(ts, tmp_path):
    ts.state(RUNNING, OURS_443)
    ts.conf(RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    # The emergency off arrives while apply.sh is already running, so systemd won't start it again.
    breaker = ts.data / "breaker.json"
    (tmp_path / "ts/on-status").write_text(f"echo '{{\"tripped\": true, \"manual\": true}}' > '{breaker}'\n")
    ts.run("apply.sh")
    assert [c for c in ts.calls_of("tailscale") if c.endswith(" off")] == ["tailscale funnel --https=443 off"]
    log = (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    assert "applying them again" in log and "Tailscale Funnel off by the safety switch" in log


def test_only_the_chosen_way_in_is_turned_on(ts):
    # Item 20: a restored backup asking for Funnel and the Cloudflare tunnel at once gets only the chosen one.
    ts.state(RUNNING, OURS_443)
    ts.conf(RemoteButtonsAccess="cloudflare", RemoteButtonsFunnel="1", RemoteButtonsCloudflare="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert [c for c in ts.calls_of("tailscale") if c.endswith(" off")] == ["tailscale funnel --https=443 off"]
    assert "Tailscale Funnel off because another way in is chosen" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()


def test_while_fpp_is_stopped_the_page_and_funnel_wait_for_it(ts, tmp_path):
    # Item 10: the public page doesn't outlive the show. Units are part of fppd (systemd stops them
    # with it); apply.sh never starts them while FPP is stopped, stops one still running once FPP is
    # down, and turns Funnel off, but leaves the page enabled. (Not while FPP is starting: next test.)
    ts.state(RUNNING, OURS_443)
    ts.active.touch()
    Path(f"{ts.active}.fppd-down").touch()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    calls = ts.systemctl()
    assert "systemctl stop fpp-remote-buttons.service" in calls
    assert "systemctl restart fpp-remote-buttons.service" not in calls
    assert not any(c.startswith("systemctl disable") and "fpp-remote-buttons.service" in c for c in calls)
    assert "Tailscale Funnel off while FPP is stopped" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    Path(f"{ts.active}.fppd-down").unlink()                       # FPP starts: Funnel comes back
    ts.state(RUNNING)
    ts.run("apply.sh")
    assert any("--unit=fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))


def test_while_fpp_is_still_starting_the_page_and_funnel_come_up(ts, tmp_path):
    # Item 10 again: fppd stays "activating" while other plugins' postStart scripts run. The page
    # (started with fppd) wrote page-started, which ran apply.sh: it must not stop the page then.
    ts.state(RUNNING)
    Path(f"{ts.active}.fppd-activating").touch()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    calls = ts.systemctl()
    assert "systemctl stop fpp-remote-buttons.service" not in calls
    assert "systemctl restart fpp-remote-buttons.service" in calls
    assert any("--unit=fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))
    assert any("--unit=fpp-remote-buttons-apply-retry --on-active=30" in c for c in ts.calls_of("systemd-run"))
    assert "while FPP is stopped" not in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()


def test_public_off_removes_only_our_funnel_entry(ts):
    serve = {"TCP": {"443": {}, "8443": {}},
             "Web": {f"{DNS}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}},
                     f"{DNS}:8443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:8098"}}}}}
    ts.state(RUNNING, serve)
    ts.conf(RemoteButtonsPort="8098")
    assert ts.run("public-off.sh").returncode == 0
    assert [c for c in ts.calls_of("tailscale") if c.endswith(" off")] == ["tailscale funnel --https=8443 off"]


def test_units_are_part_of_fppd():
    root = Path(__file__).parents[1] / "systemd"
    for unit in ("fpp-remote-buttons.service.in", "fpp-remote-buttons-cloudflared.service.in"):
        text = (root / unit).read_text()
        assert "PartOf=fppd.service" in text and "WantedBy=fppd.service" in text
        assert "After=network-online.target\n" in text and "fppd.service\n" not in text.split("PartOf=")[0]
    assert "page-started" in (root / "fpp-remote-buttons-apply.path.in").read_text()


# Item 11: a Tailscale something else uses is left alone, even if the plugin installed it

def _ours_installed(ts):
    ts.ts_dir.mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    state = ts.ts_dir.parent.parent / "var-lib-tailscale"
    state.mkdir(parents=True, exist_ok=True)
    (state / "tailscaled.state").write_text("{}")
    return state


def test_uninstall_leaves_tailscale_when_the_tailscale_plugin_is_there(ts):
    state = _ours_installed(ts)
    ts.state(RUNNING, OURS_443)
    (ts.media / "plugins/fpp-tailscale").mkdir(parents=True)
    r = ts.run("fpp_uninstall.sh", TS_STATE_DIR=str(state))
    assert r.returncode == 0 and "Left Tailscale installed, because the Tailscale plugin" in r.stdout
    assert ts.calls_of("apt-get") == [] and "tailscale logout" not in ts.calls_of("tailscale")
    assert (state / "tailscaled.state").exists()
    assert "tailscale funnel --https=443 off" in ts.calls_of("tailscale")      # our own link still goes


def test_uninstall_leaves_tailscale_that_publishes_something_else(ts):
    state = _ours_installed(ts)
    ts.state(RUNNING, dict(THEIRS_443))
    r = ts.run("fpp_uninstall.sh", TS_STATE_DIR=str(state))
    assert "it also publishes something else (port 443)" in r.stdout and ts.calls_of("apt-get") == []


def test_uninstall_leaves_tailscale_when_it_cant_tell(ts, tmp_path):
    state = _ours_installed(ts)
    (tmp_path / "ts/serve.json").write_text("not json")                    # Tailscale says nothing useful
    (tmp_path / "ts/status.json").write_text(json.dumps(RUNNING))
    r = ts.run("fpp_uninstall.sh", TS_STATE_DIR=str(state))
    assert "Left Tailscale installed" in r.stdout and ts.calls_of("apt-get") == []


def test_turn_back_on_reinstalls_tailscale_only_for_the_chosen_way_in(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")      # removed by the Reinstall
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "removed-by-reinstall").touch()
    installs = lambda: [c for c in ts.calls_of("systemd-run") if "--unit=fpp-remote-buttons-ts-install" in c]
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="portforward")    # another way in: not needed
    ts.run("apply.sh")
    assert installs() == []
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsAccess="tailscale")      # chosen (now or later): it comes back
    ts.run("apply.sh")
    assert len(installs()) == 1


def test_status_says_when_the_connection_is_shared(ts, tmp_path):
    ts.state(RUNNING, OURS_443)
    (ts.media / "plugins/fpp-tailscale").mkdir(parents=True)
    assert run_status(ts, tmp_path)["fpp_tailscale_plugin"] is True


# Item 17: other Tailscale devices and FPP

def test_a_tailscale_the_plugin_installed_blocks_fpp_by_default(ts, tmp_path):
    ts.ts_dir.mkdir(parents=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    ts.state(RUNNING)
    ts.conf(RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    ipt = ts.calls_of("iptables")
    assert any("-t mangle -I INPUT -i tailscale0 -j fpp-rb-tailnet" in c for c in ipt)
    assert any("--dports 22,443,8443,10000 -j RETURN" in c for c in ipt) and any(c.endswith("-j DROP") for c in ipt)
    assert (tmp_path / "ts/ip6tables-on").exists()
    assert (ts.ts_dir / "firewall.state").read_text().strip() == "block"
    assert run_status(ts, tmp_path)["firewall"] == "block"
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsTailnetFPP="allow")       # the owner lets them in
    ts.run("apply.sh")
    assert not (tmp_path / "ts/iptables-on").exists() and (ts.ts_dir / "firewall.state").read_text().strip() == "allow"


def test_someone_elses_tailscale_is_unchanged_until_the_owner_chooses(ts, tmp_path):
    ts.state(RUNNING)
    ts.conf(RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert not any(" -I INPUT " in c for c in ts.calls_of("iptables"))
    assert (ts.ts_dir / "firewall.state").read_text().strip() == "ask"
    ts.conf(RemoteButtonsEnabled="1", RemoteButtonsTailnetFPP="block")
    ts.run("apply.sh")
    assert (tmp_path / "ts/iptables-on").exists()


def test_disconnect_once_per_click(ts):
    ts.state(RUNNING)
    ts.conf(RemoteButtonsTailscaleDisconnect="1001")
    ts.run("apply.sh")
    ts.run("apply.sh")
    assert ts.calls_of("tailscale down") == ["tailscale down"]


def test_userspace_networking_gets_no_funnel(ts, tmp_path):
    # Item 5: tailnet devices would reach FPP as the player itself, past its password.
    ts.state(dict(RUNNING, TUN=False))
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsFunnel="1", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert not any("--unit=fpp-remote-buttons-ts-funnel" in c for c in ts.calls_of("systemd-run"))
    assert "userspace networking" in (ts.ts_dir / "funnel.out").read_text()
    assert run_status(ts, tmp_path)["userspace"] is True


def test_uninstall_removes_the_block(ts, tmp_path):
    (tmp_path / "ts/iptables-on").touch()
    ts.run("fpp_uninstall.sh")
    assert not (tmp_path / "ts/iptables-on").exists()


# Review items 24 and 19: install once per click (a Tailscale the owner removed stays removed), and
# Update, also once per click: for any copy; pkg-update.sh refuses one it can't update.

def test_install_is_once_per_click(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")
    ts.conf(RemoteButtonsTailscaleInstall="1700000000")
    ts.run("apply.sh")
    assert len(ts.calls_of("systemd-run")) == 1
    ts.run("apply.sh")                                         # owner removed it later: not again
    assert len(ts.calls_of("systemd-run")) == 1
    ts.conf(RemoteButtonsTailscaleInstall="1700000500")        # a new click
    ts.run("apply.sh")
    assert len(ts.calls_of("systemd-run")) == 2


def test_update_once_per_click_for_any_copy(ts):
    ts.state(RUNNING)
    ts.conf(RemoteButtonsTailscaleUpdate="1700000000")
    ts.run("apply.sh")                                         # one the plugin didn't install: pkg-update.sh decides
    run = ts.calls_of("systemd-run")
    assert len(run) == 1 and "--unit=fpp-remote-buttons-tailscale-update" in run[0] and "scripts/pkg-update.sh tailscale" in run[0]
    ts.run("apply.sh")
    assert len(ts.calls_of("systemd-run")) == 1                # once per click
    ts.conf(RemoteButtonsTailscaleUpdate="1700000001")
    ts.run("apply.sh")
    assert len(ts.calls_of("systemd-run")) == 2


def test_apt_waits_for_its_lock():
    root = Path(__file__).parents[1]
    for name in ("tailscale-install.sh", "cloudflared-install.sh", "pkg-update.sh", "fpp_uninstall.sh"):
        text = (root / "scripts" / name).read_text()
        assert "DPkg::Lock::Timeout=60" in text, name
        assert not [line for line in text.splitlines() if "apt-get " in line and "Lock::Timeout" not in line
                    and not line.lstrip().startswith("#") and "sudo apt-get" not in line], name


# Review item 22: 32-bit Raspberry Pi OS (raspbian) on ARMv7 and newer; ARMv6 refused with a reason.

def test_install_on_32_bit_raspberry_pi_os(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")
    (tmp_path / "os-release").write_text('ID=raspbian\nVERSION_CODENAME=bookworm\nPRETTY_NAME="Raspbian 12"\n')
    ts.env["REMOTE_BUTTONS_MACHINE"] = "armv7l"
    ts.conf(RemoteButtonsTailscaleInstall="1700000000")
    ts.run("apply.sh")
    run = ts.calls_of("systemd-run")
    assert len(run) == 1 and run[0].rstrip().endswith("raspbian") and "tailscale-install.sh bookworm" in run[0]


def test_install_refused_on_armv6(ts, tmp_path):
    (tmp_path / "bin/tailscale").rename(tmp_path / "tailscale-hidden")
    (tmp_path / "os-release").write_text('ID=raspbian\nVERSION_CODENAME=bookworm\nPRETTY_NAME="Raspbian 12"\n')
    ts.env["REMOTE_BUTTONS_MACHINE"] = "armv6l"
    ts.conf(RemoteButtonsTailscaleInstall="1700000000")
    ts.run("apply.sh")
    assert ts.calls_of("systemd-run") == []
    assert "ARMv6 processor (Raspberry Pi Zero or 1)" in (ts.ts_dir / "install.out").read_text()


# A Tailscale the plugin installed, used only for Remote Buttons (the default): connected only while needed.

def tailscale_calls(ts):
    return [c for c in ts.calls.read_text().splitlines() if c in ("tailscale down", "tailscale up")]


def backend(ts):
    return json.loads((ts.fake / "status.json").read_text())["BackendState"]


def test_only_for_buttons_disconnects_when_off_and_reconnects_when_on(ts):
    ts.state(RUNNING)
    ts.active.touch()
    (ts.ts_dir).mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsEnabled="0")             # turned off
    ts.run("apply.sh")
    assert backend(ts) == "Stopped" and tailscale_calls(ts) == ["tailscale down"]
    assert (ts.ts_dir / "down-by-plugin").read_text().strip() == "Remote Buttons is off"
    assert "Tailscale: disconnected, because Remote Buttons is off" in (ts.media / "logs/plugin-fpp-remote-buttons.log").read_text()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsEnabled="1")             # on again
    ts.run("apply.sh")
    assert backend(ts) == "Running" and tailscale_calls(ts)[-1] == "tailscale up"
    assert not (ts.ts_dir / "down-by-plugin").exists()


@pytest.mark.parametrize("why,conf,fppd", [
    ("FPP is stopped", {"RemoteButtonsAccess": "tailscale", "RemoteButtonsEnabled": "1"}, "down"),
    ("another way in is chosen", {"RemoteButtonsAccess": "portforward", "RemoteButtonsEnabled": "1"}, None),
])
def test_only_for_buttons_also_disconnects_while_fpp_is_stopped_or_unused(ts, why, conf, fppd):
    ts.state(RUNNING)
    ts.active.touch()
    if fppd:
        Path(f"{ts.active}.fppd-{fppd}").touch()
    (ts.ts_dir).mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    ts.conf(**conf)
    ts.run("apply.sh")
    assert backend(ts) == "Stopped"
    assert (ts.ts_dir / "down-by-plugin").read_text().strip() == why


def test_also_for_remote_access_stays_connected(ts):
    ts.state(RUNNING)
    ts.active.touch()
    Path(f"{ts.active}.fppd-down").touch()
    (ts.ts_dir).mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    ts.conf(RemoteButtonsAccess="portforward", RemoteButtonsEnabled="0", RemoteButtonsTailscaleUse="remote")
    ts.run("apply.sh")
    assert backend(ts) == "Running" and tailscale_calls(ts) == []


def test_someone_elses_tailscale_is_never_disconnected(ts):
    ts.state(RUNNING)
    ts.active.touch()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsEnabled="0")             # no installed-by-plugin
    ts.run("apply.sh")
    assert backend(ts) == "Running" and tailscale_calls(ts) == []


def test_the_owners_own_disconnect_is_never_undone(ts):
    # Disconnected by the owner (not by the plugin): turning Remote Buttons on doesn't connect it.
    ts.state(dict(RUNNING, BackendState="Stopped"))
    ts.active.touch()
    (ts.ts_dir).mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "installed-by-plugin").touch()
    ts.conf(RemoteButtonsAccess="tailscale", RemoteButtonsEnabled="1")
    ts.run("apply.sh")
    assert backend(ts) == "Stopped" and "tailscale up" not in tailscale_calls(ts)


def test_status_reports_the_owners_choice_and_why_it_is_disconnected(ts, tmp_path):
    ts.state(dict(RUNNING, BackendState="Stopped"))
    (ts.ts_dir).mkdir(parents=True, exist_ok=True)
    (ts.ts_dir / "down-by-plugin").write_text("Remote Buttons is off\n")
    r = run_status(ts, tmp_path)
    assert r["use"] == "buttons" and r["down_by_plugin"] == "Remote Buttons is off"     # the default
    ts.conf(RemoteButtonsTailscaleUse="remote")
    assert run_status(ts, tmp_path)["use"] == "remote"
