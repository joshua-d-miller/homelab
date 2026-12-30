# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   collect.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Reads each system and keeps only the fields listed here.
#              Passwords, keys and hashes are never copied.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import ipaddress, re
import xml.etree.ElementTree as ET

import modules

from clients import ApiError, HomeAssistant, NPM, Omada, OPNsense, Proxmox, Tailscale

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | text | ###
### -------- ###
# The text at a path in the XML, or a default.
def text(node, path, default=""):
    return (node.findtext(path) or default).strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | split | ###
### --------- ###
# Splits a list that OPNsense writes with commas or line breaks.
def split(value):
    return [v.strip() for v in value.replace("\n", ",").split(",") if v.strip()]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | section | ###
### ----------- ###
# A part of the config that has to be there.
def section(root, path):
    node = root.find(path)
    if node is None:
        raise ApiError(f"the OPNsense config has no {path} section; its layout may have changed")
    return node

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | names_of | ###
### ------------ ###
# The names of the tags in a node, such as the interfaces a setting is for.
def names_of(node):
    return sorted({c.tag for c in node}) if node is not None else []

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | subnet | ###
### ---------- ###
# 10.0.20.0/24 for an interface with a fixed address. The internet side is
# left blank, so a public address is never kept.
def subnet(interface):
    try:
        net = ipaddress.ip_interface(
            f"{text(interface, 'ipaddr')}/{text(interface, 'subnet')}"
        ).network
    except ValueError:
        return ""
    return str(net) if net.is_private and interface.tag != "wan" else ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | opnsense | ###
### ------------ ###
# What the page keeps of OPNsense's config: networks, rules, lists, names,
# reservations and the settings the checks look at.
def opnsense(xml):
    root = ET.fromstring(xml)
    tags = {text(v, "vlanif"): text(v, "tag") for v in root.findall("vlans/vlan")}
    interfaces = {
        n.tag: {
            "name": text(n, "descr", n.tag.upper()),
            "vlan": int(tags.get(text(n, "if")) or 0),
            "subnet": subnet(n),
        }
        for n in section(root, "interfaces")
        if n.find("if") is not None
    }

    rules = []
    for r in root.findall("OPNsense/Firewall/Filter/rules/rule"):
        rules.append(
            {
                "id": r.get("uuid"),
                "enabled": text(r, "enabled", "1") == "1",
                "sequence": int(text(r, "sequence", "0")),
                "interfaces": split(text(r, "interface")),
                "not_interfaces": text(r, "interfacenot") == "1",
                "action": text(r, "action", "pass"),
                "direction": text(r, "direction", "in"),
                "quick": text(r, "quick", "1") == "1",
                "version": text(r, "ipprotocol", "inet"),
                "protocol": text(r, "protocol", "any"),
                "source": text(r, "source_net", "any"),
                "source_not": text(r, "source_not") == "1",
                "source_port": text(r, "source_port"),
                "destination": text(r, "destination_net", "any"),
                "destination_not": text(r, "destination_not") == "1",
                "destination_port": text(r, "destination_port"),
                "description": text(r, "description"),
            }
        )
    rules.sort(key=lambda r: (r["sequence"], r["id"] or ""))

    aliases = {
        text(a, "name"): {
            "enabled": text(a, "enabled", "1") == "1",
            "type": text(a, "type"),
            "content": sorted(split(text(a, "content"))),
            "description": text(a, "description"),
        }
        for a in root.findall("OPNsense/Firewall/Alias/aliases/alias")
    }

    general = section(root, "OPNsense/freeradius/general")
    users = root.findall("OPNsense/freeradius/user/users/user")
    iot_users = [u for u in users if text(u, "vlan")]
    radius = {
        "enabled": text(general, "enabled") == "1",
        "assign_vlan": text(general, "vlanassign") == "1",
        "fallback": text(general, "fallbackvlan_enabled") == "1",
        "fallback_vlan": text(general, "fallbackvlan_id"),
        # Only whether passwords follow the "same as the MAC" pattern, never a password.
        "password_is_mac": bool(iot_users)
        and all(text(u, "password") == text(u, "username") for u in iot_users),
        "users": sorted(
            (
                {
                    "mac": text(u, "username"),
                    "name": text(u, "description"),
                    "vlan": text(u, "vlan"),
                    "enabled": text(u, "enabled", "1") == "1",
                }
                for u in users
            ),
            key=lambda u: u["mac"],
        ),
    }

    kea = section(root, "OPNsense/Kea/dhcp4")
    subnets = {s.get("uuid"): text(s, "subnet") for s in kea.findall("subnets/subnet4")}
    pools = sorted(p for s in kea.findall("subnets/subnet4") for p in split(text(s, "pools")) if p)
    reservations = sorted(
        (
            {
                "mac": text(r, "hw_address").lower().replace("-", ":"),
                "address": text(r, "ip_address"),
                "name": text(r, "description") or text(r, "hostname"),
                "subnet": subnets.get(text(r, "subnet"), ""),
            }
            for r in kea.findall("reservations/reservation")
        ),
        key=lambda r: [int(p) for p in r["address"].split(".") if p.isdigit()],
    )

    unbound = section(root, "OPNsense/unboundplus")
    hosts = sorted(
        (
            {
                "name": ".".join(p for p in (text(h, "hostname"), text(h, "domain")) if p),
                "address": text(h, "server"),
                "enabled": text(h, "enabled", "1") == "1",
                "description": text(h, "description"),
            }
            for h in unbound.findall("hosts/host")
        ),
        key=lambda h: h["name"],
    )
    lists = [
        {
            "name": text(b, "description"),
            "enabled": text(b, "enabled", "1") == "1",
            "types": sorted(split(text(b, "type"))),
            "urls": sorted(split(text(b, "lists"))),
            "blocked": sorted(split(text(b, "blocklists"))),
            "allowed": sorted(split(text(b, "allowlists"))),
        }
        for b in unbound.findall("dnsbl/blocklist")
    ]

    mdns = root.find("OPNsense/MDNSRepeater")
    forwards = [
        {"description": text(n, "descr"), "interfaces": split(text(n, "interface"))}
        for n in root.findall("nat/rule")
        if text(n, "disabled") != "1" and text(n, "nordr") != "1"
    ]
    upnp = [n for n in root.iter() if n.tag.lower() in ("miniupnpd", "upnp")]

    return {
        "interfaces": interfaces,
        "rules": rules,
        "old_rules": sum(r.find("disabled") is None for r in root.findall("filter/rule")),
        "aliases": aliases,
        "radius": radius,
        "subnets": subnets,
        "pools": pools,
        "reservations": reservations,
        "dns_names": hosts,
        "blocklists": lists,
        "mdns_blocklist": (
            split(text(mdns, "blocklist"))
            if mdns is not None and text(mdns, "enabled") == "1"
            else None
        ),
        "port_forwards": forwards,
        "upnp": any(
            text(e, ".") == "1" for n in upnp for e in n.iter() if e.tag in ("enable", "enabled")
        ),
        # Setting names only. A new one after an update shows up as a change, without its value.
        "setting_names": {
            "radius": names_of(general),
            "radius_user": sorted({t for u in users for t in names_of(u)}),
            "firewall_rule": sorted(
                {
                    t
                    for r in root.findall("OPNsense/Firewall/Filter/rules/rule")
                    for t in names_of(r)
                }
            ),
            "sections": sorted({n.tag for n in section(root, "OPNsense")}),
        },
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | network | ###
### ----------- ###
# What is kept of a Wi-Fi network. Never its password.
def network(s, group):
    return {
        "name": s["name"],
        "group": group,
        "enabled": s.get("ssidEnable", True),
        "hidden": not s["broadcast"],
        "bands": [b for bit, b in ((1, "2.4"), (2, "5"), (4, "6")) if s["band"] & bit],
        "guest": s["guestNetEnable"],
        "vlan": (
            (
                s.get("vlanId")
                or ((s.get("vlanSetting") or {}).get("customConfig") or {}).get("vlanId")
            )
            if s["vlanEnable"]
            else None
        ),
        "security": s["security"],
        "wpa": (s.get("pskSetting") or {}).get("versionPsk"),
        "pmf": s.get("pmfMode"),
        "roaming_11r": s.get("enable11r"),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | ports | ###
### --------- ###
# The ports of one switch.
def ports(api, d):
    r = api.get(f"{api.site}/switches/{'es/' if d.get('subtype') == 'es' else ''}{d['mac']}")
    return [
        {
            "port": p["port"],
            "name": p["name"],
            "on": p.get("status") != 0,
            "profile": p["profileId"],
            "profile_name": p.get("profileName") or "",
            "custom": bool(p.get("profileOverrideEnable")),
        }
        for p in sorted(r["portList"], key=lambda p: p["port"])
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | omada | ###
### --------- ###
# The Wi-Fi networks, devices, port profiles and devices waiting to be
# added.
def omada(api):
    networks = []
    for group in api.get(api.site + "/wireless-network/wlans"):
        base = f"{api.site}/wireless-network/wlans/{group['wlanId']}/ssids"
        for row in api.pages(base):
            # also holds the Wi-Fi password, which is not kept
            s = api.get(f"{base}/{row['ssidId']}")
            networks.append(network(s, group["name"]))
    aps, waiting = [], {}
    every = api.pages(api.site + "/devices")
    try:
        new = api.pages(api.site + "/grid/devices/pending")
    except ApiError:
        new = None  # this login may not look for new devices
    for d in [*every, *(new or [])]:
        if d.get("status") == 2:
            waiting[d["mac"]] = {
                "mac": d["mac"],
                "model": d.get("modelName") or d.get("model") or "",
                "type": d.get("type"),
                "address": d.get("ip") or "",
            }
    for d in every:
        if d.get("status") == 2:
            continue
        row = {
            "name": d.get("name"),
            "mac": d.get("mac"),
            "model": d.get("modelName") or d.get("model"),
            "type": d.get("type"),
            "address": d.get("ip"),
            "firmware": d.get("firmwareVersion"),
            "uplink": d.get("uplinkDeviceName") or "",
        }
        if d.get("type") == "ap":
            lb = api.get(f"{api.site}/aps/{d['mac']}/load-balance")
            # the names differ between Omada versions
            switches = {k: v for k, v in lb.items() if "enable" in k.lower()}
            if not switches:
                raise ApiError(
                    "Omada's load balancing answer has a new layout, so it can't be checked"
                )
            row["load_balancing"] = sorted(k for k, v in switches.items() if v)
        if d.get("type") == "switch":
            try:
                row["ports"] = ports(api, d)
            except (ApiError, KeyError) as e:
                row["ports_error"] = (
                    str(e) if isinstance(e, ApiError) else "Omada's list of ports has a new layout"
                )
        aps.append(row)
    try:
        profiles = (
            [{"id": p["id"], "name": p["name"]} for p in api.pages(api.site + "/lan-profiles")]
            if any("ports" in r for r in aps)
            else []
        )
    except (ApiError, KeyError):
        profiles = []
    return {
        "pending": (
            None
            if new is None and not waiting
            else sorted(waiting.values(), key=lambda d: d["mac"])
        ),
        "profiles": profiles,
        "networks": sorted(networks, key=lambda n: n["name"]),
        "devices": sorted(aps, key=lambda d: d["name"] or ""),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | card | ###
### -------- ###
# The network card of a container or VM: its MAC, its address, and whether
# Proxmox sets that ("fixed") or the router does. A VM does not say its address.
def card(api, g):
    kind = "lxc" if g["type"] == "lxc" else "qemu"
    path = f"/nodes/{g['node']}/{kind}/{g['vmid']}"
    try:
        net = api.get(f"{path}/config").get("net0", "")
        mac, ip = re.search(r"=((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})\b", net), re.search(
            r"\bip=([\d.]+)/", net
        )
        now = [
            i["inet"].partition("/")[0]
            for i in (
                (kind == "lxc" and not ip and g["status"] == "running")
                and api.get(f"{path}/interfaces")
                or []
            )
            if i["name"] == "eth0" and i.get("inet")
        ]
    except ApiError:  # one that is moving, say. The rest is still worth having
        return {}
    return {
        "mac": mac[1].lower() if mac else "",
        "address": ip[1] if ip else next(iter(now), ""),
        "fixed": bool(ip),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | proxmox | ###
### ----------- ###
# The containers and VMs, the backup jobs, and which guests are in none.
def proxmox(api):
    guests = [
        {
            "id": g["vmid"],
            "name": g.get("name"),
            "kind": {"qemu": "VM", "lxc": "LXC"}[g["type"]],
            "node": g["node"],
            "running": g["status"] == "running",
            "cores": g.get("maxcpu"),
            "memory_mb": g.get("maxmem", 0) // 2**20,
            "disk_gb": round(g.get("maxdisk", 0) / 2**30),
            **card(api, g),
        }
        for g in api.get("/cluster/resources?type=vm")
        if not g.get("template")
    ]
    hosts = [h for h in api.get("/cluster/status") if h["type"] == "node"]
    return {
        # The main one, which answers here, comes first.
        "hosts": [h["name"] for h in sorted(hosts, key=lambda h: (not h.get("local"), h["name"]))],
        "guests": sorted(guests, key=lambda g: g["id"]),
        "jobs": sorted(
            (
                {
                    "id": j.get("id"),
                    "schedule": j.get("schedule"),
                    "storage": j.get("storage"),
                    "enabled": j.get("enabled", 1) in (1, "1", True),
                }
                for j in api.get("/cluster/backup")
            ),
            key=lambda j: str(j["id"]),
        ),
        "not_backed_up": sorted(g["vmid"] for g in api.get("/cluster/backup-info/not-backed-up")),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | npm | ###
### ------- ###
# The websites and certificates in Nginx Proxy Manager.
def npm(api):
    certs = {
        c["id"]: {
            "name": c["nice_name"],
            "domains": c["domain_names"],
            "expires": str(c["expires_on"])[:10],
        }
        # also holds certificate files, which are not kept
        for c in api.call("GET", "certificates")
    }
    lists = {a["id"]: a["name"] for a in api.call("GET", "access-lists")}
    sites = [
        {
            "names": h["domain_names"],
            "target": f"{h['forward_scheme']}://{h['forward_host']}:{h['forward_port']}",
            "access_list": lists.get(h["access_list_id"], ""),
            "certificate": certs.get(h["certificate_id"], {}).get("name", ""),
            "certificate_id": h["certificate_id"],
            "enabled": bool(h["enabled"]),
        }
        for h in api.call("GET", "proxy-hosts")
    ]
    return {
        "certificates": {str(k): v for k, v in sorted(certs.items())},
        "sites": sorted(sites, key=lambda s: s["names"]),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | home_assistant | ###
### ------------------ ###
# The version, the HomeKit bridges and the updates that are waiting.
def home_assistant(api):
    states = {s["entity_id"]: s for s in api.get("/api/states")}
    entries = api.get("/api/config/config_entries/entry?domain=homekit")
    notify = [d["services"] for d in api.get("/api/services") if d["domain"] == "notify"]
    return {
        "version": api.get("/api/config")["version"],
        "phones": sorted(n for x in notify for n in x if n.startswith("mobile_app_")),
        "bridges": sorted(
            ({"title": e["title"], "state": e["state"]} for e in entries), key=lambda e: e["title"]
        ),
        "updates": sorted(
            (
                {
                    "id": k,
                    "name": s["attributes"].get("title")
                    or s["attributes"].get("friendly_name")
                    or k,
                    "installed": s["attributes"].get("installed_version"),
                    "latest": s["attributes"].get("latest_version"),
                }
                for k, s in states.items()
                if k.startswith("update.") and s["state"] == "on"
            ),
            key=lambda u: u["id"],
        ),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | tailscale | ###
### ------------- ###
# The access rules, as they are written.
def tailscale(api):
    return {"policy": api.policy().splitlines()}  # lines, so the history shows what changed

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | sources | ###
### ----------- ###
# Every system to read whose module is on. Tailscale only once it has a
# login.
def sources(settings, secrets):
    more = (
        {"tailscale": lambda: tailscale(Tailscale(settings, secrets))}
        if secrets.get("tailscale_client_id")
        else {}
    )
    every = {
        "opnsense": lambda: opnsense(OPNsense(settings, secrets, "view").config_xml()),
        "omada": lambda: omada(Omada(settings, secrets)),
        "proxmox": lambda: proxmox(Proxmox(settings, secrets)),
        "npm": lambda: npm(NPM(settings, secrets)),
        "home_assistant": lambda: home_assistant(HomeAssistant(settings, secrets)),
        **more,
    }
    return {k: read for k, read in every.items() if modules.on(settings, k)}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | label | ###
### --------- ###
# What to call one thing in the history.
def label(item):
    if isinstance(item, dict):
        for key in ("description", "name", "names", "mac", "title", "id"):
            if item.get(key):
                return str(item[key] if key != "names" else item[key][0])
    return str(item)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | differences | ###
### --------------- ###
# Plain sentences for what changed between two sets of facts.
def differences(old, new, path=""):
    if old == new:
        return []
    if isinstance(old, dict) and isinstance(new, dict):
        out = []
        for k in sorted(set(old) | set(new), key=str):
            here = f"{path} › {k}" if path else str(k)
            if k not in old:
                out.append(
                    f"{here}: added"
                    + (f" ({new[k]})" if not isinstance(new[k], (dict, list)) else "")
                )
            elif k not in new:
                out.append(f"{here}: removed")
            else:
                out += differences(old[k], new[k], here)
        return out
    if isinstance(old, list) and isinstance(new, list):
        key = next(
            (
                k
                for k in ("id", "mac", "name", "names", "title")
                if old + new
                and all(isinstance(i, dict) and i.get(k) for i in old + new)
                and all(len({str(i[k]) for i in side}) == len(side) for side in (old, new))
            ),
            None,
        )
        if key:
            a, b = {str(i[key]): i for i in old}, {str(i[key]): i for i in new}
            return (
                [f"{path}: added {label(b[k])}" for k in b if k not in a]
                + [f"{path}: removed {label(a[k])}" for k in a if k not in b]
                + [
                    d
                    for k in b
                    if k in a
                    for d in differences(a[k], b[k], f"{path} › {label(b[k])}")
                ]
            )
        return [f"{path}: added {label(i)}" for i in new if i not in old] + [
            f"{path}: removed {label(i)}" for i in old if i not in new
        ] or [f"{path}: order changed"]
    return [
        f"{path}: {old if old not in ('', None) else 'blank'} → "
        f"{new if new not in ('', None) else 'blank'}"
    ]
