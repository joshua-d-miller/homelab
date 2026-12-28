# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   lists.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   The named lists that firewall rules use (OPNsense calls them
#              aliases), and the jobs that change them. They live in
#              opnsense/lists.json.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import copy, ipaddress, re

import firewall
from jobkit import Field, Job, Stop

FILE, ADOPT, KIND = "opnsense/lists.json", "opnsense/adopt-lists.json", "opnsense_firewall_alias"
KINDS = {
    "host": "Devices, by address",
    "network": "Networks",
    "port": "Ports",
    "mac": "Devices, by MAC address",
}
# What the provider can hold. Any other kind stays in OPNsense only.
HELD = {
    *KINDS,
    "url",
    "urltable",
    "urljson",
    "geoip",
    "networkgroup",
    "asn",
    "dynipv6host",
    "authgroup",
    "internal",
    "external",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | titles | ###
### ---------- ###
# {OpenTofu's address: words} for the rules and lists of the firewall.
def titles(ctx):
    return {
        f'{firewall.KIND}.rule["{n}"]': f"firewall rule '{r.get('description') or n}'"
        for n, r in ctx.code.read(firewall.FILE).items()
    } | {address(n): f"firewall list {r['name']}" for n, r in ctx.code.read(FILE).items()}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | address | ###
### ----------- ###
# What OpenTofu calls a list.
def address(key):
    return f'{KIND}.list["{key}"]'

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | as_fact | ###
### ----------- ###
# A list from the code in the shape collect.py gives.
def as_fact(r):
    return {
        "enabled": r.get("enabled", True),
        "type": r["type"],
        "content": sorted(r.get("content", [])),
        "description": r.get("description", ""),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | named | ###
### --------- ###
# The lists in the code, by name.
def named(code):
    return {r["name"]: k for k, r in code.items()}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | users | ###
### --------- ###
# Everything that would notice if this list was gone.
def users(name, facts):
    f = facts["opnsense"]
    used = [
        f"the rule '{r['description'] or 'No description'}'"
        for r in f["rules"]
        if name
        in [
            *r["source"].split(","),
            *r["destination"].split(","),
            r["source_port"],
            r["destination_port"],
        ]
    ]
    return used + [
        f"the list {n}"
        for n, a in f["aliases"].items()
        if name in [c.lstrip("!") for c in a["content"]]
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | view | ###
### -------- ###
# The lists for the page: what each holds, how often it is used, and whether
# OPNsense still matches the code.
def view(facts, code):
    now, mine = facts["opnsense"]["aliases"], named(code)
    return {
        "aliases": [
            {
                "key": mine.get(n),
                "name": n,
                "type": KINDS.get(a["type"], a["type"]),
                "about": a["description"],
                "holds": a["content"],
                "used": len(users(n, facts)),
                "enabled": a["enabled"],
                "differs": n in mine and as_fact(code[mine[n]]) != a,
                "missing": bool(code) and n not in mine and a["type"] in HELD,
                "edits": n in mine and a["type"] in KINDS,
            }
            for n, a in sorted(now.items())
        ],
        "lists_taken_over": bool(code),
        "lists_gone": sorted(n for n in mine if n not in now),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE JOBS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------- ###
### | entry | ###
### --------- ###
# One line of a list, the way OPNsense writes it.
def entry(text, kind, facts, own):
    bare = text.removeprefix("!")
    other = facts["opnsense"]["aliases"].get(bare)
    if other and bare != own:
        if (other["type"] == "port") == (kind == "port") and kind != "mac":
            return text
        raise Stop(f"{bare} is a list of another kind")
    if kind == "port":
        ends = (
            [int(n) for n in re.split("[-:]", text)]
            if re.fullmatch(r"\d{1,5}([-:]\d{1,5})?", text)
            else []
        )
        if ends and ends == sorted(ends) and 0 < ends[0] and ends[-1] < 65536:
            return ":".join(map(str, ends))
        raise Stop(
            f"'{text}' is not a port, a range like 1000-2000 or the name of another port list"
        )
    if kind == "mac":
        if re.fullmatch(r"([0-9a-f]{2}:){2,5}[0-9a-f]{2}", mac := text.lower().replace("-", ":")):
            return mac
        raise Stop(f"'{text}' is not a MAC address, like aa:bb:cc:dd:ee:ff")
    try:
        first, dash, last = bare.partition("-")
        if dash and kind == "host":
            if ipaddress.ip_address(first) > ipaddress.ip_address(last):
                raise ValueError
        elif kind == "host":
            ipaddress.ip_address(bare)
        else:
            ipaddress.ip_network(bare, strict=False)
    except (ValueError, TypeError):
        raise Stop(
            f"'{text}' is not "
            + ("an address like 10.0.10.5" if kind == "host" else "a network like 10.0.10.0/24")
            + ", or the name of another list"
        ) from None
    return text

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | content | ###
### ----------- ###
# Lines that were already there are kept as they are, even kinds the form
# doesn't know, such as host names.
def content(text, kind, facts, own="", old=()):
    lines = [l.strip() for l in re.split(r"[\n,]", text) if l.strip()]
    if not lines:
        raise Stop("A list needs at least one line. To stop using it, delete it")
    return sorted({l if l in old else entry(l, kind, facts, own) for l in lines})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | managed | ###
### ----------- ###
# The lists in the code. Stops when they were not copied there yet.
def managed(ctx):
    code = ctx.code.read(FILE)
    if not code:
        raise Stop(
            "The firewall lists are not in the code yet. Run 'Copy the firewall into the code' "
            "first. It changes nothing in OPNsense"
        )
    return code

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# The plan for a change to the lists. Stops when it would break one of the
# house rules.
def change(ctx, old, new, lines, after=""):
    expect = {
        address(k): "create" if k not in old else "delete" if k not in new else "update"
        for k in old.keys() | new.keys()
        if old.get(k) != new.get(k)
    }
    if not expect:
        raise Stop("Nothing is different")
    now = ctx.fresh("opnsense")
    names = {r["name"] for r in (*old.values(), *new.values())}
    after_facts = {
        **now,
        "aliases": {
            **{n: a for n, a in now["aliases"].items() if n not in names},
            **{r["name"]: as_fact(r) for r in new.values()},
        },
    }
    already = firewall.hold(ctx, now, after_facts)
    return firewall.careful(
        ctx, lines, ctx.code.plan("opnsense", {FILE: new}, expect), already, after
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | add_list | ###
### ------------ ###
# Job: adds a list.
def add_list(ctx, v):
    old, facts = managed(ctx), {"opnsense": firewall.opnsense(ctx)}
    if v["name"] in facts["opnsense"]["aliases"] or v["name"] in old:
        raise Stop(f"There is already a list named {v['name']}")
    if v["name"] in facts["opnsense"]["interfaces"]:
        raise Stop("That is the name of one of the firewall's networks. Pick another")
    held = content(v["content"], v["kind"], facts)
    new = {
        **old,
        v["name"]: firewall.compact(
            {"name": v["name"], "type": v["kind"], "content": held, "description": v["description"]}
        ),
    }
    return change(
        ctx,
        old,
        new,
        [f"Add the list {v['name']} with {', '.join(held)}"],
        "Rules can use it now. Pick it as From or To, or type its name as the port.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | edit_list | ###
### ------------- ###
# Job: changes what a list holds.
def edit_list(ctx, v):
    old, facts = managed(ctx), {"opnsense": firewall.opnsense(ctx)}
    was, new = old[v["list"]], copy.deepcopy(old)
    before = was.get("content", [])
    held = content(v["content"], was["type"], facts, was["name"], before)
    new[v["list"]] = firewall.compact({**was, "content": held, "description": v["description"]})
    used = users(was["name"], facts)
    return change(
        ctx,
        old,
        new,
        [f"Add {c} to {was['name']}" for c in held if c not in before]
        + [f"Take {c} out of {was['name']}" for c in before if c not in held]
        + [f"Describe it as '{v['description']}'"]
        * (v["description"] != was.get("description", ""))
        + ["Used by " + ", ".join(used) if used else "No rule uses it"],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | remove_list | ###
### --------------- ###
# Job: deletes a list that no rule and no check uses.
def remove_list(ctx, v):
    old, facts = managed(ctx), {"opnsense": ctx.fresh("opnsense")}
    name = old[v["list"]]["name"]
    if used := users(name, facts):
        raise Stop(f"{name} is still used by " + ", ".join(used))
    if name in ctx.settings["aliases"].values():
        raise Stop(f"The checks on this page need {name}")
    return change(
        ctx,
        old,
        {k: r for k, r in old.items() if k != v["list"]},
        [
            f"Delete the list {name}. No rule uses it",
            "It holds " + ", ".join(old[v["list"]].get("content", [])),
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | put | ###
### ------- ###
# Add an address to a list in the code, or take it out. Returns False when
# the list is not in the code.
def put(ctx, name, ip, add):
    code = ctx.code.read(FILE)
    key = named(code).get(name)
    if not key:
        return False
    rest = [c for c in code[key].get("content", []) if c not in (ip, f"{ip}/32")]
    row = {**code[key], "content": sorted(rest + [ip] * add)}
    if row != code[key]:
        ctx.code.plan("opnsense", {FILE: {**code, key: row}}, {address(key): "update"}).apply()
    return True

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | choices | ###
### ----------- ###
# The lists that can be changed here.
def choices(ctx):
    return sorted(
        ((k, r["name"]) for k, r in ctx.code.read(FILE).items() if r["type"] in KINDS),
        key=lambda c: c[1].lower(),
    )

which = Field("list", "List", kind="select", choices=choices)
about = Field("description", "What it is for", firewall.TEXT, optional=True)
lines = Field(
    "content",
    "What is in it",
    r"[^\x00-\x09\x0b-\x1f<>]{1,20000}",
    kind="textarea",
    hint="one per line",
)
JOBS = [
    Job(
        "add-list",
        "Add a firewall list",
        "Firewall",
        "Devices, networks or ports that rules can use by name.",
        add_list,
        (
            Field(
                "name",
                "Name",
                r"(?!_)[A-Za-z][A-Za-z0-9_]{0,30}",
                hint="letters, numbers and _, starting with a letter",
            ),
            Field("kind", "It holds", kind="select", choices=lambda c: list(KINDS.items())),
            lines,
            about,
        ),
        hidden=True,
    ),
    Job(
        "edit-list",
        "Change a firewall list",
        "Firewall",
        "Checked against the house rules before anything changes.",
        edit_list,
        (which, lines, about),
        hidden=True,
    ),
    Job(
        "drop-list",
        "Delete a firewall list",
        "Firewall",
        "Only when no rule uses it.",
        remove_list,
        (which,),
        hidden=True,
    ),
]
