# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   netmap.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Works out the network map: what plugs into what, from Omada,
#              OPNsense and Proxmox, plus the parts only the owner knows.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import ipaddress

from logos import logo

MODES = {
    "bridge": "Bridge mode",
    "router": "Also a router (double NAT)",
    "modem": "Modem only",
    "ont": "Fiber terminal",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | networks | ###
### ------------ ###
# Each home network, the Wi-Fi names that lead to it, and its address range.
def networks(opnsense, omada):
    out = []
    for key, i in (opnsense or {}).get("interfaces", {}).items():
        if i.get("subnet"):
            wifi = [
                n["name"]
                for n in (omada or {}).get("networks", [])
                if n["enabled"] and (n["vlan"] or 0) == i["vlan"]
            ]
            out.append(
                {
                    "id": key,
                    "name": i["name"],
                    "vlan": i["vlan"],
                    "subnet": i["subnet"],
                    "wifi": wifi,
                    "devices": 0,
                }
            )
    return sorted(out, key=lambda n: n["vlan"])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | build | ###
### --------- ###
# wifi and server are the live parts from live.py, or None when that system
# did not answer.
def build(settings, facts, wifi, server):
    mine, nets = settings.get("network", {}), networks(facts["opnsense"], facts["omada"])
    ranges = [(ipaddress.ip_network(n["subnet"]), i) for i, n in enumerate(nets)]

    def net(address):
        try:
            return next((i for r, i in ranges if ipaddress.ip_address(address) in r), None)
        except ValueError:
            return None

    def node(name, kind, note="", up=True, **more):
        return {
            "name": name,
            "kind": kind,
            "note": note,
            "up": up,
            "clients": [],
            "children": [],
            **more,
        }

    on_server = next(
        (
            g
            for g in (facts["proxmox"] or {}).get("guests", [])
            if "opnsense" in (g["name"] or "").lower()
        ),
        None,
    )
    router = node("OPNsense", "router", f"Runs on {on_server['node']}" if on_server else "")
    clients, devices = (wifi or {}).get("clients", []), (wifi or {}).get("devices", [])
    by_mac = {d["mac"]: node(d["name"], d["type"], d["model"], d["up"]) for d in devices}
    switches = [d for d in devices if d["type"] == "switch"]
    for d in devices:
        above = by_mac.get(d["uplink"])
        if above is None and d["type"] == "ap" and len(switches) == 1:
            # Omada leaves the uplink blank for some wired access points
            above = by_mac[switches[0]["mac"]]
        elif (
            above is not None
            and next(x for x in devices if x["mac"] == d["uplink"])["type"] == "ap"
        ):
            by_mac[d["mac"]]["note"] += ", joined by Wi-Fi"
        (above or router)["children"].append(by_mac[d["mac"]])

    box = next((c for c in clients if c["ip"] == settings["proxmox_host"]), None)
    if server:
        others = server.get("others", [])
        for h in (server, *others):
            host = node(h["name"], "server", "Proxmox", h.get("up", True))
            host["clients"] = [
                {
                    "name": g["name"] or str(g["id"]),
                    "ip": "",
                    "net": None,
                    "icon": logo(g["name"], g["id"]),
                }
                for g in (facts["proxmox"] or {}).get("guests", [])
                if g["running"] and (not others or g["node"] == h["name"])
            ]
            (
                by_mac.get(box and box["at"])
                or (by_mac[switches[0]["mac"]] if len(switches) == 1 else router)
            )["children"].append(host)
    for c in clients:
        i = net(c["ip"])
        if i is not None:
            nets[i]["devices"] += 1
        # Containers and VMs share the server's switch port, and are already
        # listed under the server.
        if box and c["port"] and (c["at"], c["port"]) == (box["at"], box["port"]):
            continue
        by_mac.get(c["at"], router)["clients"].append({"name": c["name"], "ip": c["ip"], "net": i})
    every = {n["name"]: n for n in [router, *by_mac.values()]}
    for x in mine.get("extra", []):
        every.get(x.get("under"), router)["children"].append(
            node(x["name"], "other", x.get("note", ""))
        )
    top = node("Internet", "internet", mine.get("provider", ""))
    if mine.get("modem"):
        modem = node(mine["modem"], "modem", MODES.get(mine.get("modem_mode"), ""))
        top["children"], modem["children"] = [modem], [router]
    else:
        top["children"] = [router]
    for n in [router, *by_mac.values()]:
        n["clients"].sort(key=lambda c: (99 if c["net"] is None else c["net"], c["name"].lower()))
    return {
        "root": top,
        "networks": nets,
        "described": bool(mine.get("modem") or mine.get("provider")),
    }
