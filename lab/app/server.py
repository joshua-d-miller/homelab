# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   server.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   The web server. Only Nginx Proxy Manager may connect, and
#              nothing is shown before signing in.
#
#   Runs as:   the lab user, as lab.service, in the infra container.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import collections, hashlib, hmac, http.server, json, os, re, secrets, signal
import threading, time, traceback, urllib.parse

import addons, boards, editor, icon, jobs, live, logos, modules, page, push, roadmap, updates, upgrade
from clients import ApiError
from lab import Busy, Lab, ROOT

APP = ROOT / "app"
STATIC = {
    "lab.css": "text/css",
    "lab.js": "text/javascript",
    "more.js": "text/javascript",
    "suggest.js": "text/javascript",
    "theme.js": "text/javascript",
    "icons.svg": "image/svg+xml",
    "login.js": "text/javascript",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' "
    "https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
    "connect-src 'self'; manifest-src 'self'; img-src 'self' data:; form-action 'none'; base-uri 'none'; "
    "frame-ancestors 'none'"
)
HOURS = 12
sessions, failures, guard = {}, collections.deque(maxlen=5), threading.Lock()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | hash_password | ###
### ----------------- ###
# Salts and hashes a password with scrypt.
def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    return (
        salt
        + "$"
        + hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=1, maxmem=2**26
        ).hex()
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | sign_in | ###
### ----------- ###
# Returns a session, or raises Stop.
def sign_in(lab, password):
    with guard:  # one guess at a time
        if len(failures) == 5 and time.time() - failures[0] < 300:
            raise jobs.Stop("Too many wrong passwords. Wait five minutes")
        stored = lab.secrets.get("page_password", "")
        if not stored or not hmac.compare_digest(
            hash_password(password, stored.split("$")[0]), stored
        ):
            failures.append(time.time())
            print("sign-in: wrong password", flush=True)
            raise jobs.Stop("Wrong password")
        failures.clear()
        for k in [k for k, s in sessions.items() if s["until"] < time.time()]:
            del sessions[k]
        key = secrets.token_urlsafe(32)
        sessions[key] = {"until": time.time() + HOURS * 3600, "csrf": secrets.token_urlsafe(24)}
        return key

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | job_list | ###
### ------------ ###
# The jobs with their fields and choices, for the page.
def job_list(lab):
    ctx, out = lab.context(), []
    for j in lab.jobs().values():
        fields, unavailable = [], ""
        for f in j.fields:
            choices = [list(c) for c in f.choices(ctx)] if f.choices else None
            if f.skip_one and len(choices) < 2:
                continue
            if choices == []:
                unavailable = "Nothing to choose from right now"
            fields.append(
                {
                    "name": f.name,
                    "label": f.label,
                    "kind": f.kind,
                    "hint": f.hint,
                    "optional": f.optional,
                    "default": f.default(ctx) if callable(f.default) else f.default,
                    "choices": choices,
                }
            )
        out.append(
            {
                "id": j.id,
                "title": j.title,
                "area": j.area,
                "about": j.about,
                "fields": fields,
                "unavailable": unavailable,
                "hidden": j.hidden,
            }
        )
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Handler | ###
### ----------- ###
# Answers the browser. Only Nginx Proxy Manager may connect, and everything
# but the sign-in page needs a session.
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version, timeout, server_version, sys_version = "HTTP/1.1", 30, "lab", ""
    lab = None

    def log_message(self, form, *args):
        if self.command != "GET":
            print(form % args, flush=True)

    def send(self, code, body, kind="application/json", headers=()):
        data = (
            body
            if isinstance(body, bytes)
            else (json.dumps(body) if kind == "application/json" else body).encode()
        )
        self.send_response(code)
        for k, v in (
            ("Content-Type", kind + ("" if kind.startswith("image") else "; charset=utf-8")),
            ("Content-Length", str(len(data))),
            ("Cache-Control", "no-store"),
            ("Content-Security-Policy", CSP),
            ("X-Content-Type-Options", "nosniff"),
            ("Referrer-Policy", "same-origin"),
            *headers,
        ):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def session(self):
        m = re.search(r"(?:^|;\s*)lab=([\w-]+)", self.headers.get("Cookie", ""))
        s = sessions.get(m[1]) if m else None
        return s if s and s["until"] > time.time() else None

    def allowed(self):
        p = self.lab.settings["page"]
        if (
            self.client_address[0] in p["allow_from"]
            and self.headers.get("Host", "").split(":")[0] == p["host"]
        ):
            return True
        self.close_connection = True
        self.send(403, {"error": "Open this page through its own address"})
        return False

    def do_GET(self):
        self.guarded(self.get)

    def do_POST(self):
        self.guarded(self.post)

    def guarded(self, answer):
        try:
            answer()
        except ConnectionError:
            self.close_connection = True
        except Exception:
            traceback.print_exc()
            self.close_connection = True
            self.send(
                500, {"error": "The page hit a problem. The log has details: journalctl -u lab"}
            )

    def get(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.allowed():
            return
        for name, kind in STATIC.items():
            if path == f"/static/{name}":
                return self.send(200, (APP / "static" / name).read_bytes(), kind)
        if path == "/icon.png":  # a phone asks for it without signing in
            drawn = icon.png(icon.letter(page.title(self.lab.settings)))
            return self.send(200, drawn, "image/png")
        if path == "/app.json":  # makes a phone treat the page as an app
            return self.send(200, page.manifest(self.lab.settings), "application/manifest+json")
        if path == "/sw.js":  # here, because it may only act for pages next to it or below
            return self.send(200, (APP / "static/sw.js").read_bytes(), "text/javascript")
        s = self.session()
        if path == "/":
            if not s:
                return self.send(200, page.login(self.lab.settings), "text/html")
            return self.send(
                200,
                page.build((APP / "template/as-built.html").read_text(), self.lab, s["csrf"]),
                "text/html",
            )
        if not s:
            return self.send(401, {"error": "Sign in again"})
        if path == "/local/icons.svg":  # your own pictures, only for who is signed in
            own = ROOT / "local/icons.svg"
            return self.send(200, own.read_bytes() if own.exists() else b"<svg/>", "image/svg+xml")
        if path == "/api/state":
            return self.send(
                200,
                {
                    "status": self.lab.status(),
                    "jobs": job_list(self.lab),
                    "runs": self.lab.runs(),
                    "checking": self.lab.checking,
                    "minecraft": (
                        self.lab.settings["urls"].get("minecraft", "")
                        if modules.on(self.lab.settings, "minecraft")
                        else ""
                    ),
                    "extra": {
                        "icons": addons.merged("JOB_ICONS"),
                        "common": addons.every("COMMON"),
                    },
                    "now": int(time.time()),
                    "domain": self.lab.settings["domain"],
                },
            )
        if path == "/api/live":
            return self.send(200, live.read(self.lab.settings, self.lab.secrets, self.lab.facts()))
        views = {
            "/api/push": self.lab.phones,
            "/api/firewall": self.lab.firewall_view,
            "/api/tailscale": self.lab.tailscale_view,
            "/api/wifi": self.lab.wifi_view,
            "/api/plans": self.lab.plans_view,
            "/api/page": lambda: upgrade.news(self.lab.context()),
            "/api/code": lambda: editor.files(self.lab.root),
        }
        if path in views:
            return self.send(200, views[path]())
        if path.startswith("/api/dashboards"):
            try:
                ctx, url = self.lab.context(), path[16:]
                return self.send(200, boards.show(ctx, url) if url else boards.listing(ctx))
            except (jobs.Stop, ApiError) as x:
                return self.send(409, {"error": str(x)})
        if path == "/api/updates":
            found = updates.read(self.lab.state)
            rows = [{**r, "icon": logos.logo(r["name"], r["id"])} for r in found["rows"]]
            return self.send(200, {**found, "rows": rows, "running": updates.running.locked()})
        if path == "/api/guides":
            return self.send(200, (self.lab.root / "guides.json").read_bytes())
        if path.startswith("/api/previews/"):
            return self.send(
                200,
                self.lab.previews.get(path[14:])
                or {"state": "error", "error": "That preview was replaced by a newer one"},
            )
        if path.startswith("/api/runs/") and self.lab.run(path[10:]):
            r = self.lab.run(path[10:])
            return self.send(200, {**r, "left": max(0, int(r.get("ask_until", 0) - time.time()))})
        self.send(404, {"error": "Not found"})

    def post(self):
        size = self.headers.get("Content-Length", "")
        if not size.isdigit() or int(size) > (2**20 if self.session() else 65536):
            self.close_connection = True
            return self.send(400, {"error": "That request is not valid"})
        raw = self.rfile.read(int(size))
        if not self.allowed():
            return
        try:
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                raise ValueError
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.send(400, {"error": "That request is not valid"})
        path = urllib.parse.urlsplit(self.path).path
        try:
            if path == "/api/login":
                key = sign_in(self.lab, str(body.get("password", "")))
                return self.send(
                    200,
                    {},
                    headers=[
                        (
                            "Set-Cookie",
                            f"lab={key}; Path=/; Max-Age={HOURS * 3600}; HttpOnly; Secure; "
                            "SameSite=Strict",
                        )
                    ],
                )
            s = self.session()
            if not s:
                return self.send(401, {"error": "Sign in again"})
            if not hmac.compare_digest(self.headers.get("X-Csrf", "").encode(), s["csrf"].encode()):
                return self.send(403, {"error": "Reload the page and try again"})
            if path == "/api/logout":
                s["until"] = 0
                return self.send(200, {})
            if path == "/api/check":
                self.lab.check_later()
                return self.send(200, {})
            if path == "/api/lights/off":
                live.lights_off(self.lab.settings, self.lab.secrets, body.get("lights"))
                return self.send(200, {})
            if path.startswith("/api/dashboards/"):
                with self.lab.notes:
                    boards.change(self.lab.context(), path[16:], body)
                return self.send(200, {})
            if path == "/api/plans":
                return self.send(200, self.lab.change_plan(body))
            if path == "/api/code":
                return self.send(200, editor.check(self.lab.context(), body))
            if path == "/api/words":
                return self.send(200, editor.known(self.lab.context(), body))
            if path == "/api/updates":
                self.lab.look_later()
                return self.send(200, {})
            if path == "/api/page":
                return self.send(200, upgrade.news(self.lab.context(), now=True))
            if path == "/api/push":
                self.lab.change_phones(body, self.headers.get("User-Agent", ""))
                return self.send(200, {})
            if path == "/api/speed":
                self.lab.measure_later()
                return self.send(200, {})
            if path == "/api/apply":
                return self.send(200, {"run": self.lab.start(str(body.get("key", "")))})
            m = re.fullmatch(r"/api/jobs/([a-z-]+)", path)
            if m:
                return self.send(200, {"preview": self.lab.preview_later(m[1], body)})
            m = re.fullmatch(r"/api/runs/([0-9a-f-]+)/(undo|dismiss|keep|revert)", path)
            if m:
                getattr(self.lab, m[2])(m[1])
                return self.send(200, {})
            self.send(404, {"error": "Not found"})
        except (jobs.Stop, Busy, ApiError, roadmap.Wrong) as x:
            self.send(409, {"error": str(x)})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | clock | ###
### --------- ###
# Once a minute, take back unblocks whose hour is up.
def clock(lab):
    while True:
        wait = 60
        try:
            done = lab.end_allowances()
            if done:
                print("blocked again: " + ", ".join(done), flush=True)
        except Busy:
            pass
        except Exception as x:
            print(f"could not end an hour-long unblock: {lab.reason(x)}", flush=True)
            wait = 600
        time.sleep(wait)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | watch | ###
### --------- ###
# Every ten minutes, looks for what can break at any hour.
def watch(lab):
    while True:
        try:
            live.look_offsite(lab.settings)
        except Exception as x:
            print(f"could not look at the offsite backups: {lab.reason(x)}", flush=True)
        time.sleep(600)
        try:
            lab.look_again()
        except Busy:
            pass  # a job may well have stopped something on purpose
        except Exception as x:
            print(f"could not look for problems: {lab.reason(x)}", flush=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | code | ###
### -------- ###
# The Python files and when they last changed.
def code():
    return {
        (str(p), p.stat().st_mtime_ns)
        for folder in ("app", "local")
        for p in (ROOT / folder).glob("*.py")
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | new_code | ###
### ------------ ###
# Once the code on disk is not what runs, and no job is busy, stop. systemd
# starts the page again, with the new code.
def new_code(lab, started):
    while True:
        time.sleep(3)
        try:
            if code() != started:
                with lab.lock(wait=600):
                    print("the code changed, so the page restarts", flush=True)
                    os.kill(os.getpid(), signal.SIGTERM)
                    time.sleep(60)
        except (OSError, Busy):
            pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | main | ###
### -------- ###
# Starts the page. It ends when its own code changes, and systemd starts it
# again with the new version.
def main():
    started = code()
    lab = Handler.lab = Lab()
    lab.recover()
    host, port = (os.environ.get("LAB_LISTEN") or lab.settings["page"]["listen"]).rsplit(":", 1)
    server = http.server.ThreadingHTTPServer((host, int(port)), Handler)
    threading.Thread(target=clock, args=(lab,), daemon=True).start()
    threading.Thread(target=watch, args=(lab,), daemon=True).start()
    threading.Thread(target=new_code, args=(lab, started), daemon=True).start()
    print(f"listening on {host}:{port}", flush=True)
    server.serve_forever()
