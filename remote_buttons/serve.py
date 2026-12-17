"""Runs the guest pages as a service. Started by systemd only after the owner turns it on.

    python3 -m remote_buttons.serve --data <mediadir>/plugindata/fpp-remote-buttons \
        --plugin-config <mediadir>/config/plugin.fpp-remote-buttons
"""
import argparse
import logging
import logging.handlers
import os
import re
import sys
from pathlib import Path

REPO = "fpp-remote-buttons"
DEFAULT_PORT = 8098


def read_plugin_config(path):
    """FPP's plugin config: one `key = "value"` per line, as WriteSettingToFile writes it."""
    values = {}
    if Path(path).exists():
        for line in Path(path).read_text().splitlines():
            m = re.match(r'\s*([A-Za-z0-9_]+)\s*=\s*"?(.*?)"?\s*$', line)
            if m:
                values[m.group(1)] = m.group(2)
    return values


def setup_logging():
    # One runtime log, in FPP's logs folder; WatchedFileHandler follows FPP's log rotation.
    logdir = os.environ.get("LOGDIR", "/home/fpp/media/logs")
    path = os.path.join(logdir, f"plugin-{REPO}.log")
    problem = None
    try:
        handler = logging.handlers.WatchedFileHandler(path)
    except OSError as e:
        # Keep serving buttons; the messages still reach the system journal.
        handler, problem = logging.StreamHandler(), e
    logging.basicConfig(handlers=[handler], level=logging.INFO,
                        format="%(asctime)s %(levelname)s remote-buttons: %(message)s")
    if problem:
        logging.getLogger("remote-buttons").warning("can't write %s (%s); logging to the journal", path, problem)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="plugindata folder: settings, secrets, press log")
    ap.add_argument("--plugin-config", required=True, help="FPP's config/plugin.<repoName> file")
    args = ap.parse_args(argv)
    setup_logging()
    log = logging.getLogger("remote-buttons")

    conf = read_plugin_config(args.plugin_config)
    if conf.get("RemoteButtonsEnabled") != "1":
        log.info("not turned on in the plugin's settings; exiting")
        return 0
    try:
        port = int(conf.get("RemoteButtonsPort") or DEFAULT_PORT)
        if not 1024 < port < 65536:
            raise ValueError
    except ValueError:
        log.error("RemoteButtonsPort must be a number from 1025 to 65535")
        return 2

    data = Path(args.data)
    from waitress import serve
    from .web import create_app
    try:
        app = create_app(data / "settings.json", data / "secrets.json", data_dir=data)
    except (ValueError, KeyError, TypeError, OSError) as e:
        log.error("settings can't be used, so the guest pages are off: %s", e)
        return 3
    log.info("guest pages listening on port %d", port)
    serve(app, **waitress_options(port))
    return 0


def waitress_options(port):
    """A tunnel on this player (Tailscale Funnel, cloudflared) connects from 127.0.0.1 and says who
    the visitor is in X-Forwarded-*. Those headers are believed only from 127.0.0.1; from anyone
    else (e.g. a phone on the home network) they are removed, so nobody can fake an address."""
    return dict(listen=f"0.0.0.0:{port}", threads=8, ident=None,
                trusted_proxy="127.0.0.1", trusted_proxy_count=1,
                trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
                clear_untrusted_proxy_headers=True, log_untrusted_proxy_headers=False)


if __name__ == "__main__":
    sys.exit(main())
