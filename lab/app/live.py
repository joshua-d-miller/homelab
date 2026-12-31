# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   live.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-28
#
#   Purpose:   Live numbers for Home. Each part comes from its own system, so
#              one that is down says so instead of showing old data.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import collections, concurrent.futures, datetime, json, os, pathlib, socket, time
import urllib.parse

import addons, modules, netmap, speed as speedtest
from clients import ApiError, Crafty, HomeAssistant, Omada, OPNsense, Proxmox, Remote

_cache, _trend, _registry = (
    {"at": 0, "parts": {}},
    {"at": 0, "rows": []},
    {"at": 0, "entities": {}, "devices": {}, "areas": {}},
)
_saved = {"until": 0, "rows": []}
STATE = pathlib.Path(os.environ.get("LAB_STATE") or "/var/lib/lab")

# What each website is called on Home. "apps" in settings.json adds to this or replaces
# it, and comes first.
APPS = {
    "ha": ["Home Assistant", "Lights, TVs and automations"],
    "syncthing": ["Syncthing", "File sync"],
    "backups": ["Backrest", "Offsite backups"],
    "home": ["Homepage", "The old dashboard"],
    "proxmox": ["Proxmox", "Server and containers"],
    "firewall": ["OPNsense", "Firewall and DNS"],
    "omada": ["Omada", "Wi-Fi and switch"],
    "proxymanager": ["Proxy Manager", "Websites and certificates"],
}
# Pictures are in static/icons.svg. A third value in "apps" picks another one: ["Docs",
# "Family documents", "book-open"]
ICONS = {
    "ha": "homeassistant",
    "syncthing": "syncthing",
    "backups": "database-backup",
    "home": "homepage",
    "proxmox": "proxmox",
    "firewall": "opnsense",
    "omada": "tplink",
    "proxymanager": "nginxproxymanager",
    "crafty": "blocks",
    "mcaccess": "user-check",
    "docs": "file-text",
    "photos": "image",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | answers | ###
### ----------- ###
# Milliseconds until it accepts a connection, or None.
def answers(host, port, seconds=3):
    start = time.monotonic()
    try:
        socket.create_connection((host, port), seconds).close()
        return round((time.monotonic() - start) * 1000)
    except OSError:
        return None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | internet | ###
### ------------ ###
# How long the internet takes to answer.
def internet(s, k, facts):
    # Several, so one that is down or blocked here doesn't look like an outage.
    for host in ("1.1.1.1", "8.8.8.8", "github.com"):
        ms = answers(host, 443)
        if ms is not None:
            return {"ms": ms}
    raise ApiError("nothing on the internet answers")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | firewall | ###
### ------------ ###
# How many devices have an address from the firewall.
def firewall(s, k, facts):
    # No DNS totals here: polling them is what pushed OPNsense to 90% CPU.
    return {
        "leases": OPNsense(s, k, "jobs").call("kea/leases4/search", {"current": 1, "rowCount": 1})[
            "total"
        ]
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | radios | ###
### ---------- ###
# How busy the air is on each band of one access point, in percent.
# Neighbors count too.
def radios(o, ap):
    r, out = o.get(f"{o.site}/aps/{ap['mac']}/radios"), []
    for field, band in (
        ("wp2g", "2.4 GHz"),
        ("wp5g", "5 GHz"),
        ("wp5g2", "5 GHz (second)"),
        ("wp6g", "6 GHz"),
    ):
        w = r.get(field) or {}
        parts = [w.get(x) for x in ("txUtil", "rxUtil", "interUtil")]
        busy = (
            min(100, sum(x or 0 for x in parts))
            if any(x is not None for x in parts)
            else w.get("busyUtil")
        )
        if busy is not None:
            out.append(
                {
                    "band": band,
                    "channel": str(w.get("actualChannel") or "").split("/")[0].strip(),
                    "busy": busy,
                    "others": w.get("interUtil"),
                }
            )
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | wifi | ###
### -------- ###
# Who is connected, how busy each access point is, and whether every device
# is up.
def wifi(s, k, facts):
    o, clients, page = Omada(s, k), [], 1
    while True:
        r = o.get(f"{o.site}/clients?page={page}&pageSize=100")
        clients, stat, page = clients + r["data"], r["clientStat"], page + 1
        if not r["data"] or len(clients) >= r["totalRows"]:
            break
    devices = o.pages(o.site + "/devices")
    load = []
    for d in devices:
        if d.get("type") == "ap" and d.get("status") != 0:
            try:
                load.append(
                    {
                        "name": d.get("name") or d["mac"],
                        "clients": sum(c.get("apMac") == d["mac"] for c in clients),
                        "radios": radios(o, d),
                    }
                )
            except ApiError as e:
                load.append(
                    {"name": d.get("name") or d["mac"], "clients": 0, "radios": [], "error": str(e)}
                )
    return {
        "load": load,
        "wireless": stat["wireless"],
        "wired": stat["wired"],
        "six": stat["num6g"],
        "clients": [
            {
                "name": c.get("name") or c.get("hostName") or c.get("mac") or "Unnamed",
                "ip": c.get("ip") or "",
                "port": c.get("port"),
                "at": c.get("apMac") or c.get("switchMac") or "",
            }
            for c in clients
        ],
        # 0 is Omada's code for a device that is disconnected.
        "devices": [
            {
                "name": d.get("name") or d["mac"],
                "mac": d["mac"],
                "type": d.get("type") or "other",
                "model": d.get("modelName") or d.get("model") or "",
                "uplink": d.get("uplinkDeviceMac") or "",
                "up": d.get("status") != 0,
            }
            for d in devices
        ],
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | server | ###
### ---------- ###
# Processor, memory, disks and guests of the Proxmox host. "others" has the
# same numbers for the other hosts of its cluster.
def server(s, k, facts):
    p = Proxmox(s, k)
    rows = p.get("/cluster/resources")
    main = next(iter((facts.get("proxmox") or {}).get("hosts", [])), "")
    nodes = sorted(
        (r for r in rows if r["type"] == "node"), key=lambda r: (r["node"] != main, r["node"])
    )
    guests = [r for r in rows if r["type"] in ("lxc", "qemu") and not r.get("template")]

    def numbers(node):
        return {
            "name": node["node"],
            "up": node.get("status") != "offline",
            "cpu": 100 * node.get("cpu", 0),
            "days": node.get("uptime", 0) // 86400,
            "memory": {"used": node.get("mem", 0), "of": node.get("maxmem", 0)},
            "disks": [
                {"name": r["storage"], "used": r["disk"], "of": r["maxdisk"]}
                for r in sorted(rows, key=lambda r: r.get("storage", ""))
                if r["type"] == "storage" and r.get("maxdisk") and r.get("node") == node["node"]
            ],
        }

    if time.time() - _trend["at"] > 300:
        _trend.update(
            at=time.time(),
            rows=[
                round(100 * r["cpu"], 1)
                for r in p.get(f"/nodes/{nodes[0]['node']}/rrddata?timeframe=day")
                if r.get("cpu") is not None
            ],
        )
    return {
        **numbers(nodes[0]),
        "trend": _trend["rows"],
        "others": [numbers(n) for n in nodes[1:]],
        "running": sum(g["status"] == "running" for g in guests),
        "guests": len(guests),
        "stopped": sorted(
            g.get("name", str(g["vmid"])) for g in guests if g["status"] != "running"
        ),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | entry | ###
### --------- ###
# What Home Assistant's registry knows about an entity.
def entry(x):
    return _registry["entities"].get(x["entity_id"], {})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | device | ###
### ---------- ###
# The device an entity belongs to.
def device(x):
    return _registry["devices"].get(entry(x).get("device_id"), {})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | room | ###
### -------- ###
# The room an entity is in.
def room(x):
    return _registry["areas"].get(entry(x).get("area_id") or device(x).get("area_id"), "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | silent | ###
### ---------- ###
# What is not responding, one line per device, and only when nothing on it
# answers. Settings and diagnostics don't count.
def silent(states, name, url):
    groups = {}
    for x in states:
        if not entry(x).get("entity_category"):
            groups.setdefault(device(x).get("id") or x["entity_id"], []).append(x)
    out = []
    for rows in groups.values():
        x = rows[0]
        if all(r["state"] == "unavailable" for r in rows):
            d = device(x)
            out.append(
                {
                    "name": d.get("name_by_user") or d.get("name") or name(x),
                    "room": room(x),
                    "from": entry(x).get("platform") or x["entity_id"].split(".")[0],
                    # Home Assistant marks what it only
                    # remembers, because the integration no
                    # longer provides it.
                    "left_over": all(r["attributes"].get("restored") for r in rows),
                    "entities": [r["entity_id"] for r in rows],
                    "url": (
                        f"{url}/config/devices/device/{d['id']}" if d else f"{url}/config/entities"
                    ),
                }
            )
    return sorted(out, key=lambda r: r["name"].lower())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | lights | ###
### ---------- ###
# Lights that are on, the longest first. Groups are left out, since the
# lights in them are listed.
def lights(states, name):
    every = [
        x
        for x in states
        if x["entity_id"].startswith("light.") and not x["attributes"].get("entity_id")
    ]
    count = collections.Counter(entry(x).get("device_id") for x in every)
    title = lambda x: (
        (device(x).get("name_by_user") or device(x).get("name") or name(x))
        if count[entry(x).get("device_id")] == 1
        else name(x)
    )
    on = sorted((x for x in every if x["state"] == "on"), key=lambda x: x.get("last_changed", ""))
    return [
        {
            "id": x["entity_id"],
            "name": title(x),
            "room": room(x),
            "since": x.get("last_changed", ""),
        }
        for x in on
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | lights_off | ###
### -------------- ###
# Turn off lights that Home lists as on. Nothing else can be reached this
# way.
def lights_off(settings, secrets, ids):
    listed = {
        l["id"] for l in (_cache["parts"].get("house", {}).get("data") or {}).get("lights", [])
    }
    ids = [i for i in ids if isinstance(i, str) and i in listed] if isinstance(ids, list) else []
    if not ids:
        raise ApiError("Those lights are no longer listed as on")
    HomeAssistant(settings, secrets).service("light/turn_off", {"entity_id": ids})
    _cache["at"] = 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | printers | ###
### ------------ ###
# Printers Home Assistant knows through IPP, with their ink. A sleeping
# printer keeps its last levels.
def printers(states, name):
    groups = {}
    for x in states:
        if entry(x).get("platform") == "ipp" and x["entity_id"].startswith("sensor."):
            groups.setdefault(entry(x).get("device_id"), []).append(x)
    out = []
    for rows in groups.values():
        d = device(rows[0])
        title = d.get("name_by_user") or d.get("name") or "Printer"
        status = next(
            (
                x
                for x in rows
                if "marker_type" not in x["attributes"]
                and x["attributes"].get("unit_of_measurement") != "%"
                and x["attributes"].get("device_class") != "timestamp"
            ),
            None,
        )
        ink = [
            {
                "name": name(x).removeprefix(title).strip() or name(x),
                "level": round(float(x["state"])),
            }
            for x in rows
            if x["attributes"].get("unit_of_measurement") == "%"
            and x["state"].replace(".", "", 1).isdigit()
        ]
        out.append(
            {
                "name": title,
                "state": status["state"] if status else "unknown",
                "ink": sorted(ink, key=lambda i: i["name"]),
            }
        )
    return sorted(out, key=lambda p: p["name"])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | house | ###
### --------- ###
# The house from Home Assistant: lights, doors, printers and what does not
# answer.
def house(s, k, facts):
    mine = s.get("dashboard", {})
    show, hide = mine.get("show", []), mine.get("hide", [])
    # Meross LAN repeats what HomeKit already provides, so it is left out unless the
    # setting says otherwise.
    skip = mine.get("hide_integrations", ["meross_lan"])
    ha = HomeAssistant(s, k)
    if time.time() - _registry["at"] > 300:
        entities, devices, areas = ha.ws(
            *({"type": f"config/{t}_registry/list"} for t in ("entity", "device", "area"))
        )
        _registry.update(
            at=time.time(),
            entities={e["entity_id"]: e for e in entities},
            devices={d["id"]: d for d in devices},
            areas={a["area_id"]: a["name"] for a in areas},
        )
    # Something hidden in Home Assistant is hidden here too, unless "show" asks for it.
    states = [
        x
        for x in ha.get("/api/states")
        if x["entity_id"] in show
        or x["entity_id"] not in hide
        and not entry(x).get("hidden_by")
        and entry(x).get("platform") not in skip
    ]
    name = lambda x: x["attributes"].get("friendly_name") or x["entity_id"]
    kind = lambda d: [x for x in states if x["entity_id"].startswith(d + ".")]
    by_id = {x["entity_id"]: x for x in states}
    return {
        "doors": [
            {"name": name(x), "state": x["state"]}
            for x in kind("cover")
            if x["attributes"].get("device_class") == "garage"
        ],
        "climate": [
            {
                "name": name(x),
                "now": x["attributes"].get("current_temperature"),
                "target": x["attributes"].get("temperature"),
                "mode": x["state"],
            }
            for x in kind("climate")
        ],
        "lights": lights(states, name),
        "tvs": [
            name(by_id[t])
            for t in s["home_assistant"]["tvs"]
            if t in by_id and by_id[t]["state"] not in ("off", "standby", "unavailable", "unknown")
        ],
        "show": [
            (
                {
                    "name": name(by_id[i]),
                    "value": f"{by_id[i]['state']} "
                    f"{by_id[i]['attributes'].get('unit_of_measurement', '')}".strip().replace(
                        " %", "%"
                    ),
                }
                if i in by_id
                else {"name": i, "value": "not in Home Assistant"}
            )
            for i in show
        ],
        "updates": sum(x["state"] == "on" for x in kind("update")),
        "silent": silent(states, name, ha.url),
        "printers": printers(states, name),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | apps | ###
### -------- ###
# Every website, and whether it answers.
def apps(s, k, facts):
    mine = s.get("apps", {})
    names, own = {**mine, **APPS, **mine}, s["page"]["host"]
    pictures = {**ICONS, **addons.merged("ICONS")}
    sites = [
        x
        for x in (facts["npm"] or {}).get("sites", [])
        if x["enabled"]
        and own not in x["names"]
        and "*" not in x["names"][0]
        and x["names"][0].removesuffix("." + s["domain"]) not in s.get("hidden_apps", [])
    ]

    def one(x):
        to, short = urllib.parse.urlsplit(x["target"]), x["names"][0].removesuffix(
            "." + s["domain"]
        )
        title, about, *icon = names.get(short) or [short.replace("-", " ").capitalize(), ""]
        return {
            "id": short,
            "icon": icon[0] if icon else pictures.get(short, "app-window"),
            "title": title,
            "about": about,
            "url": "https://" + x["names"][0],
            "up": answers(to.hostname, to.port or 443) is not None,
        }

    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        found = list(pool.map(one, sites))
    order = list(names)
    return sorted(
        found, key=lambda a: (order.index(a["id"]) if a["id"] in order else 99, a["title"])
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | minecraft | ###
### ------------- ###
# Each world, from Crafty when that is on and has a login here. Otherwise only
# whether it answers.
def minecraft(s, k, facts):
    names, join = {p: n for n, p in s.get("minecraft_worlds", {}).items()}, s.get(
        "minecraft_join", {}
    )
    basic = lambda: [
        {"name": n, "up": answers(s["minecraft_address"], p) is not None, "join": join.get(n, "")}
        for p, n in names.items()
    ]
    url = s.get("crafty", "") if modules.on(s, "crafty") else ""
    if not k.get("crafty_token") or not url:
        return {"worlds": basic(), "detail": False, "url": url}
    try:
        c, worlds = Crafty(s, k), []
        for x in c.get("/servers"):
            r = c.get(f"/servers/{x['server_id']}/stats")
            title = names.get(x.get("server_port")) or x["server_name"]
            worlds.append(
                {
                    "name": title,
                    "server": x["server_name"],
                    "up": bool(r.get("running")),
                    "version": r.get("version") if r.get("running") else "",
                    "players": r.get("online") or 0,
                    "most": r.get("max") or 0,
                    "world": r.get("world_name") or "",
                    "since": (
                        r.get("started")
                        if r.get("running") and str(r.get("started"))[:2] == "20"
                        else ""
                    ),
                    "updating": bool(r.get("updating")),
                    "crashed": bool(r.get("crashed")),
                    "join": join.get(title, ""),
                }
            )
        return {
            "worlds": sorted(worlds, key=lambda w: w["name"]),
            "detail": True,
            "url": url,
        }
    except (ApiError, KeyError, TypeError) as e:  # Crafty being down doesn't mean the worlds are
        return {
            "worlds": basic(),
            "detail": False,
            "url": url,
            "problem": str(e) if isinstance(e, ApiError) else "Crafty gave an unexpected answer",
        }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | stamp | ###
### --------- ###
# A date as text, in seconds.
def stamp(t):
    return int(datetime.datetime.fromisoformat(t).timestamp()) if t else 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | look_offsite | ###
### ---------------- ###
# Asks every place Backrest knows for its newest backup. A cloud is slow to
# answer, so this runs every six hours, and Home shows what it found.
def look_offsite(s):
    path = STATE / "offsite.json"
    was = json.loads(path.read_text()) if path.exists() else {"at": 0, "rows": []}
    failed = any(r["error"] for r in was["rows"])
    if not s.get("backup_folders") or not s.get("offsite", True):
        return path.unlink(missing_ok=True)
    if time.time() - was["at"] < (3600 if failed else 6 * 3600):
        return
    try:
        found = Remote(s, STATE).run("sync", "offsite", timeout=1200)
        rows = [json.loads(line) for line in found.splitlines()]
        error = "" if rows else "Backrest has no place to back up to"
    except (ApiError, ValueError) as e:
        rows, error = [], str(e)
    if error:
        rows = [{**r, "error": error} for r in was["rows"]] or [
            {"id": "Restic", "at": 0, "code": 0, "error": error}
        ]
    # A place that can't be reached for once still has what it had.
    before = {r["id"]: r for r in was["rows"]}
    rows = [
        {**before[r["id"]], "error": r["error"]} if r["error"] and r["id"] in before else r
        for r in rows
    ]
    new = path.with_suffix(".new")
    new.write_text(json.dumps({"at": int(time.time()), "rows": rows}))
    os.replace(new, path)
    _saved["until"] = 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | offsite | ###
### ----------- ###
# What look_offsite found: one line for each place, and one for the page's
# own code, which has your settings and lists in it.
def offsite():
    path = STATE / "offsite.json"
    rows = json.loads(path.read_text())["rows"] if path.exists() else []
    out = [
        {"name": f"{r['id']} (Restic)", "at": r["at"], "ok": r["at"] > 0, "note": r["error"]}
        for r in rows
    ]
    if out:
        code = max(r["code"] for r in rows)
        note = "" if code else "not found in any Restic backup"
        out.append({"name": "This page's code (Restic)", "at": code, "ok": code > 0, "note": note})
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | rebuilds | ###
### ------------ ###
# The data that a rebuild from the code puts back, saved every night: one line
# for all of it, as old as the oldest.
def rebuilds(facts):
    here = {g.get("name") for g in (facts.get("proxmox") or {}).get("guests", [])}
    code = {
        **json.loads((addons.ROOT / "rebuild/recipes.json").read_text()),
        **addons.recipes(addons.ROOT),
    }
    at = {
        p.name.removesuffix(".tgz.enc"): int(p.stat().st_mtime)
        for p in (STATE / "data").glob("*.tgz.enc")
    }
    want = [n for n, r in code.items() if n in here and not (r.get("starts_empty") and n not in at)]
    want += [n for n in ("opnsense", "homeassistant", "logins") if n in at]
    old = [
        (
            f"{n} was last saved on {time.strftime('%B %-d', time.localtime(at[n]))}"
            if n in at
            else f"{n} was never saved"
        )
        for n in want
        if time.time() - at.get(n, 0) > 50 * 3600
    ]
    return (
        [
            {
                "name": f"Data for rebuilds ({len(want)})",
                "at": min(at.get(n, 0) for n in want),
                "ok": not old,
                "note": ", ".join(old),
            }
        ]
        if want
        else []
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | backups | ###
### ----------- ###
# When each backup last finished. Read every ten minutes, since backups run
# once a day.
def backups(s, k, facts):
    if time.time() < _saved["until"]:
        return _saved["rows"]

    def proxmox():
        p, rows = Proxmox(s, k), []
        nodes = {g["node"] for g in (facts.get("proxmox") or {}).get("guests", [])}
        for node in sorted(nodes) or [""]:
            tasks = p.get(f"/nodes/{node}/tasks?typefilter=vzdump&limit=20") if node else []
            last = max(
                (t for t in tasks if t.get("endtime")), key=lambda t: t["endtime"], default=None
            )
            good = last and (
                last.get("status") == "OK" or str(last.get("status")).startswith("WARNINGS")
            )
            rows.append(
                {
                    "name": "Containers and VMs" + (f" on {node}" if len(nodes) > 1 else ""),
                    "at": last["endtime"] if last else 0,
                    "ok": bool(good),
                    "note": (
                        "" if good else str(last.get("status"))[:120] if last else "no backup found"
                    ),
                }
            )
        return rows

    def home_assistant():
        r = HomeAssistant(s, k).ws({"type": "backup/info"})[0]
        done, tried = stamp(r.get("last_completed_automatic_backup")), stamp(
            r.get("last_attempted_automatic_backup")
        )
        return [
            {
                "name": "Home Assistant",
                "at": done,
                "ok": done >= tried - 60 and done > 0,
                "note": "" if done >= tried - 60 else "the last try did not finish",
            }
        ]

    def folders():
        want, found = s.get("backup_folders", {}), {}
        if want:
            for line in Remote(s, STATE).run("sync", "ages").splitlines():
                folder, _, at = line.partition("\t")
                found[folder] = int(at) if at.isdigit() else 0
        return [
            {
                "name": label,
                "at": found.get(f, 0),
                "ok": found.get(f, 0) > 0,
                "note": "" if f in found else f"the folder {f} is not there",
            }
            for f, label in want.items()
        ]

    # What infra-backup could not save last night.
    def parts():
        told = STATE / "backup.txt"
        note = " ".join(told.read_text().split()) if told.exists() else ""
        return (
            [{"name": "Nightly backup", "at": told.stat().st_mtime, "ok": False, "note": note}]
            if note
            else []
        )

    rows, problem = [], False
    whole, data, away = "Full copies on the server", "Settings and data", "Offsite"
    for group, label, read_one in (
        (whole, "Containers and VMs", proxmox),
        *([(data, "Home Assistant", home_assistant)] if modules.on(s, "home_assistant") else []),
        (data, "Copies for offsite", folders),
        (data, "Data for rebuilds", lambda: rebuilds(facts)),
        (data, "Nightly backup", parts),
        (away, "Restic", offsite),
    ):
        try:
            rows += [{**r, "group": group} for r in read_one()]
        except (ApiError, KeyError, ValueError) as e:
            problem = True
            rows.append(
                {
                    "name": label,
                    "group": group,
                    "at": 0,
                    "ok": False,
                    "note": str(e) if isinstance(e, ApiError) else "gave an unexpected answer",
                }
            )
    for r in rows:
        if r["ok"] and time.time() - r["at"] > 50 * 3600:
            r.update(ok=False, note=r["note"] or "nothing new for two days")
    _saved.update(until=time.time() + (60 if problem else 600), rows=rows)
    return rows

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | speed | ###
### --------- ###
# The last speed tests.
def speed(s, k, facts):
    return {"running": speedtest.running.locked(), "rows": speedtest.read(STATE)[-30:]}

PARTS = {
    f.__name__: f
    for f in (internet, firewall, wifi, server, house, apps, minecraft, backups, speed)
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | shown | ###
### --------- ###
# One part of Home, from local/ when an addition brings its own.
def shown(name, part, *args):
    mine = addons.part(name, *args)
    return part(*args) if mine is None else mine

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | read | ###
### -------- ###
# Every part at once, kept for 15 seconds, so more open pages don't mean
# more questions.
def read(settings, secrets, facts):
    if time.time() - _cache["at"] < 15 and _cache.get("settings") == settings:
        return _cache["parts"]
    off = modules.off(settings, "live")
    with concurrent.futures.ThreadPoolExecutor(len(PARTS)) as pool:
        waiting, parts = {
            n: pool.submit(shown, n, f, settings, secrets, facts)
            for n, f in PARTS.items()
            if n not in off
        }, {n: {"off": True} for n in off}
        for n, w in waiting.items():
            try:
                parts[n] = {"data": w.result()}
            except Exception as e:
                parts[n] = {
                    "error": str(e) if isinstance(e, ApiError) else "gave an unexpected answer"
                }
    try:
        parts["map"] = {
            "data": netmap.build(
                settings, facts, parts["wifi"].get("data"), parts["server"].get("data")
            )
        }
    except (KeyError, TypeError, ValueError) as e:
        parts["map"] = {"error": f"the map could not be drawn ({type(e).__name__}: {e})"}
    _cache.update(at=time.time(), parts=parts, settings=settings)
    return parts
