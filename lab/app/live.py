"""Live numbers for Home. Each part comes from its own system, so one that is down says so instead of showing old data."""
import concurrent.futures, socket, time, urllib.parse

import netmap
from clients import ApiError, HomeAssistant, Omada, OPNsense, Proxmox

_cache, _trend, _registry = {"at": 0, "parts": {}}, {"at": 0, "rows": []}, {"at": 0, "entities": {}, "devices": {}}

# What each website is called on Home. "apps" in settings.json adds to this or replaces it, and comes first.
APPS = {"ha": ["Home Assistant", "Lights, TVs and automations"], "syncthing": ["Syncthing", "File sync"], "backups": ["Backrest", "Offsite backups"],
        "home": ["Homepage", "The old dashboard"], "proxmox": ["Proxmox", "Server and containers"], "firewall": ["OPNsense", "Firewall and DNS"],
        "omada": ["Omada", "Wi-Fi and switch"], "proxymanager": ["Proxy Manager", "Websites and certificates"]}
# Pictures are in static/icons.svg. A third value in "apps" picks another one: ["Docs", "Family documents", "book-open"]
ICONS = {"ha": "homeassistant", "syncthing": "syncthing", "backups": "database-backup", "home": "homepage", "proxmox": "proxmox", "firewall": "opnsense", "omada": "tplink",
         "proxymanager": "nginxproxymanager", "crafty": "blocks", "mcaccess": "user-check", "docs": "file-text", "photos": "image"}


def answers(host, port, seconds=3):
    """Milliseconds until it accepts a connection, or None."""
    start = time.monotonic()
    try:
        socket.create_connection((host, port), seconds).close()
        return round((time.monotonic() - start) * 1000)
    except OSError:
        return None


def internet(s, k, facts):
    # Several, so one that is down or blocked here doesn't look like an outage.
    for host in ("1.1.1.1", "8.8.8.8", "github.com"):
        ms = answers(host, 443)
        if ms is not None:
            return {"ms": ms}
    raise ApiError("nothing on the internet answers")


def firewall(s, k, facts):
    # No DNS totals here: polling them is what pushed OPNsense to 90% CPU.
    return {"leases": OPNsense(s, k, "jobs").call("kea/leases4/search", {"current": 1, "rowCount": 1})["total"]}


def wifi(s, k, facts):
    o, clients, page = Omada(s, k), [], 1
    while True:
        r = o.get(f"{o.site}/clients?page={page}&pageSize=100")
        clients, stat, page = clients + r["data"], r["clientStat"], page + 1
        if not r["data"] or len(clients) >= r["totalRows"]:
            break
    return {"wireless": stat["wireless"], "wired": stat["wired"], "six": stat["num6g"],
            "clients": [{"name": c.get("name") or c.get("hostName") or c.get("mac") or "Unnamed", "ip": c.get("ip") or "", "port": c.get("port"),
                         "at": c.get("apMac") or c.get("switchMac") or ""} for c in clients],
            # 0 is Omada's code for a device that is disconnected.
            "devices": [{"name": d.get("name") or d["mac"], "mac": d["mac"], "type": d.get("type") or "other", "model": d.get("modelName") or d.get("model") or "",
                         "uplink": d.get("uplinkDeviceMac") or "", "up": d.get("status") != 0} for d in o.pages(o.site + "/devices")]}


def server(s, k, facts):
    p = Proxmox(s, k)
    rows = p.get("/cluster/resources")
    node = next(r for r in rows if r["type"] == "node")
    guests = [r for r in rows if r["type"] in ("lxc", "qemu") and not r.get("template")]
    if time.time() - _trend["at"] > 300:
        _trend.update(at=time.time(), rows=[round(100 * r["cpu"], 1) for r in p.get(f"/nodes/{node['node']}/rrddata?timeframe=day") if r.get("cpu") is not None])
    return {"name": node["node"], "cpu": 100 * node["cpu"], "days": node.get("uptime", 0) // 86400, "trend": _trend["rows"],
            "memory": {"used": node["mem"], "of": node["maxmem"]},
            "disks": [{"name": r["storage"], "used": r["disk"], "of": r["maxdisk"]} for r in sorted(rows, key=lambda r: r.get("storage", "")) if r["type"] == "storage" and r.get("maxdisk")],
            "running": sum(g["status"] == "running" for g in guests), "guests": len(guests),
            "stopped": sorted(g.get("name", str(g["vmid"])) for g in guests if g["status"] != "running")}


def silent(states, name):
    """What is not responding, one line per device. Settings and diagnostics don't count: a device can work fine without them."""
    out = set()
    for x in states:
        entry = _registry["entities"].get(x["entity_id"], {})
        if x["state"] == "unavailable" and not entry.get("entity_category"):
            device = _registry["devices"].get(entry.get("device_id"), {})
            out.add(device.get("name_by_user") or device.get("name") or name(x))
    return sorted(out)


def house(s, k, facts):
    show, hide = s.get("dashboard", {}).get("show", []), s.get("dashboard", {}).get("hide", [])
    ha = HomeAssistant(s, k)
    if time.time() - _registry["at"] > 300:
        entities, devices = ha.ws({"type": "config/entity_registry/list"}, {"type": "config/device_registry/list"})
        _registry.update(at=time.time(), entities={e["entity_id"]: e for e in entities}, devices={d["id"]: d for d in devices})
    # Something hidden in Home Assistant is hidden here too, unless "show" asks for it.
    states = [x for x in ha.get("/api/states") if x["entity_id"] in show
              or x["entity_id"] not in hide and not _registry["entities"].get(x["entity_id"], {}).get("hidden_by")]
    name = lambda x: x["attributes"].get("friendly_name") or x["entity_id"]
    kind = lambda d: [x for x in states if x["entity_id"].startswith(d + ".")]
    by_id = {x["entity_id"]: x for x in states}
    return {"doors": [{"name": name(x), "state": x["state"]} for x in kind("cover") if x["attributes"].get("device_class") == "garage"],
            "climate": [{"name": name(x), "now": x["attributes"].get("current_temperature"), "target": x["attributes"].get("temperature"), "mode": x["state"]} for x in kind("climate")],
            "lights": sorted(name(x) for x in kind("light") if x["state"] == "on"),
            "tvs": [name(by_id[t]) for t in s["home_assistant"]["tvs"] if t in by_id and by_id[t]["state"] not in ("off", "standby", "unavailable", "unknown")],
            "show": [{"name": name(by_id[i]), "value": f"{by_id[i]['state']} {by_id[i]['attributes'].get('unit_of_measurement', '')}".strip().replace(" %", "%")} if i in by_id
                     else {"name": i, "value": "not in Home Assistant"} for i in show],
            "updates": sum(x["state"] == "on" for x in kind("update")), "silent": silent(states, name)}


def apps(s, k, facts):
    mine = s.get("apps", {})
    names, own = {**mine, **APPS, **mine}, s["page"]["host"]
    sites = [x for x in (facts["npm"] or {}).get("sites", []) if x["enabled"] and own not in x["names"] and "*" not in x["names"][0]]

    def one(x):
        to, short = urllib.parse.urlsplit(x["target"]), x["names"][0].removesuffix("." + s["domain"])
        title, about, *icon = names.get(short) or [short.replace("-", " ").capitalize(), ""]
        return {"id": short, "icon": icon[0] if icon else ICONS.get(short, "app-window"), "title": title, "about": about, "url": "https://" + x["names"][0], "up": answers(to.hostname, to.port or 443) is not None}
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        found = list(pool.map(one, sites))
    order = list(names)
    return sorted(found, key=lambda a: (order.index(a["id"]) if a["id"] in order else 99, a["title"]))


def minecraft(s, k, facts):
    return [{"name": n, "up": answers(s["minecraft_address"], p) is not None} for n, p in s.get("minecraft_worlds", {}).items()]


PARTS = {f.__name__: f for f in (internet, firewall, wifi, server, house, apps, minecraft)}


def read(settings, secrets, facts):
    if time.time() - _cache["at"] < 15:
        return _cache["parts"]
    with concurrent.futures.ThreadPoolExecutor(len(PARTS)) as pool:
        waiting, parts = {n: pool.submit(f, settings, secrets, facts) for n, f in PARTS.items()}, {}
        for n, w in waiting.items():
            try:
                parts[n] = {"data": w.result()}
            except Exception as e:
                parts[n] = {"error": str(e) if isinstance(e, ApiError) else "gave an unexpected answer"}
    try:
        parts["map"] = {"data": netmap.build(settings, facts, parts["wifi"].get("data"), parts["server"].get("data"))}
    except (KeyError, TypeError, ValueError) as e:
        parts["map"] = {"error": f"the map could not be drawn ({type(e).__name__}: {e})"}
    _cache.update(at=time.time(), parts=parts)
    return parts
