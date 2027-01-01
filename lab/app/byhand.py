# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   byhand.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Finds what was changed by hand in OPNsense and Proxmox, one
#              thing at a time. Two jobs decide about each: keep it, which
#              copies it into the code, or put back what the code says.
#
#   Known limitations
#     - A change to a container can only be put back. Its form is the way to
#       keep it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import difflib, json, re

import containers, firewall, lists
from adopt import HEAD, KINDS, SYSTEMS, block, found, names, tidy
from clients import ApiError
from jobkit import Field, Job, Plan, Step, Stop

HOW = {"update": "changed", "create": "gone", "delete": "no longer in the code"}
RULES = "+rules"  # new firewall rules and lists, which are copied together

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT IS DIFFERENT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----- ###
### | cut | ###
### ----- ###
# OpenTofu's address in three parts: kind, name, and the key if it has one.
def cut(address):
    m = re.fullmatch(r'([\w.]+)\.([\w-]+)(?:\[(".*?")\](.*))?', address, re.S)
    if not m or m[4]:
        return address, "", None
    return m[1], m[2], json.loads(m[3]) if m[3] else None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----- ###
### | say | ###
### ----- ###
# What people call the thing at an address.
def say(part, address, known, row=None):
    if address in known:
        return known[address]
    kind, name, key = cut(address)
    if box := re.match(r'module\.container\["(.+?)"\]', address):
        return f"container {box[1]}"
    what = {"opnsense_unbound_dnsbl": "blocklist", **{k: w for k, w, _ in KINDS[part]}}.get(
        kind, kind
    )
    called = (row or {}).get("description") if key and name in ("policy", "device") else None
    return f"{what} {called or key or name}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | look | ###
### ------ ###
# Everything that is not as the code says, and what was made by hand of a kind
# that the code already holds. Also says what could not be read.
def look(ctx, facts):
    out, unread = [], []
    for part, system in SYSTEMS.items():
        if part != "opnsense" and not ctx.code.maybe(f"{part}/settings.tf"):
            continue
        if part == "proxmox":
            containers.follow(ctx)  # one that was moved to another host is no change
        if ctx.code.differs(part):
            tf = ctx.code.plan(part, deletes=True)
            tf.discard()
            known = lists.titles(ctx) if part == "opnsense" else {}
            out += [
                {
                    "key": f"{part}|{a}",
                    "text": f"{system}: {say(part, a, known, tf.found.get(a) or tf.after.get(a))}",
                    "how": HOW.get(x, "changed"),
                }
                for a, x in tf.changes.items()
            ]
        held = ctx.code.named(part)
        listed = held.pop("listed", ())
        for kind, what, where in KINDS[part]:
            if not where or not held.get(kind):
                continue
            try:
                there = found(ctx, part, kind, where)
            except ApiError as e:
                unread.append(f"{system}, {what}: {e}")
                continue
            out += [
                {"key": f"{part}|+{kind}|{i}", "text": f"{system}: {what} {t or i}", "how": "new"}
                for i, t in there.items()
                if i not in listed and i not in held[kind]
            ]
    return out + strange(ctx, facts), unread

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | strange | ###
### ----------- ###
# Firewall rules and lists that were made by hand.
def strange(ctx, facts):
    rules, named = ctx.code.read(firewall.FILE), ctx.code.read(lists.FILE)
    if not facts.get("opnsense") or not rules:
        return []
    ids = ctx.code.ids("opnsense", firewall.KIND)
    new = [
        f"firewall rule '{r['title']}'"
        for n in firewall.view(facts, rules, ids)["networks"]
        for r in n["rules"]
        if not r["managed"]
    ] + [f"firewall list {a['name']}" for a in lists.view(facts, named)["aliases"] if a["missing"]]
    return [{"key": f"opnsense|{RULES}", "text": f"OPNsense: {', '.join(new)}", "how": "new"}] * (
        bool(new)
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | saved | ###
### ------- ###
# What the last check found.
def saved(ctx):
    file = ctx.state / "status.json"
    return json.loads(file.read_text()).get("byhand", []) if file.exists() else []

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | words | ###
### ------- ###
# The settings of one thing that differ, as lines.
def words(tf, address, system):
    now, code = tf.found.get(address) or {}, tf.after.get(address) or {}
    short = lambda x: json.dumps(x, ensure_ascii=False)[:120]
    return [
        f"{k}: {short(now[k])} in {system}, {short(code[k])} in the code"
        for k in sorted(now.keys() & code.keys())
        if now[k] != code[k] and k != "id"
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# KEEP IT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----- ###
### | row | ###
### ----- ###
# The change to one of our lists that makes it say what the system has:
# file and its new content. now is None when the thing is gone.
def row(ctx, name, key, now):
    file = {
        "site": "sites",
        "device": "reservations",
        "policy": "blocklists",
        "rule": "rules",
        "list": "lists",
    }.get(name)
    if not file:
        raise Stop("This can't be copied. Put it back, then change it with its own job on the page")
    file = f"opnsense/{file}.json"
    rows = ctx.code.read(file)
    host = name == "device" and key not in rows and (not now or "hostname" in now)
    if host:  # a DNS name straight to a device is part of its reservation
        key = next((m for m, r in rows.items() if r.get("host") == key), key)
    old = rows.pop(key, {})
    if now is None:
        if host:
            rows[key] = {k: v for k, v in old.items() if k != "host"}
        return file, rows
    if name in ("rule", "list"):
        new = firewall.compact(now)
    elif name == "policy":
        allowed = ctx.code.read("opnsense/allowed.json")
        new = {**old, **{k: now[k] for k in old or now if k in now and k != "id"}}
        new["allowlists"] = [x for x in now["allowlists"] or [] if x not in allowed]
    elif name == "site":
        new = {**old, "description": now["description"]}
    elif host:
        new = {**old, "name": now["description"], "address": now["server"]}
    else:
        new = {
            **old,
            "address": now["ip_address"],
            "name": now["description"],
            "subnet": now["subnet_id"],
        }
    # OPNsense gives lists back in any order. That alone is no change.
    same = lambda a, b: isinstance(a, list) and isinstance(b, list) and sorted(a) == sorted(b)
    rows[key] = {k: old[k] if same(old.get(k), v) else v for k, v in new.items()}
    return file, rows

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | swap | ###
### ---------- ###
# settings.tf with one block replaced, added or, with "", taken out. The rest
# stays as it was written.
def swap(text, kind, name, new):
    start = re.search(
        rf'(?m)^resource "{re.escape(kind)}" "{re.escape(name)}" \{{\n(?:.*\n)*?\}}(?:\n|\Z)', text
    )
    if start:
        text = text[: start.start()] + new + text[start.end() :]
    elif new:
        text = text.rstrip("\n") + "\n\n" + new
    return re.sub(r"\n{3,}", "\n\n", text).rstrip("\n") + "\n"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | diff | ###
### ------ ###
# What changes in the files, to read.
def diff(ctx, edits):
    text = lambda x: x if isinstance(x, str) else json.dumps(x or {}, indent=2, sort_keys=True)
    return "\n".join(
        l
        for f, new in edits.items()
        for l in difflib.unified_diff(
            text(ctx.code.maybe(f) or "").splitlines(),
            text(new).splitlines(),
            f,
            "after",
            lineterm="",
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | save | ###
### -------- ###
# The step that writes files, unless someone else just did.
def save(ctx, edits, before=None):
    before = before or {f: ctx.code.maybe(f) for f in edits}

    def write():
        if any(ctx.code.maybe(f) != x for f, x in before.items()):
            raise Stop("The code was edited after the preview. Preview it again")
        for f, x in edits.items():
            ctx.code.write(f, x)

    return Step(
        "Save it in the code", write, lambda: [ctx.code.write(f, x) for f, x in before.items()]
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | made | ###
### ------ ###
# Keep something new: OpenTofu writes the code for it and takes it over.
def made(ctx, part, kind, i):
    system, file = SYSTEMS[part], f"{part}/settings.tf"
    what, where = next((w, p) for k, w, p in KINDS[part] if k == kind)
    there, held = found(ctx, part, kind, where), ctx.code.named(part).get(kind, {})
    if i not in there or i in held:
        raise Stop("That is not new any more. Run the checks again")
    ids = {i: names({**dict.fromkeys(held, ""), i: there[i]}, held)[i]}
    text = tidy(ctx.code.written(part, block(kind, ids)))
    edits = {
        file: ctx.code.neat(
            part,
            swap(ctx.code.maybe(file) or HEAD.format(system, system), kind, ids[i], text),
        )
    }
    take = f"{part}/adopt-settings.tf"
    tf = ctx.code.plan(
        part, {**edits, take: block(kind, ids)}, {}, only=f"{kind}.{ids[i]}", deletes=True
    )

    def do():
        tf.apply()
        ctx.code.write(take, None)

    return Plan(
        [f"Nothing in {system} changes", f"The code gets the new {what} {there[i] or i}"],
        [Step("Save it in the code", do)],
        detail=diff(ctx, edits),
        discard=tf.discard,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | keep | ###
### -------- ###
# Job: makes the code say what one thing is right now.
def keep(ctx, v):
    part, address = v["change"].split("|", 1)
    system, file = SYSTEMS[part], f"{part}/settings.tf"
    if address == RULES:
        return firewall.copy_rules(ctx, {})
    if address.startswith("+"):
        return made(ctx, part, *address[1:].split("|", 1))
    tf = ctx.code.plan(part, deletes=True)
    tf.discard()
    how, now = still(tf, address), tf.found.get(address)
    kind, name, key = cut(address)
    if how == "create":
        now = None
    if key is not None:
        f, rows = row(ctx, name, key, now)
        edits = {f: rows}
    elif kind not in {k for k, _, _ in KINDS[part]}:
        raise Stop("This can't be copied. Put it back, then change it with its own job on the page")
    else:
        text = tidy(ctx.code.written(part, block(kind, {now["id"]: name}))) if now else ""
        edits = {file: ctx.code.neat(part, swap(ctx.code.maybe(file) or "", kind, name, text))}
    # The proof: with this in the code, OpenTofu sees nothing left to do for it, and nothing more.
    after = ctx.code.plan(part, edits, deletes=True)
    after.discard()
    if address in after.changes or after.changes.items() - tf.changes.items():
        raise Stop("This can't be written in the code exactly, so nothing was changed")
    title = say(part, address, lists.titles(ctx) if part == "opnsense" else {}, now)
    return Plan(
        [
            f"Nothing in {system} changes",
            f"Take {title} out of the code" if now is None else f"Keep {title} as it is now",
            *words(tf, address, system),
        ],
        [save(ctx, edits)],
        detail=diff(ctx, edits),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# PUT IT BACK
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------- ###
### | still | ###
### --------- ###
# What OpenTofu would do with one thing. Stops when it is right again.
def still(tf, address):
    if address not in tf.changes:
        tf.discard()
        raise Stop("That is as the code says again. Run the checks again")
    return tf.changes[address]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | put_back | ###
### ------------ ###
# Job: makes one thing what the code says, and leaves the rest alone.
def put_back(ctx, v):
    part, address = v["change"].split("|", 1)
    if address.startswith("+"):
        raise Stop(
            f"The code doesn't know this one. Keep it, or delete it in {SYSTEMS[part]} itself"
        )
    tf = ctx.code.plan(part, only=address, deletes=True)
    still(tf, address)
    known = lists.titles(ctx) if part == "opnsense" else {}
    lines = []
    for a, x in tf.changes.items():  # it may need something else to be right first
        lines.append(
            {"create": "Make {} again", "update": "Put {} back", "delete": "Delete {}"}
            .get(x, "Delete {} and make it again")
            .format(say(part, a, known, tf.found.get(a) or tf.after.get(a)))
        )
        lines += words(tf, a, SYSTEMS[part])
    return Plan(
        lines,
        [Step(f"Change {SYSTEMS[part]}", tf.apply)],
        detail=tf.text,
        discard=tf.discard,
        warning="This has no undo. If you may want the change later, keep it instead."
        + (" Something is deleted." if any("delete" in x for x in tf.changes.values()) else ""),
    )

change = lambda every: Field(
    "change",
    "Change",
    kind="select",
    choices=lambda c: [
        (x["key"], f"{x['text']} ({x['how']})")
        for x in saved(c)
        if every or not x["key"].split("|")[1].startswith("+")
    ],
)
JOBS = [
    Job(
        "keep-change",
        "Keep a change made by hand",
        "This page",
        "Copies it into the code, so it is not a surprise any more and comes back after a rebuild.",
        keep,
        (change(True),),
        hidden=True,
    ),
    Job(
        "undo-change",
        "Put back what the code says",
        "This page",
        "Changes only this one thing.",
        put_back,
        (change(False),),
        hidden=True,
    ),
]
