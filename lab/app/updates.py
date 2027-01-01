# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   updates.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Which version everything runs, what is waiting to be installed,
#              and the jobs that install it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import json, os, re, threading, time

import addons, live, modules, upgrade
from clients import ApiError, request
from jobkit import Field, Job, Plan, Step, Stop, hosts, snapshot

FILE = "updates.json"
# Apps from community-scripts.org, by the name of their container: where their releases are listed.
APPS = {
    "omada": "https://support.omadanetworks.com/en/download/software/omada-controller/",
    "homepage": "https://api.github.com/repos/gethomepage/homepage/releases/latest",
    "nginxproxymanager": "https://api.github.com/repos/NginxProxyManager/nginx-proxy-manager/releases/latest",
}
running, queued = threading.Lock(), threading.Lock()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | numbers | ###
### ----------- ###
# A version as numbers, so 2.10 counts as newer than 2.9.
def numbers(version):
    return [int(n) for n in re.findall(r"\d+", version)]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | newest | ###
### ---------- ###
# The newest version of an app, from the people who make it.
def newest(name):
    page = request(name, "GET", APPS[name], {"User-Agent": "Mozilla/5.0"}, raw=True).decode(
        errors="replace"
    )
    if APPS[name].startswith("https://api.github.com/"):
        return json.loads(page)["tag_name"].removeprefix("v")
    found = re.findall(
        r"https://static\.tp-link\.com/upload/software/[^\"]*_v([\d.]+)_linux_x64[^\"]*\.deb", page
    )
    if not found:
        raise ApiError(
            "TP-Link's download page has a new layout, so the newest version is not known"
        )
    return max(found, key=numbers)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | app | ###
### ------- ###
# The app in a container: (installed, newest), or None when it has no update
# command of its own.
def app(ctx, number, name):
    have = ctx.remote.run("proxmox", f"app {number} {name}").strip() if name in APPS else ""
    return (have, newest(name)) if have else None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | waits | ###
### --------- ###
# Whether an update is waiting.
def waits(pair):
    return pair is not None and numbers(pair[1]) > numbers(pair[0])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | firmware | ###
### ------------ ###
# What OPNsense says about itself. With look, it asks its update server
# first.
def firmware(ctx, look=True):
    try:
        s = ctx.opnsense.call("core/firmware/status", {} if look else None, 600 if look else 120)
    except ApiError as e:
        if getattr(e, "code", 0) == 403:
            raise ApiError(
                "OPNsense does not let the page read its version. Give the lab-jobs user the "
                "privilege 'System: Firmware'"
            ) from None
        raise
    if "product" not in s:  # it answers like this while it is starting
        raise ApiError(s.get("status_msg") or "OPNsense does not know its own version right now")
    # still busy with an earlier look. It says "none", as if nothing were waiting
    if look and s["product"].get("product_check") is None:

        def done():
            s = firmware(ctx, look=False)
            return s if s["product"].get("product_check") is not None else None

        try:
            return ctx.wait("OPNsense looking for updates", done, 10)
        except Stop as e:
            raise ApiError(str(e)) from None
    return s

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | release | ###
### ----------- ###
# OPNsense calls itself 26.7.11p3, but its package 26.7.11_3.
def release(packages):
    return (packages.get("opnsense") or {}).get("new", "").replace("_", "p")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | opnsense_row | ###
### ---------------- ###
# OPNsense's version and updates.
def opnsense_row(ctx):
    s = firmware(ctx)
    if s["status"] == "error":
        raise ApiError(s["status_msg"])
    more = s.get("all_packages") or {}
    out = {
        "version": s["product"]["product_version"],
        "waiting": len(more) + len(s.get("all_sets") or {}),
    }
    if s["status"] == "upgrade":
        return {**out, "latest": s.get("upgrade_major_version") or "a new major version", "job": ""}
    return {**out, "latest": release(more)}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | proxmox_row | ###
### --------------- ###
# Proxmox's version and updates, on the main host or another one.
def proxmox_row(ctx, host=""):
    node = host or next(iter(hosts(ctx)), "") or ctx.proxmox.get("/nodes")[0]["node"]
    return {
        "version": ctx.proxmox.get(f"/nodes/{node}/status")["pveversion"].split("/")[1],
        "waiting": len(
            ctx.remote.run("proxmox", f"host-pending {host}".strip(), timeout=600)
            .strip()
            .splitlines()
        ),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------------- ###
### | home_assistant_row | ###
### ---------------------- ###
# Home Assistant's version and update.
def home_assistant_row(ctx):
    s = ctx.ha.get(f"/api/states/{ctx.settings['home_assistant']['update']}")
    a = s["attributes"]
    return {
        "version": a.get("installed_version") or "",
        "latest": a.get("latest_version") or "" if s["state"] == "on" else "",
        "waiting": int(s["state"] == "on"),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | container_row | ###
### ----------------- ###
# The version of a container's app, and how many Debian updates wait.
def container_row(ctx, number, name):
    pair = app(ctx, number, name)
    return {
        "unknown": name in APPS and not pair,
        "version": pair[0] if pair else "",
        "latest": pair[1] if waits(pair) else "",
        "waiting": len(
            ctx.remote.run("proxmox", f"pending {number}", timeout=600).strip().splitlines()
        ),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | read | ###
### -------- ###
# What the last look found.
def read(state):
    try:
        return json.loads((state / FILE).read_text())
    except FileNotFoundError:
        return {"at": 0, "rows": []}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | save | ###
### -------- ###
def save(state, found):
    tmp = state / f".updates.{os.getpid()}.{threading.get_ident()}"
    tmp.write_text(json.dumps(found))
    os.replace(tmp, state / FILE)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | settle | ###
### ---------- ###
# Nothing waits any more for this one. Says so right away, because a new look
# takes minutes.
def settle(state, key):
    found = read(state)
    for row in found["rows"]:
        if row["id"] == key:
            row.update(version=row["latest"] or row["version"], waiting=0, latest="", error="")
    save(state, found)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | broken | ###
### ---------- ###
# Raises an ApiError. Lets a lambda do it.
def broken(why):
    raise ApiError(why)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | look | ###
### -------- ###
# Ask everything. Takes a few minutes, because each container fetches its
# list of packages, so each answer is saved as it comes. One look at a time.
# One more waits for it, because what the first saw may be from before an
# update. The page goes on with a look that a restart cut off.
def look(ctx):
    if not queued.acquire(blocking=False):
        return
    running.acquire()
    queued.release()
    try:
        extra = {j.id: j for j in addons.every("JOBS")}
        hidden = set(extra) - set(modules.jobs(ctx.settings, extra))
        every = [
            ("opnsense", "OPNsense", "update-opnsense", {}, lambda: opnsense_row(ctx)),
            ("proxmox", "Proxmox", "update-proxmox", {}, lambda: proxmox_row(ctx)),
            *(
                (
                    f"proxmox-{h}",
                    f"Proxmox on {h}",
                    "update-proxmox",
                    {"host": h},
                    lambda h=h: proxmox_row(ctx, h),
                )
                for h in hosts(ctx)[1:]
            ),
        ]
        every += (
            [("home_assistant", "Home Assistant", "update-ha", {}, lambda: home_assistant_row(ctx))]
            if modules.on(ctx.settings, "home_assistant")
            else []
        )
        every += [
            ("page", "This page", "update-page", {}, lambda: upgrade.row(ctx)),
            *(
                (*u[:4], lambda u=u: u[4](ctx))
                for u in addons.every("UPDATES")
                if u[2] not in hidden
            ),
        ]
        every += [
            (name, name, "", {}, lambda e=e: broken(e)) for name, e in addons.problems.items()
        ]
        every += [
            (
                str(g["id"]),
                g["name"],
                "update-container",
                {"container": str(g["id"])},
                lambda g=g: container_row(ctx, g["id"], g["name"]),
            )
            for g in (ctx.facts.get("proxmox") or {}).get("guests", [])
            if g["kind"] == "LXC" and g["running"] and g["id"] != ctx.settings["proxmox"]["own_id"]
        ]
        keys = [u[0] for u in every]
        found = read(ctx.state)
        found["rows"] = [r for r in found["rows"] if r["id"] in keys]
        save(ctx.state, {**found, "unfinished": True})
        for key, name, job, values, ask in every:
            row = {
                "id": key,
                "name": name,
                "job": job,
                "values": values,
                "version": "",
                "latest": "",
                "waiting": 0,
                "error": "",
                "unknown": False,
            }
            try:
                row.update(ask())
            except Exception as e:
                old = {r["id"]: r for r in read(ctx.state)["rows"]}
                row["version"] = old.get(key, {}).get("version", "")
                row["error"] = (
                    str(e)
                    if isinstance(e, ApiError)
                    else f"its answer was not as expected ({type(e).__name__}: {e})"
                )
            found = read(ctx.state)
            rows = {r["id"]: r for r in found["rows"]} | {key: row}
            found["rows"] = [rows[k] for k in keys if k in rows]
            save(ctx.state, found)
        save(ctx.state, {"at": int(time.time()), "rows": found["rows"]})
    finally:
        running.release()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | update_opnsense | ###
### ------------------- ###
# Job: updates OPNsense, with a snapshot to go back to.
def update_opnsense(ctx, v):
    s = firmware(ctx, look=False)
    # it forgets when it restarts. Looking can take minutes, too long for a preview
    if s["product"].get("product_check") is None:
        raise Stop(
            "OPNsense has not looked for updates since it started. Press 'Look now' on Home, "
            "under Versions and updates"
        )
    old, packages = s["product"]["product_version"], s.get("all_packages") or {}
    if s["status"] == "none":
        raise Stop(
            f"OPNsense {old} was up to date when it last looked. To look again, press 'Look now' "
            "on Home"
        )
    if s["status"] == "upgrade":
        raise Stop(
            "The only update waiting is a new major version. Read its release notes and start "
            "that one in OPNsense, under System → Firmware"
        )
    if s["status"] != "update":
        raise Stop(s["status_msg"])
    new, vm = release(packages) or old, ctx.settings["proxmox"].get("firewall_id", 100)

    def install():
        # The list in the preview can be from last night. OPNsense installs what is newest now.
        now = firmware(ctx)
        new = release(now.get("all_packages") or {}) or now["product"]["product_version"]
        ctx.opnsense.call("core/firmware/update", {})
        time.sleep(ctx.poll)
        seen = []

        def over():
            seen.append(ctx.opnsense.call("core/firmware/upgradestatus")["status"])
            # A restart clears its log, which it reports as an error.
            return (
                seen[-1]
                if seen[-1] in ("done", "reboot") or (seen[-1] == "error" and "running" in seen)
                else ""
            )

        def gone():
            try:
                firmware(ctx, look=False)
            except ApiError:
                return True

        if ctx.wait("The update finishing", over, 60) == "reboot":
            ctx.wait("OPNsense restarting", gone, 10)
        ctx.wait(
            f"OPNsense coming back as {new}",
            lambda: firmware(ctx, look=False)["product"]["product_version"].replace("_", "p")
            == new,
            20,
        )
        return f"now {new}"

    def works():
        return (
            "the internet answers in "
            f"{ctx.wait('The internet coming back', lambda: live.internet(ctx.settings, ctx.secrets, ctx.facts), 5)['ms']} "
            "ms"
        )

    first, last = snapshot(ctx, vm)
    return Plan(
        [
            (
                f"Update OPNsense from {old} to {new}"
                if new != old
                else f"Update parts of OPNsense {old}"
            ),
            f"Install {len(packages)} package{'s' * (len(packages) != 1)}"
            + (", then restart it" if s.get("status_reboot") == "1" else ""),
            "Take a snapshot of its VM first, and delete it once the internet is back",
            "If any of it fails, go back to the snapshot without asking",
        ],
        [first, Step("Install the update", install), Step("Check the internet", works), last],
        detail="\n".join(
            f"{n}: {p['old']} → {p['new']} ({p['reason']})" for n, p in packages.items()
        ),
        alone=True,
        warning="The internet, Wi-Fi sign-ins and names like this page's stop for several "
        "minutes. Do it when nobody minds. While the names are down, this page can look "
        "frozen. It keeps going.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | update_proxmox | ###
### ------------------ ###
# Job: installs the updates on a Proxmox host. The main one needs no name.
def update_proxmox(ctx, v):
    host = v.get("host", "")
    if host in hosts(ctx)[:1]:
        host = ""
    pending = ctx.remote.run("proxmox", f"host-pending {host}".strip(), timeout=600).strip()
    if not pending:
        raise Stop("Proxmox has no updates waiting")
    n = len(pending.splitlines())
    return Plan(
        [
            f"Install {n} update{'s' * (n > 1)} on the Proxmox host {host}".strip(),
            "Nothing is restarted. The last step says whether a restart is needed",
        ],
        [
            Step(
                "Install the updates",
                lambda: ctx.remote.run(
                    "proxmox", f"host-upgrade {host}".strip(), timeout=3600
                ).strip(),
            )
        ],
        detail=pending,
        warning="There is no undo for the host itself. Everything runs on it, so make sure last "
        "night's backup worked.",
    )

JOBS = [
    Job(
        "update-opnsense",
        "Update OPNsense",
        "Updates",
        "Snapshot, update, check the internet, or go back.",
        update_opnsense,
    ),
    Job(
        "update-proxmox",
        "Update Proxmox",
        "Updates",
        "The host's own updates, without a restart.",
        update_proxmox,
        (
            Field(
                "host",
                "Proxmox host",
                kind="select",
                choices=lambda c: [(h, h) for h in hosts(c)],
                optional=True,
                skip_one=True,
            ),
        ),
    ),
]
