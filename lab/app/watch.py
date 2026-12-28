# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   watch.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Checks what can break at any hour: backups, disks, servers,
#              websites, access points and switches. They run with the other
#              checks, and every ten minutes on their own.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import live
from clients import Proxmox
from rules import Broken, Unknown, fact

FULL = 90  # percent of a disk
WORN = 10  # percent of an SSD's life that is left
IDS = {"fresh-backups", "disks", "started", "websites", "wifi-up"}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | bad | ###
### ------- ###
# Stops with what is wrong, or returns what to say when nothing is.
def bad(problem, found, good):
    if found:
        raise Broken(f"{problem}: " + ", ".join(found))
    return good

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | checks | ###
### ---------- ###
# The checks, with the logins they need. They read the same parts as Home,
# but none of OPNsense, which is slow to answer.
def checks(secrets):
    def part(name, facts, s):
        return live.shown(name, live.PARTS[name], s, secrets, facts)

    def fresh_backups(facts, s):
        fact(facts, "proxmox")  # without it, no backup would be found
        rows = part("backups", facts, s)
        old = [r["name"] + (f" ({r['note']})" if r["note"] else "") for r in rows if not r["ok"]]
        return bad("not recent", old, f"all {len(rows)} are recent")

    def disks(facts, s):
        host, found = part("server", facts, s), []
        others = [h for h in host.get("others", []) if h["up"]]
        for h in (host, *others):
            on = f" on {h['name']}" if others else ""
            found += [
                f"{d['name']}{on} is {100 * d['used'] / d['of']:.0f}% full"
                for d in h["disks"]
                if 100 * d["used"] / d["of"] >= FULL
            ]
            for d in Proxmox(s, secrets).get(f"/nodes/{h['name']}/disks/list"):
                name = (d.get("model") or d["devpath"]) + on
                # Many USB sticks and controllers report nothing, which is no problem.
                if str(d.get("health") or "UNKNOWN").upper() not in ("PASSED", "OK", "UNKNOWN"):
                    found.append(f"{name} reports {d['health']}")
                if str(d.get("wearout")).isdigit() and int(d["wearout"]) < WORN:
                    found.append(f"{name} has {d['wearout']}% of its life left")
        return bad("look at these", found, "healthy, with room left")

    def started(facts, s):
        api = Proxmox(s, secrets)
        off = [h["name"] for h in part("server", facts, s).get("others", []) if not h["up"]]
        down = [f"the whole host {name}" for name in off]
        for g in api.get("/cluster/resources?type=vm"):
            if g["status"] != "running" and not g.get("template") and g["node"] not in off:
                about = api.get(f"/nodes/{g['node']}/{g['type']}/{g['vmid']}/config")
                if str(about.get("onboot")) == "1":
                    down.append(f"{g['vmid']} {g.get('name', '')}")
        return bad("stopped", down, "everything that starts with the server is running")

    def websites(facts, s):
        fact(facts, "npm")
        sites = part("apps", facts, s)
        return bad(
            "no answer from", [a["title"] for a in sites if not a["up"]], f"all {len(sites)} answer"
        )

    def wifi_up(facts, s):
        devices = part("wifi", facts, s)["devices"]
        if not devices:
            raise Unknown("Omada listed no devices")
        return bad(
            "disconnected",
            [d["name"] for d in devices if not d["up"]],
            f"all {len(devices)} are up",
        )

    return [
        ("fresh-backups", "Backups are recent", fresh_backups),
        ("disks", "Disks are healthy and have room", disks),
        ("started", "Servers are running", started),
        ("websites", "Websites answer", websites),
        ("wifi-up", "Access points and switches are up", wifi_up),
    ]
