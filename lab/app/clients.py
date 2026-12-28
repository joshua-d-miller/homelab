# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   clients.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Talks to OPNsense, Omada, Proxmox, Nginx Proxy Manager, Home
#              Assistant, Tailscale, Crafty and the helper on other machines.
#              Certificates are always checked.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import base64, http.client, json, os, socket, ssl, struct, subprocess, time
import urllib.error, urllib.parse, urllib.request

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | ApiError | ###
### ------------ ###
# Something the person can act on. Never holds a secret.
class ApiError(Exception):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | NotSetUp | ###
### ------------ ###
# The login this needs has not been added yet.
class NotSetUp(ApiError):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | _NoRedirect | ###
### --------------- ###
# Never follows a redirect.
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):  # a redirect would carry the login to another address
        return None

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | tls | ###
### ------- ###
# What every connection uses: certificates are checked, and nothing older
# than TLS 1.2 is accepted.
def tls():
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | _trusting | ###
### ------------- ###
# Also accept certificates from this authority. Older Proxmox ones lack a
# field that Python's strict mode wants; everything else is still checked.
def _trusting(ca):
    context = tls()
    context.load_verify_locations(ca)
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({}), _NoRedirect, urllib.request.HTTPSHandler(context=context)
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | request | ###
### ----------- ###
# One HTTP request, with JSON in and out. Any problem becomes an ApiError
# that names the system and never holds a login.
def request(name, method, url, headers=None, body=None, timeout=30, raw=False, ca=None):
    data = (
        body if isinstance(body, bytes) else json.dumps(body).encode() if body is not None else None
    )
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    if data is not None and not isinstance(body, bytes):
        req.add_header("Content-Type", "application/json")
    try:
        with (_trusting(ca) if ca else _opener).open(req, timeout=timeout) as r:
            out = r.read()
    except urllib.error.HTTPError as e:
        why = {401: "refused the login", 403: "refused access"}.get(
            e.code, f"answered with error {e.code}"
        )
        detail = ""
        try:
            got = json.loads(e.read(4000))
            detail = (
                got.get("message")
                or got.get("reason")
                or (got.get("error") or {}).get("message")
                or json.dumps(got.get("errors") or "")
            )
        except Exception:
            pass
        err = ApiError(f"{name} {why}" + (f": {detail}"[:300] if detail not in ("", '""') else ""))
        err.code = e.code
        raise err from None
    except (OSError, http.client.HTTPException) as e:
        raise ApiError(f"{name} could not be reached: {getattr(e, 'reason', e)}") from None
    if raw:
        return out
    try:
        return json.loads(out) if out.strip() else None
    except ValueError:
        raise ApiError(
            f"{name} did not answer with data (a sign-in page or an error page?)"
        ) from None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | need | ###
### -------- ###
# The named logins. Stops with how to add them when one is missing.
def need(secrets, *names):
    missing = [n for n in names if not secrets.get(n)]
    if missing:
        raise NotSetUp("not set up yet: run 'lab setup' and add " + ", ".join(missing))
    return [secrets[n] for n in names]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | OPNsense | ###
### ------------ ###
# OPNsense, as one of its two users: "view" reads the config, "jobs" makes
# changes.
class OPNsense:
    # kind: view (reads the config) or jobs (makes changes)
    def __init__(self, settings, secrets, kind):
        self.url = settings["urls"]["opnsense"]
        key, secret = need(secrets, f"opnsense_{kind}_key", f"opnsense_{kind}_secret")
        self.headers = {
            "Authorization": "Basic " + base64.b64encode(f"{key}:{secret}".encode()).decode()
        }

    def config_xml(self):
        out = request(
            "OPNsense", "GET", self.url + "/api/core/backup/download/this", self.headers, raw=True
        )
        if b"<opnsense>" not in out[:4000]:
            raise ApiError(
                "OPNsense did not return its config. Check the view user's two privileges"
            )
        return out

    def call(self, path, body=None, timeout=120):
        return request(
            "OPNsense",
            "GET" if body is None else "POST",
            f"{self.url}/api/{path}",
            self.headers,
            body,
            timeout,
        )

    def save(self, path, body):
        r = self.call(path, body)
        if (r or {}).get("result") not in ("saved", "deleted"):
            raise ApiError(
                f"OPNsense did not save it: {json.dumps((r or {}).get('validations') or r)[:300]}"
            )
        return r

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Omada | ###
### --------- ###
# The Omada controller's Open API. Signs in with an app that only reads, or
# with the one that makes changes.
class Omada:
    def __init__(self, settings, secrets, kind=""):  # kind: "" only reads, "jobs_" makes changes
        self.url = settings["urls"]["omada"]
        cid, client, secret = need(
            secrets, "omada_id", f"omada_{kind}client_id", f"omada_{kind}client_secret"
        )
        self.base, self.headers = f"/openapi/v1/{cid}", {}
        r = self._call(
            "POST",
            "/openapi/authorize/token?grant_type=client_credentials",
            {"omadacId": cid, "client_id": client, "client_secret": secret},
        )
        self.headers = {"Authorization": "AccessToken=" + r["accessToken"]}
        sites = self.pages("/sites")
        if len(sites) != 1:
            raise ApiError(f"expected one Omada site, found {len(sites)}")
        self.site = f"/sites/{sites[0]['siteId']}"

    def _call(self, method, path, body=None):
        r = request("Omada", method, self.url + path, self.headers, body)
        if not isinstance(r, dict) or r.get("errorCode") != 0:
            raise ApiError(f"Omada said: {(r or {}).get('msg', 'no answer')}")
        return r.get("result")

    def get(self, path):
        return self._call("GET", self.base + path)

    def call(self, method, path, body=None):
        return self._call(method, self.base + path, body)

    def pages(self, path):
        rows, page = [], 1
        while True:
            r = self.get(f"{path}?page={page}&pageSize=100")
            rows += r["data"]
            if not r["data"] or len(rows) >= r["totalRows"]:
                return rows
            page += 1

# the installer copies it from the host
PROXMOX_CA = os.environ.get("LAB_PROXMOX_CA", "/etc/lab/proxmox-ca.pem")
_way = {}  # name: (until when, what proxmox_way found)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | proxmox_way | ###
### --------------- ###
# How to reach Proxmox: (address, certificate authority). By its name, or
# straight at its IP while Nginx Proxy Manager is gone.
def proxmox_way(settings):
    name = settings["urls"]["proxmox"]
    until, found = _way.get(name, (0, None))
    if until > time.monotonic():
        return found

    def answers(url, ca):
        try:
            request("Proxmox", "GET", url + "/api2/json/version", timeout=4, ca=ca)
        except ApiError as e:
            return getattr(e, "code", 0) == 401  # Proxmox itself, asking for a login
        return True

    found = (name, None)
    if not answers(name, None) and os.path.exists(PROXMOX_CA):
        # The installer wrote down which address the host's certificate is good
        # for: its IP, or a name that infra's hosts file ties to that IP.
        wrote = os.path.join(os.path.dirname(PROXMOX_CA), "proxmox-direct")
        direct = (
            open(wrote).read().strip()
            if os.path.exists(wrote)
            else f"https://{settings['proxmox_host']}:8006"
        )
        # else the name stays, so the error is about the address people know
        if answers(direct, PROXMOX_CA):
            found = (direct, PROXMOX_CA)
    _way[name] = (time.monotonic() + 60, found)
    return found

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Proxmox | ###
### ----------- ###
# Proxmox, read only.
class Proxmox:
    def __init__(self, settings, secrets):
        self.settings = settings
        self.headers = {"Authorization": "PVEAPIToken=" + need(secrets, "proxmox_view_token")[0]}

    def get(self, path):
        url, ca = proxmox_way(self.settings)
        return request("Proxmox", "GET", f"{url}/api2/json{path}", self.headers, ca=ca)["data"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | NPM | ###
### ------- ###
# Nginx Proxy Manager, with a login of its own.
class NPM:
    def __init__(self, settings, secrets):
        self.url = settings["urls"]["npm"] + "/api"
        email, password = need(secrets, "npm_email", "npm_password")
        r = request(
            "Nginx Proxy Manager",
            "POST",
            self.url + "/tokens",
            body={"identity": email, "secret": password},
        )
        if not r.get("token"):
            raise ApiError(
                "Nginx Proxy Manager wants a second sign-in step. Turn off 2FA for the lab user"
            )
        self.headers = {"Authorization": "Bearer " + r["token"]}

    def call(self, method, path, body=None):
        return request(
            "Nginx Proxy Manager", method, f"{self.url}/nginx/{path}", self.headers, body, 60
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | HomeAssistant | ###
### ----------------- ###
# Home Assistant: its REST API, and its WebSocket API for what REST does not
# offer.
class HomeAssistant:
    def __init__(self, settings, secrets):
        self.url = settings["urls"]["home_assistant"]
        self.token = need(secrets, "ha_token")[0]
        self.headers = {"Authorization": "Bearer " + self.token}

    def get(self, path, raw=False):
        return request("Home Assistant", "GET", self.url + path, self.headers, raw=raw)

    def call(self, method, path, body=None):
        return request("Home Assistant", method, self.url + path, self.headers, body, 60)

    def service(self, name, data, timeout=60):
        return request(
            "Home Assistant", "POST", f"{self.url}/api/services/{name}", self.headers, data, timeout
        )

    # Send WebSocket commands one after another and return their
    # results.
    def ws(self, *commands):
        try:
            return self._ws(commands)
        except (OSError, http.client.HTTPException, struct.error) as e:
            raise ApiError(f"Home Assistant could not be reached: {e}") from None

    def _ws(self, commands):
        u = urllib.parse.urlsplit(self.url)
        secure = u.scheme == "https"
        sock = socket.create_connection((u.hostname, u.port or (443 if secure else 80)), 30)
        if secure:
            sock = tls().wrap_socket(sock, server_hostname=u.hostname)
        with sock:
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall(
                (
                    f"GET /api/websocket HTTP/1.1\r\nHost: {u.netloc}\r\nUpgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
                ).encode()
            )
            f = sock.makefile("rb")
            if b" 101 " not in f.readline():
                raise ApiError(
                    "Home Assistant refused the live connection (is WebSocket support on in NPM?)"
                )
            while f.readline().strip():
                pass

            def frame(op, data):
                n, mask = len(data), os.urandom(4)
                size = (
                    bytes([128 | n])
                    if n < 126
                    else (
                        b"\xfe" + struct.pack(">H", n)
                        if n < 65536
                        else b"\xff" + struct.pack(">Q", n)
                    )
                )
                pad = mask * (n // 4 + 1)
                sock.sendall(
                    bytes([128 | op]) + size + mask + bytes(a ^ b for a, b in zip(data, pad))
                )

            def read(n):
                data = f.read(n)
                if len(data) != n:
                    raise ConnectionError("the connection closed early")
                return data

            def receive():
                text = b""
                while True:
                    a, b = read(2)
                    n = b & 127
                    n = (
                        struct.unpack(">H", read(2))[0]
                        if n == 126
                        else struct.unpack(">Q", read(8))[0] if n == 127 else n
                    )
                    data, op = read(n), a & 15
                    if op == 9:
                        frame(10, data)
                    elif op == 8:
                        raise ConnectionError("Home Assistant closed the connection")
                    elif op in (0, 1):
                        text += data
                        if a & 128:
                            return json.loads(text)

            receive()
            frame(1, json.dumps({"type": "auth", "access_token": self.token}).encode())
            if receive().get("type") != "auth_ok":
                raise ApiError("Home Assistant refused the token")
            results = []
            for i, command in enumerate(commands, 1):
                frame(1, json.dumps({"id": i, **command}).encode())
                while True:
                    r = receive()
                    if r.get("id") == i and r.get("type") == "result":
                        break
                if not r["success"]:
                    raise ApiError(f"Home Assistant said: {r['error'].get('message')}")
                results.append(r["result"])
            return results

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | Tailscale | ###
### ------------- ###
# Tailscale's access rules. An OAuth client gives a token that lasts an
# hour.
class Tailscale:
    def __init__(self, settings, secrets):
        # the tests use their own
        self.url = os.environ.get("TAILSCALE_BASE_URL", "https://api.tailscale.com")
        client, secret = need(secrets, "tailscale_client_id", "tailscale_client_secret")
        form = urllib.parse.urlencode(
            {"client_id": client, "client_secret": secret, "grant_type": "client_credentials"}
        ).encode()
        r = request(
            "Tailscale",
            "POST",
            self.url + "/api/v2/oauth/token",
            {"Content-Type": "application/x-www-form-urlencoded"},
            form,
        )
        self.headers = {
            "Authorization": "Bearer " + r["access_token"],
            "Accept": "application/hujson",
        }

    def policy(self):
        return request(
            "Tailscale", "GET", self.url + "/api/v2/tailnet/-/acl", self.headers, raw=True
        ).decode()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Crafty | ###
### ---------- ###
# Crafty's Minecraft servers.
class Crafty:
    def __init__(self, settings, secrets):
        self.url = settings.get("crafty", "")
        self.headers = {"Authorization": "Bearer " + need(secrets, "crafty_token")[0]}

    def get(self, path):
        return request("Crafty", "GET", f"{self.url}/api/v2{path}", self.headers, timeout=10)[
            "data"
        ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Remote | ###
### ---------- ###
# Runs one of the few commands remote/lab-remote allows. It lives on the
# Proxmox host and reaches into the containers.
class Remote:

    def __init__(self, settings, state_dir):
        self.host, self.dir = settings["proxmox_host"], state_dir

    def run(self, where, command, stdin="", timeout=120):
        cmd = [
            os.environ.get("LAB_SSH", "ssh"),
            "-i",
            f"{self.dir}/ssh/id_ed25519",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            f"UserKnownHostsFile={self.dir}/ssh/known_hosts",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "ServerAliveInterval=30",
            f"root@{self.host}",
            f"{where} {command}",
        ]
        try:
            r = subprocess.run(cmd, input=stdin, text=True, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise ApiError(
                f"'{command}' on {where} took longer than {timeout // 60} minutes"
            ) from None
        if r.returncode:
            raise ApiError(
                f"'{command}' on {where} failed: {(r.stderr or r.stdout).strip()[-400:]}"
            )
        return r.stdout
