"""Port forwarding, for the plugin's Remote access tab: a name for the home's address, and HTTPS.

    python3 -m remote_buttons.pfctl tick <data dir>                       (timer job, as fpp)
    python3 -m remote_buttons.pfctl status <data dir> <outside port>      (settings page, as fpp)
    python3 -m remote_buttons.pfctl auth-hook | cleanup-hook              (run by certbot)

Every few minutes `tick` keeps the owner's name (DuckDNS, or a hostname on their Cloudflare domain)
pointed at the home's public address, and gets or renews a Let's Encrypt certificate for it through
a DNS (TXT) check, so no extra port is opened for that. Both run as the fpp user; certbot keeps its
files in the plugin's data folder. The button page serves HTTPS with that certificate on the port the
owner forwards on their router (remote_buttons/serve.py).

Files in <data dir>/portforward/:
  dns.json     provider, name and token, written by the settings page (private to fpp)
  state.json   what tick found: address, DNS result, certificate, errors (no secrets)
  listen       written by scripts/apply.sh: the port to serve HTTPS on, while publishing is on
  last-visit   the button page notes when a request last came from the internet (the owner's test);
               while it is missing, the test page /rb-test answers (Test again deletes it)
  le/          certbot's account, keys and certificate
"""
import json
import os
import re
import ssl
import subprocess
import sys
import time
from pathlib import Path

CERT_NAME = "remote-buttons"
RENEW_DAYS = 30                 # renew this long before expiry (Let's Encrypt certificates last 90 days)
RETRY_SECONDS = 3600            # after a failed attempt, wait before trying again (Let's Encrypt limits)
TIMEOUT = 20
DUCK_NAME = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
HOSTNAME = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


def pf_dir(data_dir):
    return Path(data_dir) / "portforward"


def read_json(path, default=None):
    try:
        value = json.loads(Path(path).read_text())
        return value if isinstance(value, dict) else default
    except (OSError, ValueError):
        return default


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=1))
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def http():
    import requests
    s = requests.Session()
    s.headers["User-Agent"] = "fpp-remote-buttons"
    return s


# DNS providers: each keeps one name pointed at the home, and sets the TXT record for the certificate.

class ProviderError(Exception):
    pass


class Unreachable(ProviderError):
    """The service didn't answer: the last good address is kept."""


def reach(name, fn, *args, **kw):
    """One network call to a DNS service. An error never carries the request's URL (DuckDNS's holds
    its token) or the library's own text: only a short reason, safe to log, save and show."""
    try:
        return fn(*args, **kw)
    except Exception as e:
        kind = type(e).__name__
        if "SSL" in kind or "Certificate" in kind:
            # Most often a wrong clock: many players have no battery-backed one.
            raise Unreachable(f"Couldn't make a secure connection to {name}. If FPP's date and time are wrong, "
                              "fix them (FPP Settings, Time tab), then try again.") from None
        raise Unreachable(f"Couldn't reach {name} ({kind}).") from None


class DuckDNS:
    """A free name under duckdns.org. Their update call also finds the home's address by itself."""
    API = "https://www.duckdns.org/update"

    def __init__(self, cfg):
        self.name, self.token = cfg["name"], cfg["token"]
        self.host = f"{self.name}.duckdns.org"

    def _call(self, **params):
        r = reach("DuckDNS", http().get, self.API, timeout=TIMEOUT,
                  params={"domains": self.name, "token": self.token, "verbose": "true", **params})
        lines = r.text.strip().splitlines()
        if not lines or lines[0] != "OK":
            raise ProviderError("DuckDNS refused it: check the subdomain and the token (duckdns.org, after you sign in).")
        return lines

    def update(self):
        lines = self._call(ip="")
        return (lines[1] if len(lines) > 1 else None), (len(lines) > 3 and lines[3] == "UPDATED")

    def set_txt(self, value):
        self._call(txt=value)

    def clear_txt(self, value):
        self._call(txt="removed", clear="true")

    def clear(self):
        """The name stops resolving (DuckDNS removes both its address records)."""
        self._call(clear="true")


class NameInUse(ProviderError):
    """The name already has a record the plugin didn't make: it is never changed or deleted."""


class Cloudflare:
    """A hostname on the owner's own domain in Cloudflare, with an API token that may edit its DNS.

    It only ever changes or deletes the address records it made itself: ones whose ids it saved
    (portforward/records.json), or, after a reinstall lost those, ones with its comment (every
    version has written it). A name with any other record (a website's address, a tunnel's CNAME)
    is refused, and that record is left alone."""
    API = "https://api.cloudflare.com/client/v4"
    COMMENT = "Remote Buttons for FPP (port forwarding)"

    def __init__(self, cfg, data_dir=None):
        self.host, self.token = cfg["name"], cfg["token"]
        self.s = http()
        self.s.headers["Authorization"] = f"Bearer {self.token}"
        self._zone = None
        self.ids_file = pf_dir(data_dir) / "records.json" if data_dir else None
        self.ids = set((read_json(self.ids_file, {}) or {}).get("ids") or []) if self.ids_file else set()

    def _save_ids(self):
        if self.ids_file:
            try:
                self.ids_file.parent.mkdir(parents=True, exist_ok=True)
                write_json(self.ids_file, {"ids": sorted(self.ids)})
            except OSError:
                pass                         # the comment still marks them as ours

    def _ours(self, r):
        return r["type"] == "A" and (r.get("id") in self.ids or r.get("comment") == self.COMMENT)

    def _records(self):
        """(our address records, the name's other records). A TXT record on the name itself (SPF,
        a site check) doesn't conflict; the certificate's TXT records are on _acme-challenge.<name>."""
        zone = self.zone()
        records = self._call("GET", f"/zones/{zone}/dns_records", params={"name": self.host}) or []
        ours = [r for r in records if self._ours(r)]
        others = [r for r in records if not self._ours(r) and r["type"] != "TXT"]
        return zone, ours, others

    def in_use(self, others):
        r = others[0]
        what = "an address" if r["type"] in ("A", "AAAA") else f"a {r['type']}"
        hint = " (for example from a Cloudflare tunnel)" if r["type"] == "CNAME" else ""
        return NameInUse(f"{self.host} already has {what} record{hint} that Remote Buttons didn't make. It was left as it is: "
                         "choose another name, or delete that record in Cloudflare's DNS settings first.")

    def _call(self, method, path, **kw):
        try:
            r = reach("Cloudflare", self.s.request, method, self.API + path, timeout=TIMEOUT, **kw)
            body = r.json()
        except ValueError:
            raise ProviderError(f"Cloudflare answered {r.status_code}.")
        if not body.get("success"):
            errors = "; ".join(e.get("message", "") for e in body.get("errors") or []) or f"HTTP {r.status_code}"
            raise ProviderError(f"Cloudflare refused it ({errors}). Check the API token: it needs Zone > DNS > Edit for this domain.")
        return body.get("result")

    def zone(self):
        if self._zone is None:
            labels = self.host.split(".")
            for i in range(len(labels) - 1):
                found = self._call("GET", "/zones", params={"name": ".".join(labels[i:])})
                if found:
                    self._zone = found[0]["id"]
                    break
            else:
                raise ProviderError(f"None of your Cloudflare domains (that this token can see) contains {self.host}.")
        return self._zone

    def public_ip(self):
        text = reach("Cloudflare", self.s.get, "https://www.cloudflare.com/cdn-cgi/trace", timeout=TIMEOUT).text
        m = re.search(r"^ip=([0-9.]+)$", text, re.M)
        if not m:
            raise ProviderError("Couldn't find this home's IPv4 address.")
        return m.group(1)

    def update(self):
        ip = self.public_ip()
        zone, ours, others = self._records()
        if others:
            raise self.in_use(others)
        record = {"type": "A", "name": self.host, "content": ip, "ttl": 60, "proxied": False, "comment": self.COMMENT}
        for extra in ours[1:]:               # a duplicate (an interrupted run): one address record only
            self._call("DELETE", f"/zones/{zone}/dns_records/{extra['id']}")
            self.ids.discard(extra["id"])
        changed = bool(ours[1:])
        if ours and ours[0]["content"] == ip and not ours[0].get("proxied") and ours[0].get("comment") == self.COMMENT:
            self.ids.add(ours[0]["id"])
        elif ours:
            self._call("PUT", f"/zones/{zone}/dns_records/{ours[0]['id']}", json=record)
            self.ids.add(ours[0]["id"])
            changed = True
        else:
            made = self._call("POST", f"/zones/{zone}/dns_records", json=record) or {}
            if made.get("id"):
                self.ids.add(made["id"])
            changed = True
        self._save_ids()
        return ip, changed

    def set_txt(self, value):
        self._call("POST", f"/zones/{self.zone()}/dns_records",
                   json={"type": "TXT", "name": f"_acme-challenge.{self.host}", "content": value, "ttl": 60})

    def clear_txt(self, value):
        zone = self.zone()
        for r in self._call("GET", f"/zones/{zone}/dns_records", params={"type": "TXT", "name": f"_acme-challenge.{self.host}"}):
            if r.get("content", "").strip('"') == value:
                self._call("DELETE", f"/zones/{zone}/dns_records/{r['id']}")

    def clear(self):
        """The name stops leading here: the address records the plugin made are deleted, and nothing
        else. Returns the name's other records (never touched), so the caller can say it's in use."""
        zone, ours, others = self._records()
        for r in ours:
            self._call("DELETE", f"/zones/{zone}/dns_records/{r['id']}")
            self.ids.discard(r["id"])
        self._save_ids()
        return others


PROVIDERS = {"duckdns": DuckDNS, "cloudflare": Cloudflare}


def provider(cfg, data_dir=None):
    """data_dir: where Cloudflare keeps the ids of the records it made (see Cloudflare)."""
    if cfg["provider"] == "cloudflare":
        return Cloudflare(cfg, data_dir)
    return PROVIDERS[cfg["provider"]](cfg)


def valid_config(cfg):
    """True if a dns.json is complete and safe to use."""
    if not isinstance(cfg, dict) or cfg.get("provider") not in PROVIDERS:
        return False
    name, token = str(cfg.get("name", "")), str(cfg.get("token", ""))
    if cfg["provider"] == "duckdns":
        return bool(DUCK_NAME.match(name)) and bool(re.fullmatch(r"[0-9a-f-]{36}", token))
    return bool(HOSTNAME.match(name)) and bool(re.fullmatch(r"[A-Za-z0-9_-]{30,100}", token))


# The certificate

def cert_paths(data_dir):
    live = pf_dir(data_dir) / "le" / "live" / CERT_NAME
    return live / "fullchain.pem", live / "privkey.pem"


def cert_info(data_dir):
    """{"names": [...], "not_after": unix time} for the current certificate, or None."""
    cert, key = cert_paths(data_dir)
    if not (cert.exists() and key.exists()):
        return None
    try:
        decoded = ssl._ssl._test_decode_cert(str(cert))
        not_after = ssl.cert_time_to_seconds(decoded["notAfter"])
        names = [v for k, v in decoded.get("subjectAltName", ()) if k == "DNS"]
        return {"names": names, "not_after": not_after}
    except (OSError, ValueError, KeyError, ssl.SSLError):
        return None


def certbot_command(data_dir, host):
    d = pf_dir(data_dir)
    hook = f"{sys.executable} -m remote_buttons.pfctl"
    cmd = [sys.executable, "-c", "import sys; from certbot.main import main; sys.exit(main())",
           "certonly", "--non-interactive", "--agree-tos", "--register-unsafely-without-email",
           "--config-dir", str(d / "le"), "--work-dir", str(d / "le-work"), "--logs-dir", str(d / "le-logs"),
           "--cert-name", CERT_NAME, "--key-type", "ecdsa", "-d", host,
           "--preferred-challenges", "dns", "--manual",
           "--manual-auth-hook", f"{hook} auth-hook", "--manual-cleanup-hook", f"{hook} cleanup-hook",
           "--force-renewal"]
    if os.environ.get("REMOTE_BUTTONS_ACME_STAGING") == "1":       # testing: Let's Encrypt's staging service
        cmd.append("--test-cert")
    return cmd


def get_certificate(data_dir, host):
    """Runs certbot. Returns None on success, else a short reason."""
    env = {**os.environ, "RB_PF_DATA": str(data_dir)}
    try:
        out = subprocess.run(certbot_command(data_dir, host), capture_output=True, text=True, timeout=600,
                             env=env, cwd=str(Path(__file__).resolve().parents[1]))
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"certbot couldn't run: {type(e).__name__}"
    finally:
        # One log for the plugin (FPP plugin guidelines 1.1): what matters from certbot's output is
        # kept in state.json and shown; its own log folder isn't kept between runs.
        import shutil
        shutil.rmtree(pf_dir(data_dir) / "le-logs", ignore_errors=True)
    if out.returncode == 0:
        return None
    text = (out.stderr or out.stdout).strip()
    token = (read_json(pf_dir(data_dir) / "dns.json") or {}).get("token")
    if token:                    # a backstop: the hooks never print it
        text = text.replace(token, "<token>")
    useful = [line for line in text.splitlines() if line and not line.startswith(("Saving debug log", "Ask for help", "See the logfile"))]
    return (" ".join(useful[-3:]) or "certbot failed")[-400:]


def needs_certificate(info, host, now):
    return not info or host not in info["names"] or info["not_after"] - now < RENEW_DAYS * 86400


# The name points at the home only while the port is open (apply.sh writes portforward/listen then).
# dns.live holds the name and token last pointed there (the same secrets as dns.json, in the same
# folder), so it can still be cleared after the owner changes the name, forgets it, or uninstalls.

def port_open(data_dir):
    return (pf_dir(data_dir) / "listen").exists()


def clear_live(data_dir):
    """Stops the name last pointed at the home from resolving. None on success (or nothing to clear),
    else a short reason, safe to log."""
    live = pf_dir(data_dir) / "dns.live"
    cfg = read_json(live)
    if cfg is None:
        return None
    if valid_config(cfg):
        try:
            provider(cfg, data_dir).clear()    # a record someone else made is left, and isn't an error here
        except ProviderError as e:
            return str(e)
        except Exception as e:      # never the error's own text: it could hold a URL with the token
            return f"Couldn't clear the name ({type(e).__name__})."
    live.unlink(missing_ok=True)
    return None


# The timer's job

def tick(data_dir, now=None, get_cert=get_certificate):
    now = now or time.time()
    d = pf_dir(data_dir)
    cfg = read_json(d / "dns.json")
    state = read_json(d / "state.json", {}) or {}
    live = read_json(d / "dns.live")
    if live is not None and not (valid_config(live) and valid_config(cfg) and live["name"] == cfg["name"]
                                 and live["token"] == cfg["token"]):
        clear_live(data_dir)        # an old name or token (changed or forgotten): stop it pointing here
    if not valid_config(cfg):
        write_json(d / "state.json", {"configured": False})
        return
    p = provider(cfg, data_dir)
    configured_at = (d / "dns.json").stat().st_mtime
    if state.get("host") != p.host:
        state = {}
    state.update(configured=True, host=p.host, provider=cfg["provider"])

    try:
        if port_open(data_dir):
            ip, changed = p.update()
            write_json(d / "dns.live", cfg)
            state["dns"] = {"ok": True, "ip": ip, "at": now, "changed_at": now if changed else (state.get("dns") or {}).get("changed_at")}
        else:
            # Closed (not opened yet, closed by the owner, or by the safety switch): the name points
            # nowhere, so nobody is led to this home's address. The call also checks the token.
            others = p.clear()
            (d / "dns.live").unlink(missing_ok=True)
            if others:                       # said now, before the port is ever opened
                raise p.in_use(others)
            state["dns"] = {"ok": True, "parked": True, "at": now}
    except Unreachable as e:   # network trouble: keep the last good address, say what happened
        state["dns"] = {**(state.get("dns") or {}), "ok": False, "error": str(e), "unreachable": True, "at": now}
    except ProviderError as e:
        state["dns"] = {"ok": False, "error": str(e), "at": now}
    except Exception as e:     # never the error's own text: it could hold a URL with the token
        state["dns"] = {**(state.get("dns") or {}), "ok": False, "error": f"Couldn't update the name ({type(e).__name__}).", "at": now}

    info = cert_info(data_dir)
    cert = state.get("cert") or {}
    if state["dns"].get("ok") and needs_certificate(info, p.host, now):
        failed_recently = cert.get("error") and now - cert.get("at", 0) < RETRY_SECONDS and cert.get("at", 0) > configured_at
        if not failed_recently:
            state["cert"] = cert = {"working": True, "at": now}
            write_json(d / "state.json", state)        # so the page can say "getting a certificate…"
            error = get_cert(data_dir, p.host)
            info = cert_info(data_dir)
            cert = {"at": now, "error": error} if error else {"at": now}
    if info and p.host in info["names"]:
        cert.update(ok=True, not_after=info["not_after"])
    else:
        cert["ok"] = False
    cert.pop("working", None)
    state["cert"] = cert
    write_json(d / "state.json", state)


# certbot's hooks (environment: CERTBOT_DOMAIN, CERTBOT_VALIDATION; RB_PF_DATA from get_certificate)

def hook(kind):
    data_dir = os.environ["RB_PF_DATA"]
    cfg = read_json(pf_dir(data_dir) / "dns.json")
    if not valid_config(cfg):
        print("port forwarding isn't set up", file=sys.stderr)
        return 1
    p, value = provider(cfg), os.environ["CERTBOT_VALIDATION"]
    # Only ProviderError's short reasons are printed (certbot logs them): never another error's text.
    if kind == "auth-hook":
        try:
            p.set_txt(value)
        except ProviderError as e:
            print(f"couldn't set the TXT record: {e}", file=sys.stderr)
            return 1
        except Exception as e:
            print(f"couldn't set the TXT record ({type(e).__name__})", file=sys.stderr)
            return 1
        # Let's Encrypt asks the domain's own DNS servers, which both providers update within seconds.
        time.sleep(int(os.environ.get("REMOTE_BUTTONS_DNS_WAIT", "60")))
    else:
        try:
            p.clear_txt(value)
        except Exception as e:     # leaving a TXT record behind is harmless
            reason = str(e) if isinstance(e, ProviderError) else type(e).__name__
            print(f"couldn't remove the TXT record: {reason}", file=sys.stderr)
    return 0


# The settings page

def status(data_dir, outside_port):
    d = pf_dir(data_dir)
    cfg = read_json(d / "dns.json")
    state = read_json(d / "state.json", {}) or {}
    result = {"configured": valid_config(cfg), "provider": None, "name": None, "host": None,
              "dns": state.get("dns"), "cert": state.get("cert"), "listening": False, "url": None,
              "last_visit": None, "packages": packages_ok()}
    if result["configured"]:
        p = provider(cfg)
        result.update(provider=cfg["provider"], name=cfg["name"], host=p.host)
        if state.get("host") != p.host:      # just changed: not checked yet
            result["dns"] = result["cert"] = None
    listen = (d / "listen").read_text().strip() if (d / "listen").exists() else ""
    result["listening"] = listen.isdigit() and bool((result["cert"] or {}).get("ok"))
    if result["host"]:
        port = int(outside_port)
        result["url"] = f"https://{result['host']}" + ("" if port == 443 else f":{port}") + "/"
    try:
        result["last_visit"] = float((d / "last-visit").read_text().strip())
    except (OSError, ValueError):
        pass
    return result


def packages_ok():
    import importlib.util
    return all(importlib.util.find_spec(m) for m in ("certbot", "cheroot"))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["tick"] and len(argv) == 2:
        tick(argv[1])
        return 0
    if argv[:1] == ["clear"] and len(argv) == 2:
        error = clear_live(argv[1])
        if error:
            print(error, file=sys.stderr)
            return 1
        return 0
    if argv[:1] == ["status"] and len(argv) == 3:
        print(json.dumps(status(argv[1], argv[2])))
        return 0
    if argv[:1] in (["auth-hook"], ["cleanup-hook"]):
        return hook(argv[0])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
