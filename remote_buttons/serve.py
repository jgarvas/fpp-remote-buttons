"""Runs the guest pages as a service. Started by systemd only after the owner turns it on.

    python3 -m remote_buttons.serve --data <mediadir>/plugindata/fpp-remote-buttons \
        --plugin-config <mediadir>/config/plugin.fpp-remote-buttons
"""
import argparse
import logging
import logging.handlers
import os
import re
import signal
import socket
import ssl
import sys
import threading
import time
from pathlib import Path

from .logsafe import HideLinks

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
    handler.addFilter(HideLinks())        # no link codes in the log, even in an error's traceback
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
        if not 1024 < port < 65536 or port == 4200 or 32320 <= port <= 32329:   # FPP's own ports
            raise ValueError
    except ValueError:
        log.error("RemoteButtonsPort must be a number from 1025 to 65535, and not one of FPP's own ports (4200, 32320-32329)")
        return 2

    data = Path(args.data)
    from waitress import serve
    from .web import create_app
    try:
        app = create_app(data / "settings.json", data / "secrets.json", data_dir=data)
    except (ValueError, KeyError, TypeError, OSError) as e:
        log.error("settings can't be used, so the guest pages are off: %s", e)
        return 3
    host = listen_host(conf)
    log.info("guest pages listening on port %d%s", port,
             "" if host == "0.0.0.0" else ", for the tunnel only (closed to the home network)")
    if getattr(app, "breaker", None) is not None:
        app.breaker.port = port              # lets the safety switch check the Cloudflare tunnel's routes
    threading.Thread(target=https_listener, args=(app, data, log), daemon=True).start()
    def stopping(signum, frame):
        # Remote Buttons turned off, or FPP stopping: put back anything the buttons changed in FPP's
        # sound (bass reduction), then stop as usual.
        app.relay.bass.shutdown()
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, stopping)
    try:     # tells the apply service the page is back (e.g. with FPP), so it can put Funnel back
        (data / "page-started").write_text(f"{time.time():.0f}\n")
    except OSError as e:
        log.warning("couldn't write page-started (%s)", e)
    serve(mark_served(app), _server=counting_server(getattr(app, "breaker", None)), **waitress_options(port, host))
    return 0


def listen_host(conf):
    """Review item 26: with a tunnel on this player (Tailscale Funnel, cloudflared), both of which reach
    the page at 127.0.0.1, the owner can close the page to the home network. Any other way in needs it."""
    if conf.get("RemoteButtonsHomeNetwork") == "closed" and conf.get("RemoteButtonsAccess") in ("tailscale", "cloudflare"):
        return "127.0.0.1"
    return "0.0.0.0"


def https_listener(app, data, log, wait=30):
    """Port forwarding: serves the same pages over HTTPS on the port scripts/apply.sh names in
    portforward/listen, once remote_buttons.pfctl has a certificate. Same process as the home-network
    listener, so cooldowns, hourly caps and the press log are shared. A renewed certificate is
    picked up without a restart. apply.sh restarts this service to stop listening."""
    from . import pfctl
    listen_file = pfctl.pf_dir(data) / "listen"
    try:
        port = int(listen_file.read_text().strip())
    except (OSError, ValueError):
        return                                   # port forwarding isn't on
    cert, key = pfctl.cert_paths(data)
    while not (cert.exists() and key.exists()):
        time.sleep(wait)                         # the timer job is still getting the certificate
    try:
        from cheroot import wsgi
        from cheroot.ssl.builtin import BuiltinSSLAdapter
    except ImportError:
        log.error("port forwarding needs python3-cheroot; reinstall the plugin from Plugin Manager")
        return
    breaker = getattr(app, "breaker", None)
    adapter = quick_tls(BuiltinSSLAdapter, breaker)(str(cert), str(key))
    deadlines = Deadlines()
    adapter.context.minimum_version = ssl.TLSVersion.TLSv1_2
    server = wsgi.Server(("0.0.0.0", port), mark_served(app), numthreads=8, server_name="remote-buttons",
                         request_queue_size=32, timeout=10, accepted_queue_timeout=5)
    server.ConnectionClass = counting_connection(server.ConnectionClass, breaker, deadlines)
    # Requests are small; anything bigger is refused before it is read into memory.
    server.max_request_header_size = MAX_HEADER
    server.max_request_body_size = MAX_BODY
    server.ssl_adapter = adapter
    log.info("guest pages listening for the internet on port %d (HTTPS)", port)
    threading.Thread(target=server.safe_start, daemon=True).start()
    seen = cert.stat().st_mtime
    while True:
        time.sleep(3600)
        try:
            if cert.stat().st_mtime != seen:
                adapter.context.load_cert_chain(str(cert), str(key))
                seen = cert.stat().st_mtime
                log.info("loaded the renewed HTTPS certificate")
        except (OSError, ssl.SSLError) as e:
            log.warning("couldn't load the renewed certificate: %s", e)


MAX_HEADER = 16 * 1024      # a phone's request headers are well under this
MAX_BODY = 8 * 1024         # the page posts only a PIN or nothing
HELLO_WAIT = 1.0            # seconds for a TLS connection's first bytes
HANDSHAKE_SECONDS = 3.0     # and for the rest of its handshake
REQUEST_SECONDS = 10.0      # for the handshake and a whole request, however slowly it trickles in


def quick_tls(base, breaker=None):
    """cheroot does the TLS handshake in its one accepting thread, so one slow connection held up
    everyone else. Here the accepting thread only sets TLS up, without a byte sent or read, and the
    handshake happens in the connection's own worker thread (finish_tls, from counting_connection),
    so a slow one only holds up itself."""
    class QuickTLS(base):
        def wrap(self, sock):
            from cheroot import errors
            try:
                s = self.context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False)
            except Exception as e:
                try:
                    peer = sock.getpeername()[0]
                except OSError:
                    peer = None
                count_refused(breaker, peer)
                sock.close()
                raise errors.FatalSSLAlert("couldn't start TLS") from e
            return s, {"wsgi.url_scheme": "https", "HTTPS": "on"}    # cheroot's own reads the finished handshake
    return QuickTLS


def finish_tls(sock):
    """The handshake, in the connection's worker thread: a second to start, a few to finish.
    False if it didn't (the connection is then closed, and counts for the safety switch)."""
    import select
    try:
        ready, _, _ = select.select([sock], [], [], HELLO_WAIT)
        if not ready:
            return False
        old = sock.gettimeout()
        sock.settimeout(HANDSHAKE_SECONDS)
        try:
            sock.do_handshake()
        finally:
            sock.settimeout(old)
        return True
    except (ssl.SSLError, OSError, ValueError):
        return False


class Deadlines:
    """A time limit on each connection's handshake and request together. cheroot's timeout applies
    to each read, so a visitor trickling a byte every few seconds could hold a worker thread for as
    long as it liked. A light thread looks four times a second and shuts down any connection past
    its limit, which ends the worker's read at once."""
    def __init__(self, limit=None, every=0.25):
        self.limit = REQUEST_SECONDS if limit is None else limit
        self.every, self.lock, self.due = every, threading.Lock(), {}
        threading.Thread(target=self._watch, daemon=True, name="rb-deadlines").start()

    def start(self, sock):
        with self.lock:
            self.due[id(sock)] = (sock, time.monotonic() + self.limit)

    def done(self, sock):
        with self.lock:
            self.due.pop(id(sock), None)

    def _watch(self):
        while True:
            time.sleep(self.every)
            now = time.monotonic()
            with self.lock:
                late = [k for k, (_, t) in self.due.items() if t <= now]
                socks = [self.due.pop(k)[0] for k in late]
            for s in socks:
                try:
                    socket.socket.shutdown(s, socket.SHUT_RDWR)   # the plain socket's: leaves TLS state alone
                except OSError:
                    pass


# Review item 6: requests the servers turn away themselves (a header or upload over the limits, a
# connection left idle until it is dropped, a TLS handshake that never finishes) never reach the
# app, so the safety switch's own count (web.py, before each request) never saw them. Each
# connection that closes without one request reaching the app now counts as one request: a normal
# visitor's connections deliver requests, so they aren't counted twice. Only internet addresses
# count, as for requests (Breaker.hit).
_served = threading.local()


def mark_served(app):
    """The app, noting on this thread that a request reached it (the servers run each connection's
    requests on one worker thread at a time)."""
    def wsgi(environ, start_response):
        _served.yes = True
        return app(environ, start_response)
    return wsgi


def count_refused(breaker, addr):
    if breaker is not None and addr:
        try:
            breaker.hit({}, addr)
        except Exception:        # counting must never break a connection
            pass


def counting_server(breaker):
    """waitress's create_server, with connections that count for the safety switch."""
    def create(app, **kw):
        from waitress.server import create_server
        server = create_server(app, **kw)
        if hasattr(server, "channel_class"):     # one address: a single server
            server.channel_class = counting_channel(server.channel_class, breaker)
        return server
    return create


def counting_channel(base, breaker):
    class CountingChannel(base):
        rb_served = rb_counted = False

        def service(self):
            _served.yes = False
            try:
                return super().service()
            finally:
                if getattr(_served, "yes", False):
                    self.rb_served = True

        def handle_close(self):
            if not self.rb_served and not self.rb_counted:
                self.rb_counted = True
                count_refused(breaker, (self.addr or ("",))[0])
            super().handle_close()
    return CountingChannel


def counting_connection(base, breaker, deadlines=None):
    class CountingConnection(base):
        rb_served = rb_counted = rb_tls = False

        def communicate(self):
            _served.yes = False
            sock = self.socket
            if deadlines:
                deadlines.start(sock)
            try:
                if not self.rb_tls and isinstance(sock, ssl.SSLSocket):
                    if not finish_tls(sock):
                        return False                     # closed by cheroot, counted in close()
                    self.rb_tls = True
                return super().communicate()
            finally:
                if deadlines:
                    deadlines.done(sock)
                if getattr(_served, "yes", False):
                    self.rb_served = True

        def close(self):
            if not self.rb_served and not self.rb_counted:
                self.rb_counted = True
                count_refused(breaker, self.remote_addr)
            super().close()
    return CountingConnection


def waitress_options(port, host="0.0.0.0"):
    """A tunnel on this player (Tailscale Funnel, cloudflared) connects from 127.0.0.1 and says who
    the visitor is in X-Forwarded-*. Those headers are believed only from 127.0.0.1; from anyone
    else (e.g. a phone on the home network) they are removed, so nobody can fake an address."""
    # Small limits, applied before anything is stored: waitress would otherwise spool a 1 GB upload
    # to a temporary file. Idle connections are dropped after 15 seconds, so a pile of them can't
    # keep everyone else out for long.
    return dict(listen=f"{host}:{port}", threads=8, ident=None,
                max_request_header_size=MAX_HEADER, max_request_body_size=MAX_BODY,
                channel_timeout=15, cleanup_interval=5, connection_limit=200,
                trusted_proxy="127.0.0.1", trusted_proxy_count=1,
                trusted_proxy_headers={"x-forwarded-for", "x-forwarded-proto", "x-forwarded-host"},
                clear_untrusted_proxy_headers=True, log_untrusted_proxy_headers=False)


if __name__ == "__main__":
    sys.exit(main())
