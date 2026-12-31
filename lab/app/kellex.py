# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   kellex.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Minecraft through Kellex Server Manager
#              (https://github.com/Kellex01/kellex-minecraft-manager): its
#              worlds on Home, their jobs, and keeping Kellex itself up to
#              date. The container comes from rebuild/kellex.sh.
#
#   Known limitations
#     - Kellex can only be updated from here when it runs in the container of
#       rebuild/recipes.json.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, os, re, subprocess, time

import modules
from clients import ApiError, need, request
from jobkit import Field, Job, Plan, Step, Stop

SOURCE = "https://github.com/Kellex01/kellex-minecraft-manager"
GAMERTAG = r"[\w -]{1,32}"
_seen = {"until": 0, "worlds": [], "players": []}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# KELLEX'S WORLDS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | url | ###
### ------- ###
# Where Kellex is.
def url(settings):
    return settings.get("kellex", {}).get("url") or f"https://kellex.{settings['domain']}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Kellex | ###
### ---------- ###
# Kellex's own API. The key comes from Settings > Sign-in there.
class Kellex:
    def __init__(self, settings, secrets):
        self.url = url(settings)
        self.headers = {"Authorization": "Bearer " + need(secrets, "kellex_key")[0]}

    def call(self, method, path, body=None, timeout=20):
        return request(
            "Kellex", method, f"{self.url}/api/v1/servers{path}", self.headers, body, timeout
        )

    def servers(self, timeout=20):
        return self.call("GET", "", timeout=timeout)["servers"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | kellex | ###
### ---------- ###
# Kellex for a job, or the reason why there is none.
def kellex(ctx):
    if not ctx.secrets.get("kellex_key"):
        raise Stop(
            "Kellex has no key here yet. Make one that can manage under Settings > Sign-in in "
            "Kellex, then run: lab setup"
        )
    return Kellex(ctx.settings, ctx.secrets)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | choices | ###
### ----------- ###
# The worlds or players to pick from. The page asks for these each time it
# refreshes, so they are kept for half a minute and never hold it up.
def choices(ctx, what):
    if not ctx.secrets.get("kellex_key"):
        return []
    if time.time() > _seen["until"]:
        _seen.update(worlds=[], players=[])
        try:
            k = kellex(ctx)
            servers = k.servers(timeout=3)
            _seen["worlds"] = [
                (x["id"], x["name"] + (" (on now)" if x["running"] else "")) for x in servers
            ]
            may = {}
            for x in servers:
                if x["type"] == "bedrock":
                    for p in k.call("GET", f"/{x['id']}/allowlist", timeout=3)["players"]:
                        may.setdefault(p.lower(), (p, []))[1].append(x["name"])
            _seen["players"] = [
                (p, f"{p}: {', '.join(where)}") for _, (p, where) in sorted(may.items())
            ]
        except ApiError:
            pass
        _seen["until"] = time.time() + 30
    return _seen[what]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | saved | ###
### --------- ###
# When a world was last backed up, or 0.
def saved(x):
    if not x.get("last_backup"):
        return 0
    at = datetime.datetime.fromisoformat(x["last_backup"]).timestamp()
    return min(int(at), int(time.time()))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | worlds | ###
### ---------- ###
# The Minecraft part of Home, or None to leave it to the page's own.
def worlds(s, k, facts):
    if not k.get("kellex_key") or not modules.on(s, "kellex"):
        return None
    # Which name leads to a world depends on its port, not on what the world is called today.
    leads = {
        str(p): s.get("minecraft_join", {}).get(n, "")
        for n, p in s.get("minecraft_worlds", {}).items()
    }

    def one(x):
        job, label = ("stop-world", "Stop") if x["running"] else ("switch-world", "Start")
        return {
            "name": x["name"],
            "server": x["id"],
            "up": x["running"],
            "busy": x["busy"] or "",
            "version": x["version"] or "",
            "players": len(x["players"]),
            "who": x["players"],
            "most": int(x["max_players"] or 0),
            "join": leads.get(str(x["port"]), "") if x["type"] == "bedrock" else "",
            "saved": saved(x),
            "jobs": [{"id": job, "label": label, "values": {"world": x["id"]}}],
        }

    found = [one(x) for x in Kellex(s, k).servers()]
    return {
        "worlds": sorted(found, key=lambda w: (not w["up"], w["name"])),
        "detail": True,
        "url": url(s),
        "manager": "Kellex",
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | switch | ###
### ---------- ###
# Job: starts a world. Kellex stops the ones that can't run next to it.
def switch(ctx, v):
    k = kellex(ctx)
    said = k.call("GET", "")
    servers = {x["id"]: x for x in said["servers"]}
    new, on = servers[v["world"]], [x for x in servers.values() if x["running"]]
    if new["running"]:
        raise Stop(f"{new['name']} is already on")
    stay = [] if said["one_at_a_time"] else [x for x in on if x["port"] != new["port"]]
    on = [x for x in on if x not in stay]
    playing = [p for x in on for p in x["players"]]

    def do():
        k.call("POST", f"/{new['id']}/switch", {"warning_minutes": 1 if playing else 0})
        for _ in range(150):
            time.sleep(2)
            now = k.call("GET", f"/{new['id']}")["server"]
            if not now["busy"]:
                if not now["last_job"]["ok"]:
                    raise ApiError(now["last_job"]["said"])
                _seen["until"] = 0
                return f"{new['name']} is on"
        raise ApiError(f"Kellex is still switching after five minutes. Look there: {k.url}")

    warning = (
        [f"Playing now: {', '.join(playing)}. They get a warning one minute before."]
        if playing
        else []
    )
    if len(stay) > 1:
        warning.append(f"{len(stay)} others stay on. That may be more than the memory holds.")
    return Plan(
        [
            *(f"Save and stop {x['name']}" for x in on),
            f"Start {new['name']}",
            *(f"{x['name']} stays on" for x in stay),
        ],
        [Step("Switch worlds", do)],
        warning=" ".join(warning),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | stop | ###
### -------- ###
# Job: saves and stops a world.
def stop(ctx, v):
    k = kellex(ctx)
    x = next((x for x in k.servers() if x["id"] == v["world"]), None)
    if not x or not x["running"]:
        raise Stop("It is already off" if x else "Kellex has no such world any more")

    def do():
        k.call("POST", f"/{x['id']}/stop", timeout=120)
        for _ in range(60):
            if not k.call("GET", f"/{x['id']}")["server"]["running"]:
                _seen["until"] = 0
                return f"{x['name']} is off"
            time.sleep(2)
        raise ApiError(f"Kellex is still stopping it after two minutes. Look there: {k.url}")

    return Plan(
        [f"Save and stop {x['name']}"],
        [Step("Stop the world", do)],
        warning=(
            f"Playing now: {', '.join(x['players'])}. They are disconnected at once."
            if x["players"]
            else ""
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHO MAY JOIN
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | listed | ###
### ---------- ###
# Who may join a world, in small letters.
def listed(k, x):
    return [p.lower() for p in k.call("GET", f"/{x['id']}/allowlist")["players"]]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# The step that changes one world's list, and how to take it back.
def change(k, x, name, way, back, label):
    def send(what):
        k.call("POST", f"/{x['id']}/allowlist/{what}", {"name": name})
        _seen["until"] = 0

    return Step(label, lambda: send(way), lambda: send(back))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | allow | ###
### --------- ###
# Job: lets a player into every Bedrock world.
def allow(ctx, v):
    k, name = kellex(ctx), v["player"].strip()
    servers = [x for x in k.servers() if x["type"] == "bedrock"]
    if not servers:
        raise Stop("Kellex has no Bedrock server")
    missing = [x for x in servers if name.lower() not in listed(k, x)]
    if not missing:
        raise Stop(f"{name} may already join every world")
    return Plan(
        [f"Let {name} into {', '.join(x['name'] for x in missing)}"],
        [change(k, x, name, "add", "remove", f"Let {name} into {x['name']}") for x in missing],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | refuse | ###
### ---------- ###
# Job: takes a player off every list.
def refuse(ctx, v):
    k, name = kellex(ctx), v["player"]
    on = [x for x in k.servers() if x["type"] == "bedrock" and name.lower() in listed(k, x)]
    if not on:
        raise Stop(f"{name} is not on any list")
    playing = any(name.lower() == p.lower() for x in on for p in x["players"])
    return Plan(
        [f"Take {name} off the list of {', '.join(x['name'] for x in on)}"],
        [change(k, x, name, "remove", "add", f"Take {name} off {x['name']}") for x in on],
        warning=f"{name} is playing now, and can stay until they leave." if playing else "",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# KELLEX ITSELF
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | git | ###
### ------- ###
# Runs git in the copy that says what is new.
def git(ctx, *args):
    r = subprocess.run(
        ["git", "-C", str(ctx.state / "kellex.git"), *args],
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode:
        raise ApiError(f"git stopped: {r.stderr.strip()[-300:]}")
    return r.stdout.strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | ask | ###
### ------- ###
# Runs a step of rebuild/kellex.sh in the container.
def ask(ctx, step, timeout=900):
    recipe = ctx.code.read("rebuild/recipes.json").get("kellex")
    if not recipe:
        raise ApiError("rebuild/recipes.json does not say which container has Kellex")
    script = ctx.code.read("rebuild/kellex.sh")
    return ctx.remote.run(
        "proxmox", f"recipe {recipe['id']} {step}", script, timeout=timeout
    ).strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | compare | ###
### ----------- ###
# (the commit that runs, the newest one).
def compare(ctx):
    repo = ctx.state / "kellex.git"
    if not repo.exists():
        subprocess.run(["git", "init", "-q", "--bare", repo], check=True)
    git(ctx, "fetch", "-q", SOURCE, "+refs/heads/main:refs/heads/public")
    have = ask(ctx, "version")
    if not re.fullmatch(r"[0-9a-f]{40}", have):
        raise ApiError("Kellex's container does not say which version it runs")
    return have, git(ctx, "rev-parse", "refs/heads/public")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | row | ###
### ------- ###
# Kellex's line under Updates.
def row(ctx):
    have, new = compare(ctx)
    return {"version": have[:7], "latest": new[:7] if new != have else ""}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | update | ###
### ---------- ###
# Job: installs the newest Kellex. The recipe puts the old one back if that
# fails.
def update(ctx, v):
    have, new = compare(ctx)
    if have == new:
        raise Stop("Kellex already runs the newest version")
    try:
        news = git(ctx, "log", "-30", "--format=%s", f"{have}..{new}").splitlines()
    except ApiError:  # it came from somewhere else
        news = git(ctx, "log", "-5", "--format=%s", new).splitlines()
    servers = Kellex(ctx.settings, ctx.secrets).servers() if ctx.secrets.get("kellex_key") else []
    playing = [p for x in servers if x["running"] for p in x["players"]]
    return Plan(
        [
            *news,
            "Save and stop every world, update Kellex, and start the worlds that were on. "
            "About a minute",
        ],
        [
            Step("Update Kellex", lambda: ask(ctx, "update", 1800)),
            Step("Check it works", lambda: ask(ctx, "check")),
        ],
        warning=f"Playing now: {', '.join(playing)}. They are disconnected." if playing else "",
        after="If the update itself fails, the old version is put back by itself. Worlds and "
        "settings are never touched.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT THE PAGE GETS (see addons.py)
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

WORLD = Field("world", "World", kind="select", choices=lambda c: choices(c, "worlds"))
JOBS = [
    Job(
        "switch-world",
        "Start a Minecraft world",
        "Minecraft",
        "Starts a world, and stops the one on the same address.",
        switch,
        (WORLD,),
        hidden=True,
    ),
    Job(
        "stop-world",
        "Stop a Minecraft world",
        "Minecraft",
        "Saves it first.",
        stop,
        (WORLD,),
        hidden=True,
    ),
    Job(
        "allow-player",
        "Let a player in",
        "Minecraft",
        "Adds a gamertag to every Bedrock world.",
        allow,
        (Field("player", "Gamertag", GAMERTAG, hint="exactly as it shows in the game"),),
    ),
    Job(
        "refuse-player",
        "Remove a player",
        "Minecraft",
        "The list shows everyone who may join.",
        refuse,
        (Field("player", "Player", kind="select", choices=lambda c: choices(c, "players")),),
    ),
    Job(
        "update-kellex",
        "Update Kellex",
        "Minecraft",
        "Gets the newest version from GitHub.",
        update,
    ),
]
JOB_ICONS = {
    "switch-world": "blocks",
    "stop-world": "blocks",
    "allow-player": "user-check",
    "refuse-player": "trash-2",
    "update-kellex": "refresh-cw",
}
ICONS = {"kellex": "kellex", "kellex-itself": "kellex"}
COMMON = ["allow-player"]
LOGINS = [("kellex_key", "Kellex key that can manage, from its Sign-in settings", 40)]
PARTS = {"minecraft": worlds}
UPDATES = [("kellex-itself", "Kellex Server Manager", "update-kellex", {}, row)]
