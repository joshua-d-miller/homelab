# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   words.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   What the editor under Code can fill in: whole new entries, the
#              names of settings, and the values that make sense there. It
#              learns from the file itself, and adds what the page knows
#              about the house.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import json, re, secrets

import firewall, lists, tailnet
from adopt import KINDS
from clients import ApiError

# Every setting an entry can have, also when no entry has it yet. "" is the entry itself.
KEYS = {
    "opnsense/rules.json": {
        "": ("description", "enabled", "sequence", "interface", "filter"),
        "interface": ("interface", "invert"),
        "filter": ("action", "direction", "ip_protocol", "protocol", "source", "destination")
        + ("quick", "log"),
        "source": ("net", "port", "invert"),
        "destination": ("net", "port", "invert"),
    },
    "opnsense/lists.json": {"": ("name", "type", "content", "description", "enabled")},
    "opnsense/reservations.json": {"": ("address", "name", "subnet", "host")},
    "opnsense/sites.json": {"": ("title", "description")},
}
BY_NAME = (*KEYS, "opnsense/allowed.json", "opnsense/blocklists.json", "proxmox/containers.json")
# Different in every entry, so what others have is no help.
OWN = {"description", "title", "name", "address", "sequence", "id", "hostname", "host"}
HERE = "$0"  # where typing goes on

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | entry | ###
### --------- ###
# A new entry for the file, or "". It does what the button for it does, and a
# rule starts switched off.
def entry(ctx, file, old):
    net = ctx.facts.get("opnsense") or {}
    if file == "opnsense/rules.json":
        inside = [k for k, v in net.get("interfaces", {}).items() if v["vlan"]] or ["lan"]
        name, new = "rule-" + secrets.token_hex(4), {
            "description": HERE,
            "enabled": False,
            "filter": {
                "action": "block",
                "destination": {"net": "any"},
                "direction": "in",
                "ip_protocol": "inet46",
                "protocol": "any",
                "source": {"net": inside[0]},
            },
            "interface": {"interface": [inside[0]]},
            "sequence": max((r.get("sequence", 1) for r in old.values()), default=0) + 10,
        }
    elif file == "opnsense/lists.json":
        name, new = "New_List", {"content": [HERE], "name": "New_List", "type": "host"}
    elif file == "opnsense/reservations.json":
        nets = net.get("subnets", {})
        name, new = HERE, {"address": "", "name": "", "subnet": next(iter(nets), "")}
    elif file == "opnsense/sites.json":
        name, new = HERE, {"description": "", "title": ""}
    elif file == "opnsense/allowed.json":
        name, new = HERE, {}
    else:
        return ""
    text = json.dumps({name: new}, indent=2)
    return text[2:-2]  # without the brackets around it, and the line break inside them

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | known | ###
### --------- ###
# {setting: [[value, what it is]]} that the page knows for a file.
def known(ctx, file):
    net = ctx.facts.get("opnsense") or {"interfaces": {}, "aliases": {}, "subnets": {}}
    pairs = lambda d: [[k, v] for k, v in d.items()]
    if file == "opnsense/rules.json":
        return {
            "net": [
                [k, v]
                for k, v in firewall.ends(net)
                if not k.startswith("!") and k != firewall.TYPED
            ],
            "port": [
                [n, "List of ports"] for n, a in net["aliases"].items() if a["type"] == "port"
            ],
            "interface": [[k, v["name"]] for k, v in net["interfaces"].items()],
            "action": pairs(firewall.ACTIONS),
            "ip_protocol": pairs(firewall.VERSIONS),
            "protocol": pairs(firewall.PROTOCOLS),
            "direction": [["in", "Into the firewall"], ["out", "Out of the firewall"]],
        }
    if file == "opnsense/lists.json":
        return {"type": pairs(lists.KINDS), "content": [[n, "List"] for n in net["aliases"]]}
    if file == "opnsense/reservations.json":
        names = {v["subnet"]: v["name"] for v in net["interfaces"].values()}
        return {
            "subnet": [[k, f"{names.get(v, '')} {v}".strip()] for k, v in net["subnets"].items()]
        }
    if file == "tailscale/policy.hujson":
        return {
            "src": pairs({"*": "anyone", **tailnet.PEOPLE}),
            "dst": pairs({"*": "everything", **tailnet.PLACES}),
        }
    if file.endswith((".yaml", ".yml")):
        try:
            states, services = ctx.ha.get("/api/states"), ctx.ha.get("/api/services")
        except ApiError:
            return {}  # no names then, but the file can still be edited
        return {
            "*": [
                [s["entity_id"], s["attributes"].get("friendly_name") or ""]
                for s in sorted(states, key=lambda s: s["entity_id"])
            ]
            + [[f"{d['domain']}.{n}", "Action"] for d in services for n in d["services"]]
        }
    return {}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | learn | ###
### --------- ###
# Adds the settings and values that are in the file already.
def learn(x, keys, values, at=""):
    if isinstance(x, list):
        for y in x:
            learn(y, keys, values, at)
    elif isinstance(x, dict):
        for k, y in x.items():
            keys.setdefault(at, []).append(k)
            learn(y, keys, values, k)
    elif at not in OWN:
        values.setdefault(at, []).append([x, ""])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | blocks | ###
### ---------- ###
# The blocks of an OpenTofu file: (kind, name, text).
def blocks(text):
    return [
        (m[1], m[2], m[0])
        for m in re.finditer(r'(?ms)^resource "(\w+)" "([\w-]+)" \{\n.*?^\}\n?', text)
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | show | ###
### -------- ###
# Everything the editor can fill in for a file.
def show(ctx, file, text):
    keys, values, entries = {}, {}, []
    if file.endswith(".tf"):
        found, names = blocks(text), {k: w for k, w, _ in KINDS[file.split("/")[0]]}
        for kind, name, block in found:
            for k, v in re.findall(r"(?m)^\s+(\w+)\s*=\s*(.+)$", block):
                keys.setdefault(kind, []).append(k)
                if k not in OWN:
                    values.setdefault(k, []).append([v.strip(), ""])
        # A new one starts as a copy, because only the ones there show what fits this house
        for kind, (name, block) in {k: (n, b) for k, n, b in found}.items():
            if kind in names and name != "main":
                new = block.replace(f'"{name}" {{', f'"{HERE}" {{', 1).strip()
                entries.append({"name": f"{names[kind]}, a copy of {name}", "text": new})
    elif file.endswith((".json", ".hujson")):
        data = json.loads(text) if file.endswith(".json") else tailnet.parse(text).value
        for x in data.values() if file in BY_NAME else [data]:
            learn(x, keys, values)
        for at, names in KEYS.get(file, {}).items():
            keys[at] = [*names, *keys.get(at, [])]
        if new := entry(ctx, file, data):
            entries.append({"name": "New entry", "text": new})
    else:
        keys[""] = re.findall(r"(?m)^[\s-]*([a-z_]+):", text)
    for k, more in known(ctx, file).items():  # with what it is, so before the learned ones
        values[k] = more + values.get(k, [])
    first = {}  # a value with what it is comes before the same one without
    for k, rows in values.items():
        for r in rows:
            first.setdefault(k, {}).setdefault(json.dumps(r[0]), r)
    return {
        "entries": entries,
        "keys": {k: list(dict.fromkeys(v)) for k, v in keys.items()},
        "values": {k: list(rows.values()) for k, rows in first.items()},
        "by_name": file in BY_NAME,
    }
