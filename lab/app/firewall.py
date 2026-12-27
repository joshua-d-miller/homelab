# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   firewall.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Firewall rules in plain words, and the jobs that change them.
#              The rules live in opnsense/rules.json.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import copy, ipaddress, re, secrets

import live, rules
from jobkit import Field, Job, Plan, Step, Stop

FILE, ADOPT, KIND = "opnsense/rules.json", "opnsense/adopt.json", "opnsense_firewall_filter"
ACTIONS = {"pass": "Allow", "block": "Block silently", "reject": "Refuse (says no right away)"}
VERSIONS = {"inet46": "IPv4 and IPv6", "inet": "IPv4 only", "inet6": "IPv6 only"}
PROTOCOLS = {
    "any": "Anything",
    "TCP": "TCP",
    "UDP": "UDP",
    "TCP/UDP": "TCP and UDP",
    "ICMP": "Ping (ICMP)",
}
TYPED = "typed"  # "the address typed below"
GUARDED = ("tvs", "minecraft", "work", "guest")  # house rules that depend on firewall rules

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT A RULE IS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------- ###
### | compact | ###
### ----------- ###
# The provider's description of a rule without everything that is at its
# default.
def compact(v, key=""):
    if isinstance(v, dict):
        out = {k: compact(x, k) for k, x in v.items() if k != "id"}
        return {
            k: x
            for k, x in out.items()
            if x not in (None, "", -1, [], {})
            and x is not (k in ("enabled", "quick"))
            and (k, x) != ("type", "keep")
        }
    return sorted(v) if isinstance(v, list) else v

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | as_fact | ###
### ----------- ###
# A rule from the code in the shape collect.py gives, so both can be shown
# and checked the same way.
def as_fact(key, r):
    f, i = r["filter"], r.get("interface", {})
    src, dst = f.get("source", {}), f.get("destination", {})
    return {
        "id": key,
        "enabled": r.get("enabled", True),
        "sequence": r.get("sequence", 1),
        "interfaces": i.get("interface", []),
        "not_interfaces": i.get("invert", False),
        "action": f["action"],
        "direction": f["direction"],
        "quick": f.get("quick", True),
        "version": f.get("ip_protocol", "inet"),
        "protocol": f["protocol"],
        "source": src.get("net", "any"),
        "source_not": src.get("invert", False),
        "source_port": src.get("port", ""),
        "destination": dst.get("net", "any"),
        "destination_not": dst.get("invert", False),
        "destination_port": dst.get("port", ""),
        "description": r.get("description", ""),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | group | ###
### --------- ###
# OPNsense tries rules for several networks first, then each network's own.
def group(fact):
    return (
        fact["interfaces"][0] if len(fact["interfaces"]) == 1 and not fact["not_interfaces"] else ""
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | words | ###
### --------- ###
# One end of a rule in words: "IoT devices on port 53".
def words(net, negated, port, facts):
    names, shown = {k: v["name"] for k, v in facts["interfaces"].items()}, []
    for n in net.split(","):
        base = n.removesuffix("ip")
        shown.append(
            "anything"
            if n in rules.ANY
            else (
                "this firewall"
                if n == "(self)"
                else (
                    f"{names[n]} devices"
                    if n in names
                    else (
                        f"the firewall's {names[base]} address"
                        if n.endswith("ip") and base in names
                        else n
                    )
                )
            )
        )
    return (
        ("anything except " if negated else "")
        + " or ".join(shown)
        + (f" on port {port}" if port else "")
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | sentence | ###
### ------------ ###
# What a rule covers, in one sentence.
def sentence(r, facts):
    kind = (
        ""
        if r["protocol"] == "any"
        else {"ICMP": "ping, "}.get(r["protocol"], f"{r['protocol']}, ")
    )
    return (
        f"{kind}from {words(r['source'], r['source_not'], r['source_port'], facts)} to "
        f"{words(r['destination'], r['destination_not'], r['destination_port'], facts)}"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | end | ###
### ------- ###
# The two form fields for one end of a rule.
def end(net, negated, choices):
    pick = ("!" if negated else "") + (net or "any")
    return (pick, "") if pick in choices else (("!" if negated else "") + TYPED, net)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | form | ###
### -------- ###
# A rule as the values of the form that changes it.
def form(r, facts):
    known = dict(ends(facts))
    source, source_typed = end(r["source"], r["source_not"], known)
    destination, destination_typed = end(r["destination"], r["destination_not"], known)
    return {
        "network": group(r),
        "description": r["description"],
        "action": r["action"],
        "source": source,
        "source_typed": source_typed,
        "source_port": r["source_port"],
        "destination": destination,
        "destination_typed": destination_typed,
        "protocol": r["protocol"],
        "port": r["destination_port"],
        "version": r["version"],
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | view | ###
### -------- ###
# Everything the Firewall page shows, network by network, in the order
# OPNsense tries the rules.
def view(facts, code, ids):
    f, sections, seen = facts["opnsense"], {}, set()
    for r in f["rules"]:
        key = ids.get(r["id"], r["id"])
        mine = as_fact(r["id"], code[key]) if key in code else None
        seen.add(key)
        sections.setdefault(group(r), []).append(
            {
                "key": key,
                "title": r["description"] or "No description",
                "action": r["action"],
                "text": sentence(r, f),
                "enabled": r["enabled"],
                "out": r["direction"] != "in",
                "version": VERSIONS.get(r["version"], r["version"]),
                "managed": mine is not None,
                "differs": mine is not None and differs(mine, r),
                "form": form(r, f),
                "edits": group(r) != "wan",
            }
        )
    gone = [r.get("description") or k for k, r in code.items() if k not in seen]
    name = lambda k: f["interfaces"].get(k, {}).get("name", k) or k
    order = sorted(sections, key=lambda k: (k != "", f["interfaces"].get(k, {}).get("vlan", 0), k))
    return {
        "networks": [
            {
                "id": k,
                "name": name(k) if k else "Several networks at once",
                "vlan": f["interfaces"].get(k, {}).get("vlan") or "",
                "rules": sections[k],
            }
            for k in order
        ],
        "taken_over": bool(code),
        "gone": gone,
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | differs | ###
### ----------- ###
# Whether two rules do something different. Their ID and the order inside a
# list don't count.
def differs(a, b):
    same = lambda r: {
        k: (
            (rules.bare(v) or "any")
            if k in ("source", "destination")
            else sorted(v) if isinstance(v, list) else v
        )
        for k, v in r.items()
        if k != "id"
    }
    return same(a) != same(b)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE FORMS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------ ###
### | opnsense | ###
### ------------ ###
# The last facts about OPNsense, or empty ones before the first check.
def opnsense(ctx):
    return ctx.facts.get("opnsense") or {"interfaces": {}, "aliases": {}, "rules": []}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | networks | ###
### ------------ ###
# The networks to pick from for a rule.
def networks(ctx):
    rows = sorted(opnsense(ctx)["interfaces"].items(), key=lambda kv: (kv[1]["vlan"], kv[0]))
    return [(k, v["name"]) for k, v in rows if k != "wan"] + [
        ("", "Several networks (only when changing one that already is)")
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | ends | ###
### -------- ###
# What a rule can be from or to: networks, the firewall itself, and lists.
def ends(facts):
    nets = sorted(
        ((k, v["name"]) for k, v in facts["interfaces"].items() if k != "wan"),
        key=lambda kv: facts["interfaces"][kv[0]]["vlan"],
    )
    lists = [n for n, a in sorted(facts["aliases"].items()) if a["type"] != "port"]
    return (
        [("any", "Anything")]
        + [(k, f"{n} devices") for k, n in nets]
        + [(k + "ip", f"The firewall's {n} address") for k, n in nets]
        + [("(self)", "This firewall, any address")]
        + [(n, f"List: {n}") for n in lists]
        + [("!" + n, f"Anything except list: {n}") for n in lists]
        + [
            (TYPED, "The address typed below"),
            ("!" + TYPED, "Anything except the address typed below"),
        ]
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | managed | ###
### ----------- ###
# The rules in the code. Stops when they were not copied there yet.
def managed(ctx):
    code = ctx.code.read(FILE)
    if not code:
        raise Stop(
            "The firewall rules are not in the code yet. Run 'Copy the firewall into the code' "
            "first. It changes nothing in OPNsense"
        )
    return code

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | places | ###
### ---------- ###
# Every rule in the code, in the order it is tried.
def places(ctx):
    f = opnsense(ctx)
    rows = sorted(
        (as_fact(k, r) for k, r in ctx.code.read(FILE).items()),
        key=lambda r: (group(r), r["sequence"], r["id"]),
    )
    return [
        (
            r["id"],
            f"{f['interfaces'].get(group(r), {}).get('name', 'Several')}: "
            f"{r['description'] or 'No description'}",
        )
        for r in rows
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | address | ###
### ----------- ###
# One or more addresses or networks. Returns (text, {IP versions}).
def address(text, label):
    versions = set()
    for part in text.split(","):
        try:
            versions.add(ipaddress.ip_network(part.strip(), strict=False).version)
        except ValueError:
            raise Stop(
                f"{label}: '{part.strip()}' is not an address or a network, like 10.0.10.5 or "
                "10.0.10.0/24"
            ) from None
    return ",".join(p.strip() for p in text.split(",")), versions

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | port | ###
### -------- ###
# Checks a port: a number, a range or the name of a port list.
def port(text, facts, label="Port"):
    if text:
        a = facts["aliases"].get(text)
        numbers = [int(n) for n in text.split("-")] if re.fullmatch(r"\d+(-\d+)?", text) else []
        if not (a and a["type"] == "port") and not (
            numbers and all(0 < n < 65536 for n in numbers) and numbers == sorted(numbers)
        ):
            raise Stop(f"{label}: use a number, a range like 1000-2000, or the name of a port list")
    return text

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | built | ###
### --------- ###
# The form's answers as a rule. Anything the form doesn't show stays as it
# was.
def built(v, facts, old=None):
    was = form(as_fact("", old), facts) if old else {}
    out = copy.deepcopy(old) if old else {"filter": {"direction": "in"}}
    if v["network"] != was.get("network"):
        if not v["network"]:
            raise Stop("Network: pick the one this rule is for")
        out["interface"] = {"interface": [v["network"]]}
    f, versions = out["filter"], set()
    for side in ("source", "destination"):
        typed = f"{side}_typed"
        label = "From" if side == "source" else "To"
        text, picked = v[typed], v[side].endswith(TYPED)
        if picked and not text:
            raise Stop(f"{label}: type the address, or pick something else")
        if text and not picked:
            raise Stop(f"{label}: you typed an address, so pick 'The address typed below' too")
        if picked and (v[side], text) != (was.get(side), was.get(typed)):
            text, versions_here = address(text, label)
            versions |= versions_here
        where = {
            "net": text if picked else v[side].removeprefix("!"),
            "port": f.get(side, {}).get("port", ""),
            "invert": v[side].startswith("!"),
        }
        f[side] = where
    if versions and versions != {{"inet": 4, "inet6": 6}.get(v["version"])}:
        raise Stop(
            "IP version: pick the one that matches the address you typed. OPNsense refuses a mix"
        )
    for name, side in (("source_port", "source"), ("port", "destination")):
        f[side]["port"] = (
            v[name]
            if v[name] == was.get(name)
            else port(v[name], facts, "From port" if side == "source" else "Port")
        )
    if (v["port"] or v["source_port"]) and v["protocol"] not in ("TCP", "UDP", "TCP/UDP"):
        raise Stop("Ports only work with TCP, UDP or both. Pick one of those")
    f.update(action=v["action"], protocol=v["protocol"], ip_protocol=v["version"])
    out["description"] = v["description"]
    return compact(out)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | order | ###
### --------- ###
# Give these rules rising numbers in this order, changing as few as
# possible.
def order(code, keys):
    numbers, last = sorted(code[k].get("sequence", 1) for k in keys), 0
    for k, n in zip(keys, numbers):
        last = max(n, last + 1)
        code[k]["sequence"] = last

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | neighbours | ###
### -------------- ###
# The rules on one network, in the order OPNsense reads them.
def neighbours(code, name, without=""):
    rows = [as_fact(k, r) for k, r in code.items() if k != without]
    return [
        r["id"] for r in sorted(rows, key=lambda r: (r["sequence"], r["id"])) if group(r) == name
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE JOBS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | hold | ###
### -------- ###
# Refuse a change that would break a house rule. Both are OPNsense's facts:
# as it is right now, and as it would be.
def hold(ctx, before, after):
    check = lambda f: {r["id"]: r for r in rules.run({"opnsense": f}, ctx.settings, only=GUARDED)}
    before, after = check(before), check(after)
    broken = [
        r for k, r in after.items() if r["outcome"] != "pass" and before[k]["outcome"] == "pass"
    ]
    if broken:
        raise Stop(
            "This would break a house rule. "
            + " ".join(f"{r['name']}: {r['detail']}." for r in broken)
        )
    return " ".join(
        f"Already failing before this change: {r['name']}."
        for r in before.values()
        if r["outcome"] == "fail"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | guard | ###
### --------- ###
# Stops when the change would break one of the house rules that hold now.
# Works on fresh facts.
def guard(ctx, new, old):
    now, ids = ctx.fresh("opnsense"), ctx.code.ids("opnsense", KIND)
    others = [r for r in now["rules"] if ids.get(r["id"]) not in old]
    with_code = lambda code: {
        **now,
        "rules": sorted(
            [*others, *(as_fact(k, r) for k, r in code.items())],
            key=lambda r: (r["sequence"], r["id"]),
        ),
    }
    return hold(ctx, with_code(old), with_code(new))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | careful | ###
### ----------- ###
# Change the firewall, check it still works, and go back without a yes.
def careful(ctx, lines, tf, already="", after=""):
    def works():
        live.internet(None, None, None)
        ctx.fresh("opnsense")
        return "the internet and OPNsense both answer"

    return Plan(
        lines + ["The house rules still hold"],
        [
            Step("Change OPNsense", tf.apply, tf.undo),
            Step(
                "Check the network still works", lambda: ctx.wait("The network answering", works, 1)
            ),
        ],
        detail=tf.text,
        discard=tf.discard,
        after=after,
        warning=already,
        confirm="Open a website and one of your apps in another tab. Connections that were "
        "already open don't count.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# One plan for any set of changed rules. It must touch only those.
def change(ctx, old, new, lines, after=""):
    ours = lambda k: f'{KIND}.rule["{k}"]'
    expect = {
        ours(k): "create" if k not in old else "delete" if k not in new else "update"
        for k in old.keys() | new.keys()
        if old.get(k) != new.get(k)
    }
    if not expect:
        raise Stop("Nothing is different")
    for k in new:
        r = as_fact(k, new[k])
        if (
            old.get(k) != new[k]
            and r["enabled"]
            and r["action"] == "pass"
            and r["direction"] != "out"
            and (group(r) == "wan" or group(r) == "" and "wan" in r["interfaces"])
        ):
            raise Stop(
                "This would let the internet in. If you really mean that, do it in OPNsense itself"
            )
    already = guard(ctx, new, old)
    tf = ctx.code.plan("opnsense", {FILE: new}, expect)

    moved = sum(
        k in old
        and k in new
        and {**old[k], "sequence": 0} == {**new[k], "sequence": 0}
        and old[k] != new[k]
        for k in new
    )
    return careful(
        ctx,
        lines
        + (
            [f"Renumber {moved} rule{'s' * (moved > 1)}, so the order comes out right"]
            if moved
            else []
        ),
        tf,
        already,
        after,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | add_rule | ###
### ------------ ###
# Job: adds a rule, above another one or at the end.
def add_rule(ctx, v):
    old, facts = managed(ctx), opnsense(ctx)
    rule, new, key = built(v, facts), copy.deepcopy(old), "rule-" + secrets.token_hex(4)
    line = neighbours(new, v["network"])
    if v["before"] and v["before"] not in line:
        raise Stop("Put it above: pick a rule on the same network")
    at = line.index(v["before"]) if v["before"] else len(line)
    before, after = (
        (new[k].get("sequence", 1) for k in (line[at - 1], line[at]))
        if 0 < at < len(line)
        else (0, 0)
    )
    if at == len(line):
        rule["sequence"] = new[line[-1]].get("sequence", 1) + 10 if line else 1000
    else:
        rule["sequence"] = (
            (before + after) // 2
            if after - before > 1
            else after or new[line[0]].get("sequence", 1)
        )
    new[key] = rule
    order(new, line[:at] + [key] + line[at:])
    r = as_fact(key, rule)
    where = (
        f"above '{new[v['before']].get('description')}'"
        if v["before"]
        else "last, so earlier rules win"
    )
    return change(
        ctx,
        old,
        new,
        [
            f"Add '{r['description']}' to {facts['interfaces'][v['network']]['name']}",
            f"{ACTIONS[r['action']]}: {sentence(r, facts)}",
            f"Place it {where}",
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | edit_rule | ###
### ------------- ###
# Job: changes a rule and shows it before and after.
def edit_rule(ctx, v):
    old, facts = managed(ctx), opnsense(ctx)
    new, was = copy.deepcopy(old), as_fact(v["rule"], old[v["rule"]])
    if group(was) == "wan":
        raise Stop("Rules on the internet side are changed in OPNsense itself")
    new[v["rule"]] = built(v, facts, old[v["rule"]])
    now = as_fact(v["rule"], new[v["rule"]])
    if group(now) != group(was):
        others = neighbours(new, group(now), v["rule"])
        if others:
            new[v["rule"]]["sequence"] = max(new[k].get("sequence", 1) for k in others) + 10
    return change(
        ctx,
        old,
        new,
        [
            f"Change '{was['description']}'",
            f"Before: {ACTIONS.get(was['action'], was['action'])}, {sentence(was, facts)}",
            f"After: {ACTIONS[now['action']]}, {sentence(now, facts)}",
        ]
        + (
            [f"Move it to the end of {facts['interfaces'][group(now)]['name']}"]
            if group(now) != group(was)
            else []
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | move_rule | ###
### ------------- ###
# Job: moves a rule one place up or down.
def move_rule(ctx, v):
    old = managed(ctx)
    new, name = copy.deepcopy(old), group(as_fact("", old[v["rule"]]))
    line = neighbours(new, name)
    at = line.index(v["rule"])
    to = at + (1 if v["way"] == "down" else -1)
    if not 0 <= to < len(line):
        raise Stop(f"It is already {'last' if v['way'] == 'down' else 'first'}")
    other = line[to]
    line[at], line[to] = line[to], line[at]
    order(new, line)
    return change(
        ctx,
        old,
        new,
        [
            f"Move '{new[v['rule']].get('description')}' "
            f"{'below' if v['way'] == 'down' else 'above'} '{new[other].get('description')}'",
            "The first rule that matches decides",
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | switch_rule | ###
### --------------- ###
# Job: turns a rule on or off.
def switch_rule(ctx, v):
    old = managed(ctx)
    new = copy.deepcopy(old)
    r = new[v["rule"]]
    r["enabled"] = not r.get("enabled", True)
    new[v["rule"]] = compact(r)
    return change(
        ctx,
        old,
        new,
        [f"Turn {'on' if r['enabled'] else 'off'} '{r.get('description')}'"]
        + ([] if r["enabled"] else ["It stays in the list, so you can turn it back on"]),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | remove_rule | ###
### --------------- ###
# Job: deletes a rule.
def remove_rule(ctx, v):
    old = managed(ctx)
    r = as_fact("", old[v["rule"]])
    return change(
        ctx,
        old,
        {k: x for k, x in old.items() if k != v["rule"]},
        [
            f"Delete '{r['description']}'",
            f"It says: {ACTIONS.get(r['action'], r['action'])}, {sentence(r, opnsense(ctx))}",
        ],
        after="If you only wanted a break from it, 'Turn off' keeps the rule in the list.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | copy_rules | ###
### -------------- ###
# Make the code say what OPNsense has. The provider reads each rule and list
# itself, so nothing is lost in translation.
def copy_rules(ctx, v):
    import lists  # it builds on this file

    now = ctx.fresh("opnsense")
    if not now["rules"]:
        raise Stop("OPNsense has no rules in the new format, so there is nothing to copy")
    try:
        rows = ctx.opnsense.call(
            "firewall/alias/searchItem", {"current": 1, "rowCount": 5000, "searchPhrase": ""}
        )["rows"]
    except ctx.code.Error as e:
        raise Stop(
            "The lists that rules use can't be read. In OPNsense, give the lab-jobs login the "
            f"privilege 'Firewall: Alias: Edit'. {e}"
        ) from None
    held = {n for n, a in now["aliases"].items() if a["type"] in lists.HELD}
    parts = [
        (
            FILE,
            ADOPT,
            KIND,
            KIND + ".rule",
            {r["id"]: r["id"] for r in now["rules"]},
            lambda key: {"filter": {"action": "pass", "direction": "in", "protocol": "any"}},
        ),
        (
            lists.FILE,
            lists.ADOPT,
            lists.KIND,
            lists.KIND + ".list",
            {r["uuid"]: r["name"] for r in rows if r["name"] in held},
            lambda key: {"name": key, "type": "host"},
        ),
    ]
    old, new, adopt, first, where = {}, {}, {}, {}, {}
    for file, adopts, kind, place, there, blank in parts:
        old[file], ids = ctx.code.read(file), ctx.code.ids("opnsense", kind)
        adopt[adopts] = {k: u for u, k in there.items() if u not in ids}
        where[file] = {k: f'{place}["{k}"]' for k in (ids.get(u, k) for u, k in there.items())}
        first[file] = {k: old[file].get(k) or blank(k) for k in where[file]}
    look = ctx.code.plan("opnsense", {**first, **adopt})
    try:
        for file, keys in where.items():
            found = {k: look.found.get(a) for k, a in keys.items()}
            if not all(found.values()):
                raise Stop("OPNsense's rules changed while they were being read. Try again")
            new[file] = {k: compact(r) for k, r in found.items()}
    finally:
        look.discard()
    if new == old:
        raise Stop("The code already has every rule and list as it is in OPNsense")
    try:
        tf = ctx.code.plan("opnsense", {**new, **adopt}, {})
    except ctx.code.Error as e:
        raise Stop(f"The rules can't be copied exactly, so nothing was changed. {e}") from None

    def do():
        tf.apply()
        for file in adopt:
            ctx.code.write(file, {})
        return f"{len(new[FILE])} rules and {len(new[lists.FILE])} lists are in the code"

    lines = ["Nothing in OPNsense changes"]
    for file, what in ((lists.FILE, "list"), (FILE, "rule")):
        was, now_ = old[file], new[file]
        name = lambda r, k: r.get("name") or r.get("description") or k
        if not was:
            lines.insert(0, f"Copy {len(now_)} firewall {what}s from OPNsense into the code")
        else:
            lines += (
                [f"New {what}: {name(r, k)}" for k, r in now_.items() if k not in was]
                + [f"Gone {what}: {name(r, k)}" for k, r in was.items() if k not in now_]
                + [
                    f"Changed {what}: {name(r, k)}"
                    for k, r in now_.items()
                    if k in was and r != was[k]
                ]
            )
    return Plan(
        lines,
        [Step("Copy them", do)],
        detail=tf.text,
        discard=tf.discard,
        after="" if all(old.values()) else "The Firewall page can now change them.",
    )

rule = Field("rule", "Rule", kind="select", choices=places)
TEXT = r"[^\x00-\x1f<>]{1,200}"
SHAPE = (
    Field("description", "What it is for", TEXT, hint="like Block TVs from the internet"),
    Field(
        "network", "Network the traffic comes from", kind="select", choices=networks, optional=True
    ),
    Field("action", "Do what", kind="select", choices=lambda c: list(ACTIONS.items())),
    Field("source", "From", kind="select", choices=lambda c: ends(opnsense(c))),
    Field(
        "source_typed",
        "From address",
        r"[\w.:/(), -]+",
        optional=True,
        hint="like 10.0.10.5 or 10.0.10.0/24",
    ),
    Field("destination", "To", kind="select", choices=lambda c: ends(opnsense(c))),
    Field(
        "destination_typed",
        "To address",
        r"[\w.:/(), -]+",
        optional=True,
        hint="like 10.0.10.5 or 10.0.10.0/24",
    ),
    Field(
        "protocol",
        "Kind of traffic",
        kind="select",
        choices=lambda c: [
            *PROTOCOLS.items(),
            *(
                (p, p)
                for p in sorted({r["protocol"] for r in opnsense(c)["rules"]} - PROTOCOLS.keys())
            ),
        ],
    ),
    Field(
        "port",
        "Port",
        r"[A-Za-z0-9_,-]+",
        optional=True,
        hint="like 443, 1000-2000 or a port list. Blank means every port",
    ),
    Field(
        "source_port", "From port", r"[A-Za-z0-9_,-]+", optional=True, hint="almost always blank"
    ),
    Field("version", "IP version", kind="select", choices=lambda c: list(VERSIONS.items())),
)
JOBS = [
    Job(
        "copy-rules",
        "Copy the firewall into the code",
        "Firewall",
        "Its rules and the lists they use. Run once to start, or after changing one in OPNsense.",
        copy_rules,
    ),
    Job(
        "add-rule",
        "Add a firewall rule",
        "Firewall",
        "Checked against the house rules before anything changes.",
        add_rule,
        (
            *SHAPE,
            Field(
                "before",
                "Put it above",
                kind="select",
                optional=True,
                choices=lambda c: [("", "Nothing: put it last"), *places(c)],
            ),
        ),
        hidden=True,
    ),
    Job(
        "edit-rule",
        "Change a firewall rule",
        "Firewall",
        "Checked against the house rules before anything changes.",
        edit_rule,
        (rule, *SHAPE),
        hidden=True,
    ),
    Job(
        "move-rule",
        "Move a firewall rule",
        "Firewall",
        "The first rule that matches decides.",
        move_rule,
        (
            rule,
            Field(
                "way",
                "Move it",
                kind="select",
                choices=lambda c: [("up", "Up one"), ("down", "Down one")],
            ),
        ),
        hidden=True,
    ),
    Job(
        "switch-rule",
        "Turn a firewall rule on or off",
        "Firewall",
        "Keeps it in the list.",
        switch_rule,
        (rule,),
        hidden=True,
    ),
    Job(
        "remove-rule",
        "Delete a firewall rule",
        "Firewall",
        "Removes it from OPNsense and the code.",
        remove_rule,
        (rule,),
        hidden=True,
    ),
]
