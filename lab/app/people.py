# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   people.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Who may sign in, and what the "family" kind of login may see
#              and do. The password from "lab setup" always works and may do
#              everything. The others are in people.json, next to the state,
#              with only a hash of their password.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import collections, hashlib, hmac, json, os, re, secrets, threading, time

from jobkit import Plan, Step, Stop

HOURS = 12
PASSWORD = r".{10,200}"
KINDS = {
    "family": "Family: sees that things work, lights, printer and Minecraft",
    "manager": "Manager: sees and does everything",
}
# The jobs of a family login, with the answers it does not get to pick. Everything that is not
# named here or in MAY is refused.
JOBS = {"unblock": {"how_long": "hour"}, "switch-world": {}, "stop-world": {}}
MAY = {
    "GET": r"/|/local/icons\.svg|/api/(state|live|previews/[\w-]+|runs/[0-9a-f-]+)",
    "POST": r"/api/(logout|password|lights/off|apply|jobs/[a-z-]+|runs/[0-9a-f-]+/(undo|dismiss|keep|revert))",
}
sessions, guard = {}, threading.Lock()
failures = collections.defaultdict(lambda: collections.deque(maxlen=5))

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
### -------- ###
### | read | ###
### -------- ###
# Everyone with a login of their own: {name: {"kind", "password"}}.
def read(state):
    try:
        return json.loads((state / "people.json").read_text())
    except FileNotFoundError:
        return {}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | write | ###
### --------- ###
# Saves them so that only the page can read the file.
def write(state, everyone):
    new = state / "people.json.new"
    new.unlink(missing_ok=True)
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(everyone, f, indent=1)
    os.replace(new, state / "people.json")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | known | ###
### --------- ###
# The name as it was written down, or None. Capitals don't matter.
def known(everyone, name):
    return next((n for n in everyone if n.lower() == name.lower()), None)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | login_of | ###
### ------------ ###
# (kind, password) of a login now. No name is the password of "lab setup".
def login_of(lab, name):
    if not name:
        return "manager", lab.secrets.get("page_password", "")
    who = read(lab.state).get(name, {})
    return who.get("kind", ""), who.get("password", "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | sign_in | ###
### ----------- ###
# Returns the key of a new session, or raises Stop.
def sign_in(lab, name, password):
    name, everyone = name.strip(), read(lab.state)
    if name.lower() == "lab":  # what the page called the only login before there were names
        name = ""
    name = known(everyone, name) if name else ""
    with guard:  # one guess at a time
        wrong = failures[name]  # every unknown name counts as the same one
        if len(wrong) == 5 and time.time() - wrong[0] < 300:
            raise Stop("Too many wrong passwords. Wait five minutes")
        stored = login_of(lab, name)[1] if name is not None else ""
        # An unknown name takes as long as a wrong password, and gets the same answer.
        given = hash_password(password.strip(), stored.split("$")[0] or None)
        if not stored or not hmac.compare_digest(given, stored):
            wrong.append(time.time())
            print("sign-in: wrong password", flush=True)
            raise Stop("Wrong name or password" if everyone else "Wrong password")
        wrong.clear()
        for k in [k for k, s in sessions.items() if s["until"] < time.time()]:
            del sessions[k]
        key = secrets.token_urlsafe(32)
        sessions[key] = {
            "until": time.time() + HOURS * 3600,
            "csrf": secrets.token_urlsafe(24),
            "name": name,
            "password": stored,
        }
        return key

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | session | ###
### ----------- ###
# The session of a browser with what its login may do now, or None. A login
# that was removed or got another password is signed out at once.
def session(lab, cookie):
    m = re.search(r"(?:^|;\s*)lab=([\w-]+)", cookie)
    s = sessions.get(m[1]) if m else None
    if not s or s["until"] <= time.time():
        return None
    kind, password = login_of(lab, s["name"])
    if not password or password != s["password"]:
        return None
    s["family"] = kind != "manager"
    return s

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | new_password | ###
### ---------------- ###
# Someone changes their own password. This browser stays signed in, others
# don't.
def new_password(lab, s, old, new):
    if not s["name"]:
        raise Stop("The main password is changed with 'lab setup' in this page's container")
    new = new.strip()
    if not re.fullmatch(PASSWORD, new):
        raise Stop("The new password needs 10 characters or more")
    with guard:
        wrong = failures[s["name"]]
        if len(wrong) == 5 and time.time() - wrong[0] < 300:
            raise Stop("Too many wrong passwords. Wait five minutes")
        if not hmac.compare_digest(
            hash_password(old.strip(), s["password"].split("$")[0]), s["password"]
        ):
            wrong.append(time.time())
            raise Stop("The current password is not right")
        wrong.clear()
        everyone = read(lab.state)
        if everyone.get(s["name"], {}).get("password") != s["password"]:
            raise Stop("Your login was just changed. Sign in again")
        everyone[s["name"]]["password"] = s["password"] = hash_password(new)
        write(lab.state, everyone)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | may | ###
### ------- ###
# Whether a session may ask for this at all.
def may(s, method, path):
    return not s["family"] or bool(re.fullmatch(MAY[method], path))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | only_family | ###
### --------------- ###
# The live numbers a family login gets: whether things work, lights,
# printers and Minecraft. No addresses, names of servers or reasons.
def only_family(parts):
    def part(name, pick):
        p = parts.get(name, {"off": True})
        if p.get("off"):
            return p
        return (
            {"data": pick(p["data"])} if p.get("data") is not None else {"error": "Not answering"}
        )

    worlds = lambda d: {
        "worlds": d["worlds"],
        "detail": d["detail"],
        "manager": d.get("manager", ""),
        "url": "",
    }
    return {
        "internet": part("internet", lambda d: {"ms": d["ms"]}),
        "firewall": part("firewall", lambda d: {"leases": d["leases"]}),
        "wifi": part(
            "wifi",
            lambda d: {
                **{k: d[k] for k in ("wireless", "wired", "six")},
                "devices": [{"name": x["name"], "up": x["up"]} for x in d["devices"]],
            },
        ),
        "house": part(
            "house",
            lambda d: {
                **{k: d[k] for k in ("lights", "printers")},
                **dict.fromkeys(("doors", "climate", "show", "silent"), []),
                "updates": None,
            },
        ),
        "minecraft": part("minecraft", worlds),
        "sites": part("apps", lambda d: {"down": sum(not a["up"] for a in d)}),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# ADDING AND REMOVING
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | saving | ###
### ---------- ###
# The step that saves the logins, and puts the old ones back when undone.
def saving(ctx, label, change):
    old = read(ctx.state)

    def do():
        with guard:
            now = read(ctx.state)
            change(now)
            write(ctx.state, now)

    return Step(label, do, lambda: write(ctx.state, old))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | set_person | ###
### -------------- ###
# Job: gives someone a login, or changes it.
def set_person(ctx, v):
    everyone = read(ctx.state)
    if v["person"].lower() in ("lab", "manager"):
        raise Stop("That name belongs to the main password. Pick another one")
    name = known(everyone, v["person"]) or v["person"]
    old = everyone.get(name)
    if not old and not v["password"]:
        raise Stop(f"{name} has no login yet, so pick a password")
    if old and not v["password"] and old["kind"] == v["kind"]:
        raise Stop("Nothing is different")
    stored = hash_password(v["password"]) if v["password"] else old["password"]
    return Plan(
        [
            f"{'Change the login of' if old else 'Give a login to'} {name}",
            KINDS[v["kind"]],
            *(["The new password, and sign them out everywhere"] if old and v["password"] else []),
        ],
        [
            saving(
                ctx,
                "Save it",
                lambda now: now.update({name: {"kind": v["kind"], "password": stored}}),
            )
        ],
        after=f"{name} signs in on this same page, with that name and password.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | remove_person | ###
### ----------------- ###
# Job: takes a login away.
def remove_person(ctx, v):
    return Plan(
        [f"Take away the login of {v['person']}", "They are signed out everywhere at once"],
        [saving(ctx, "Remove it", lambda now: now.pop(v["person"], None))],
    )
