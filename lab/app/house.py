# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   house.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Home Assistant as code: automations, scripts, scenes, what each
#              HomeKit bridge shows in Apple Home, and the names of the Meross
#              devices. One file each in homeassistant/. No setup code and no
#              pairing is ever in them.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import difflib, json, re

import yaml

import boards
from clients import ApiError
from jobkit import Field, Job, Plan, Step, Stop

EDITOR = {"automations": "automation", "scripts": "script", "scenes": "scene"}
WORDS = {**EDITOR, "bridges": "bridge", "devices": "Meross device", "files": "file"}
FILE = "homeassistant/{}.yaml"
FILES = "homeassistant/config"  # the files in /config that people write, as they are
# A login written out. "!secret name" and "{{ templates }}" are fine.
LOGIN = re.compile(
    r"(?im)^[^#\n]*\b\w*(password|token|api_?key|secret|authorization)[\"']?\s*[:=]\s*"
    r"[\"']?(?!!secret|[\"'\s]|\{\{|\w+[(.\[])[^\s\"']{6,}"
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# RESTARTING
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------------- ###
### | bridge_states | ###
### ----------------- ###
# The state of each HomeKit bridge, by name.
def bridge_states(ha):
    return {
        e["title"]: e["state"] for e in ha.get("/api/config/config_entries/entry?domain=homekit")
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | ha_ready | ###
### ------------ ###
# Home Assistant is running and every HomeKit entry that was there is
# loaded.
def ha_ready(ctx, before):
    def check():
        ha = ctx.ha
        now = bridge_states(ha)
        return (
            ha.get("/api/config")["state"] == "RUNNING"
            and set(before) <= set(now)
            and all(now[t] == "loaded" for t in before)
        )

    ctx.wait("Home Assistant coming back with its HomeKit bridges", check, 20)
    return f"running, {len(before)} HomeKit entries loaded"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | restart | ###
### ----------- ###
# Restarts Home Assistant, after it checked its own settings.
def restart(ctx):
    ctx.ha.service("homeassistant/check_config", {})
    try:
        ctx.ha.service("homeassistant/restart", {})
    except ApiError as e:
        if getattr(e, "code", None) and e.code < 500:
            raise

    def down():
        try:
            return ctx.ha.get("/api/config")["state"] != "RUNNING"
        except ApiError:
            return True

    ctx.wait("Home Assistant starting to restart", down, 5)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT THERE IS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | edited | ###
### ---------- ###
# The automations, scripts or scenes made in Home Assistant's own editor,
# {ID: settings}, and how many were made some other way.
def edited(ha, kind):
    if kind == "script":
        rows = ha.ws({"type": "config/entity_registry/list"})[0]
        ids = [
            r["unique_id"]
            for r in rows
            if r["entity_id"].startswith("script.") and r["platform"] == "script"
        ]
    else:
        ids = [
            s["attributes"].get("id")
            for s in ha.get("/api/states")
            if s["entity_id"].startswith(kind + ".")
        ]
    out, other = {}, 0
    for i in ids:
        if not i:
            other += 1
            continue
        try:
            out[i] = {
                k: x for k, x in ha.get(f"/api/config/{kind}/config/{i}").items() if k != "id"
            }
        except ApiError as e:
            if getattr(e, "code", None) != 404:
                raise
            other += 1
    return out, other

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | bridges | ###
### ----------- ###
# What each bridge shows in Apple Home: {name: {"id", "entities",
# "domains"}}, and the ones that can't be kept that way. Its own form leaves
# out whatever is missing at the moment, so this reads the diagnostics.
def bridges(ha):
    out, other = {}, []
    for e in ha.get("/api/config/config_entries/entry?domain=homekit"):
        path = f"/api/diagnostics/config_entry/{e['entry_id']}"
        o = ha.get(path)["data"]["config-entry"]["options"]
        f = o.get("filter") or {}
        extra = any(v for k, v in f.items() if k not in ("include_entities", "include_domains"))
        if e["source"] == "import" or o.get("mode") != "bridge" or extra:
            other.append(e["title"])
            continue
        out[e["title"]] = {
            "id": e["entry_id"],
            "entities": sorted(f.get("include_entities") or []),
            "domains": sorted(f.get("include_domains") or []),
        }
    return out, other

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | now | ###
### ------- ###
# Everything that can be kept, by file, notes about the rest, and which
# parts couldn't be read.
def now(ctx):
    out, notes, unread = {}, [], []

    def read(part):
        if part == "devices":
            return json.loads(ctx.remote.run("homekit", "labels"))
        if part == "files":
            return json.loads(ctx.remote.run("house", "files"))
        if part == "bridges":
            rows, other = bridges(ctx.ha)
            if other:
                notes.append(
                    f"Not in the code: {', '.join(other)}. It shows one accessory, leaves things "
                    "out by name, or is written in configuration.yaml"
                )
            return {t: {k: b[k] for k in ("entities", "domains")} for t, b in rows.items()}
        rows, other = edited(ctx.ha, EDITOR[part])
        if other:
            notes.append(f"Not in the code: {other} {part} made outside the editor")
        return rows

    for part, word in WORDS.items():
        try:
            out[part] = read(part)
        except ApiError as e:
            unread.append(f"The {word} list was not read: {e}")
    return out, notes, unread

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | coded | ###
### --------- ###
# One part as it is in the code. None when it was never copied.
def coded(ctx, part):
    if part == "files":
        return ctx.code.under(FILES) or None
    text = ctx.code.maybe(FILE.format(part))
    return None if text is None else yaml.safe_load(text) or {}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | title | ###
### --------- ###
# What people call one of them.
def title(part, key, row):
    if part == "files":
        return f"file {key}"
    name = row if part == "devices" else row.get("alias") or row.get("name")
    return f"{WORDS[part]} '{name or key}'"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | keep | ###
### -------- ###
# The step that saves parts in the code, {part: rows}.
def keep(ctx, parts):
    new = {FILE.format(p): boards.dump(rows) for p, rows in parts.items() if p != "files"}
    old = {f: ctx.code.maybe(f) for f in new}
    if "files" in parts:
        was = {f"{FILES}/{n}": text for n, text in (coded(ctx, "files") or {}).items()}
        files = {f"{FILES}/{n}": text for n, text in parts["files"].items()}
        old.update({**dict.fromkeys(files), **was})
        new.update({**dict.fromkeys(was), **files})
    return Step(
        "Save it in the code",
        lambda: [ctx.code.write(f, text) for f, text in new.items()] and None,
        lambda: [ctx.code.write(f, text) for f, text in old.items()],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | put_files | ###
### ------------- ###
# Writes files in Home Assistant and restarts it, which it needs for some of
# them. If it does not accept them, the old ones go back at once. A package
# that is broken is only a warning to Home Assistant, so new ones count too.
def put_files(ctx, new, old):
    def write(files):
        for name, text in files.items():
            if text is None:
                ctx.remote.run("house", f"drop {name}")
            else:
                ctx.remote.run("house", f"put {name}", text)
        there = json.loads(ctx.remote.run("house", "files"))
        if any(there.get(n) != text for n, text in files.items()):
            raise ApiError("the files did not arrive whole")

    def said():
        r = ctx.ha.call("POST", "/api/config/core/check_config", {})
        return r.get("errors") or "", set((r.get("warnings") or "").splitlines())

    def swap(files, back):
        before, known = bridge_states(ctx.ha), said()[1]
        try:
            write(files)
            errors, warnings = said()
            if errors or warnings - known:
                raise ApiError(
                    "Home Assistant does not accept the files, so the old ones are back: "
                    + (errors or "; ".join(sorted(warnings - known)))[:400]
                )
        except BaseException:
            write(back)
            raise
        restart(ctx)
        return ha_ready(ctx, before)

    return Step(
        "Write the files, check them, restart",
        lambda: swap(new, old),
        lambda: swap(old, new),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | keep_device | ###
### --------------- ###
# The same for the name of one Meross device. No step when the names are not
# in the code.
def keep_device(ctx, last4, label):
    old = coded(ctx, "devices")
    return [] if old is None else [keep(ctx, {"devices": {**old, last4: label}})]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# CHANGING IT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | submit | ###
### ---------- ###
# Fills in a bridge's own form with these entities. Saving it makes Home
# Assistant reload the bridge, so a restart comes after.
def submit(ctx, name, row):
    ha = ctx.ha
    here, _ = bridges(ha)
    if name not in here:
        raise Stop(f"Home Assistant has no bridge {name} that can be changed here")
    form = ha.call("POST", "/api/config/config_entries/options/flow", {"handler": here[name]["id"]})
    path = f"/api/config/config_entries/options/flow/{form['flow_id']}"
    kinds = {e.split(".")[0] for e in row["entities"]} | set(row["domains"])
    answers = {
        "init": {
            "mode": "bridge",
            "include_exclude_mode": "include",
            "domains": sorted(kinds),
        },
        "include": {"entities": row["entities"]},
    }
    try:
        while form["type"] == "form":
            known = {f["name"]: f["default"] for f in form["data_schema"] if "default" in f}
            if form["step_id"] not in (*answers, "cameras"):
                raise ApiError("Home Assistant's form for a bridge has a new layout")
            # each page once, so a page that comes back is an error and not a loop
            form = ha.call(
                "POST", path, answers.pop(form["step_id"]) if form["step_id"] in answers else known
            )
            if form.get("errors"):
                raise ApiError(f"Home Assistant refused the list for {name}")
    except BaseException:
        try:
            ha.call("DELETE", path)
        except ApiError:
            pass  # it was finished, or is gone already
        raise
    got = bridges(ctx.ha)[0].get(name, {})
    if any(got.get(k) != sorted(row[k]) for k in ("entities", "domains")):
        raise Stop(f"Home Assistant did not take the list for {name}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | bridge_steps | ###
### ---------------- ###
# The steps that change what bridges show, {name: new list}, with one
# restart at the end. Refuses while an entity is missing: a bridge that is
# saved without it loses its room and automations in Apple Home.
def bridge_steps(ctx, was, new):
    here = {s["entity_id"] for s in ctx.ha.get("/api/states")}
    gone = sorted({e for row in new.values() for e in row["entities"]} - here)
    if gone:
        raise Stop(
            f"Home Assistant doesn't have {', '.join(gone[:5])} right now. Saving a bridge "
            "without it would lose its room in Apple Home, so nothing was changed. Bring it back, "
            "or take it off the bridge first"
        )
    before = bridge_states(ctx.ha)
    return [
        *(
            Step(
                f"Change {n}",
                lambda n=n: submit(ctx, n, new[n]),
                lambda n=n: submit(ctx, n, was[n]),
            )
            for n in new
        ),
        Step("Restart Home Assistant", lambda: restart(ctx)),
        Step("Check HomeKit came back", lambda: ha_ready(ctx, before)),
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | bridge_say | ###
### -------------- ###
# What changes on a bridge, in words.
def bridge_say(name, was, new):
    a, b = (set(x["entities"]) | {f"every {d}" for d in x["domains"]} for x in (was, new))
    return [f"Show {e} in Apple Home, on {name}" for e in sorted(b - a)] + [
        f"Take {e} out of Apple Home. Its room and automations there go with it"
        for e in sorted(a - b)
    ]

DOWN = "Home Assistant restarts, so it and Apple Home are away for a few minutes."

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | change_bridge | ###
### ----------------- ###
# Job: shows one thing in Apple Home, or takes it out.
def change_bridge(ctx, v):
    here, _ = bridges(ctx.ha)
    if v["bridge"] not in here:
        raise Stop("That bridge can't be changed here. It is one accessory, or set up in a file")
    want = v["entity"].lower()
    found = sorted(
        {
            s["entity_id"]
            for s in ctx.ha.get("/api/states")
            if want in (s["entity_id"], str(s["attributes"].get("friendly_name")).lower())
        }
        | {want} & {*here[v["bridge"]]["entities"]}  # one that is gone can still be taken off
    )
    if len(found) != 1:
        raise Stop(
            f"Home Assistant has {len(found)} things called {v['entity']}"
            + (f": {', '.join(found)}. Fill in one of those" if found else "")
        )
    name, entity, show = v["bridge"], found[0], v["show"] == "yes"
    was = {k: here[name][k] for k in ("entities", "domains")}
    if entity.split(".")[0] in was["domains"]:
        raise Stop(f"{name} shows every {entity.split('.')[0]}, so there is no list to change")
    if show == (entity in was["entities"]):
        raise Stop(f"{entity} is {'already' if show else 'not'} on {name}")
    on = [n for n, b in here.items() if n != name and entity in b["entities"]]
    if show and on:
        raise Stop(f"{entity} is on {on[0]} already. Apple Home would show it twice")
    rest = [e for e in was["entities"] if e != entity]
    new = {**was, "entities": sorted(rest + [entity] * show)}
    if not new["entities"] and not new["domains"]:
        raise Stop("That is the last one on this bridge. An empty list would show everything")
    return Plan(
        bridge_say(name, was, new),
        [
            *bridge_steps(ctx, {name: was}, {name: new}),
            keep(ctx, {"bridges": {**(coded(ctx, "bridges") or {}), name: new}}),
        ],
        warning=DOWN,
        after="Pick its room in Apple Home. For a Meross device, run 'Name and pin Meross devices' "
        "next." * show,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# COPYING AND MATCHING
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------------- ###
### | copy_house | ###
### -------------- ###
# Job: makes the code say what Home Assistant has.
def copy_house(ctx, v):
    (new, notes, unread), lines, detail = now(ctx), [], []
    notes += unread
    old = {p: coded(ctx, p) for p in new}
    if "files" in new:
        logins = sorted(n for n, text in new["files"].items() if LOGIN.search(text))
        new["files"] = {n: text for n, text in new["files"].items() if n not in logins}
        if logins:
            notes.append(
                f"Not in the code: {', '.join(logins)}. A login seems to be written in it. Move that "
                "to secrets.yaml and use !secret"
            )
    new = {p: rows for p, rows in new.items() if rows != (old[p] or {})}
    for part, rows in new.items():
        was = old[part] or {}
        lines += (
            [f"New: {title(part, k, r)}" for k, r in rows.items() if k not in was]
            + [f"Gone: {title(part, k, r)}" for k, r in was.items() if k not in rows]
            + [f"Changed: {title(part, k, r)}" for k, r in rows.items() if was.get(k, r) != r]
        )
        pairs = (
            [(n, was.get(n, ""), rows.get(n, "")) for n in sorted({*was, *rows})]
            if part == "files"
            else [(part, boards.dump(was) if was else "", boards.dump(rows))]
        )
        for name, a, b in pairs:
            detail += difflib.unified_diff(
                a.splitlines(), b.splitlines(), "now", f"after: {name}", lineterm=""
            )
    if not new:
        raise Stop(
            ". ".join(["The code already has everything as it is in Home Assistant", *notes])
        )
    return Plan(
        [
            "Nothing in Home Assistant changes. Setup codes and pairings are left out",
            *lines,
            *notes,
        ],
        [keep(ctx, new)],
        detail="\n".join(detail),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | match_house | ###
### --------------- ###
# Puts Home Assistant back to what the code says. Whatever is only in Home
# Assistant is left alone.
def match_house(ctx, v):
    code = {p: rows for p in WORDS if (rows := coded(ctx, p)) is not None}
    if not code:
        raise Stop("Nothing is in the code yet. Run 'Copy settings into the code' first")
    here, notes, trouble = now(ctx)
    lines, steps, lists, files = [], [], {}, {}

    def put(kind, key, row):
        path = f"/api/config/{kind}/config/{key}"
        ctx.ha.call("DELETE", path) if row is None else ctx.ha.call("POST", path, row)

    for part, want in code.items():
        if part not in here:
            continue
        have = here[part]
        extra = [title(part, k, have[k]) for k in have if k not in want]
        if extra:
            notes.append(f"Only in Home Assistant, left alone: {', '.join(extra)}")
        for key, row in want.items():
            was = have.get(key)
            if was == row:
                continue
            name = title(part, key, row)
            if part == "files":
                lines.append(f"{'Change' if was is not None else 'Bring back'} the {name}")
                files[key] = row
            elif part in EDITOR:
                lines.append(f"{'Change' if was else 'Bring back'} {name}")
                steps.append(
                    Step(
                        f"Save {name}",
                        lambda a=(EDITOR[part], key, row): put(*a),
                        lambda a=(EDITOR[part], key, was): put(*a),
                    )
                )
            elif was is None:
                how = (
                    "its setup code is needed. Use 'Add a Meross device'"
                    if part == "devices"
                    else "a bridge has to be paired by hand, or come back with a Home Assistant backup"
                )
                trouble.append(f"Missing: {name}. This can't bring it back, because {how}")
            elif part == "devices":
                lines.append(f"Rename '{was}' to '{row}'")
                steps.append(
                    Step(
                        f"Rename {row}",
                        lambda k=key, n=row: ctx.remote.run("homekit", f"name {k}", n + "\n")
                        and None,
                        lambda k=key, n=was: ctx.remote.run("homekit", f"name {k}", n + "\n"),
                    )
                )
            else:
                lists[key] = row
    if lists:
        try:
            steps += bridge_steps(ctx, here["bridges"], lists)
            lines += [x for n, row in lists.items() for x in bridge_say(n, here["bridges"][n], row)]
        except Stop as e:
            trouble.append(str(e))
            lists = {}
    if files:
        steps.insert(0, put_files(ctx, files, {n: here["files"].get(n) for n in files}))
    if not steps:
        raise Stop(". ".join(trouble) or "Home Assistant already matches the code")
    return Plan(lines + trouble + notes, steps, warning=DOWN if lists or files else "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | remove_leftovers | ###
### -------------------- ###
# Job: take entities out of Home Assistant's registry that nothing provides any
# more. What came back, is still used, or belongs to an integration that has
# trouble stays.
def remove_leftovers(ctx, v):
    ask = lambda: ctx.ha.ws({"type": "config/entity_registry/list"})[0]
    states = {x["entity_id"]: x for x in ctx.ha.get("/api/states")}
    known = {r["entity_id"]: r for r in ask()}
    loaded = {
        e["entry_id"]
        for e in ctx.ha.get("/api/config/config_entries/entry")
        if e["state"] == "loaded"
    }
    name = lambda e: states[e]["attributes"].get("friendly_name") or e
    gone, stays = [], []
    for e in dict.fromkeys(v["entities"].split()):
        if e not in known or e not in states:
            continue
        if states[e]["state"] != "unavailable" or not states[e]["attributes"].get("restored"):
            stays.append(f"{name(e)} stays: it works again")
        elif known[e].get("config_entry_id") not in (None, *loaded):
            stays.append(f"{name(e)} stays: what makes it has trouble, and may bring it back")
        else:
            gone.append(e)
    found = (
        ctx.ha.ws(*({"type": "search/related", "item_type": "entity", "item_id": e} for e in gone))
        if gone
        else []
    )
    for e, near in zip(list(gone), found):
        used = [
            x
            for kind in ("automation", "script", "scene", "group")
            for x in near.get(kind, [])
            if x != e
        ]
        if used:
            gone.remove(e)
            stays.append(f"{name(e)} stays: {', '.join(sorted(used))} still uses it")
    if not gone:
        raise Stop(". ".join(stays) or "Nothing is left over any more")

    def remove():
        ctx.ha.ws(*({"type": "config/entity_registry/remove", "entity_id": e} for e in gone))
        if left := {r["entity_id"] for r in ask()} & set(gone):
            raise ApiError(f"Home Assistant still has {', '.join(sorted(left))}")
        return f"{len(gone)} removed"

    return Plan(
        [*(f"Remove {name(e)} ({e})" for e in gone), *stays],
        [Step("Remove them from Home Assistant", remove)],
        warning="This can't be undone here. If a package that didn't load made them, they come "
        "back once it loads. A card on a dashboard that shows one stays, and says it is missing.",
    )

JOBS = [
    Job(
        "remove-leftovers",
        "Remove what is left over in Home Assistant",
        "Home Assistant",
        "Takes out what Home Assistant only remembers.",
        remove_leftovers,
        (Field("entities", "What", r"[a-z0-9_.]+( [a-z0-9_.]+)*"),),
        hidden=True,
    ),
    Job(
        "change-bridge",
        "Show or hide something in Apple Home",
        "Home Assistant",
        "Puts it on a HomeKit bridge, or takes it off.",
        change_bridge,
        (
            Field(
                "bridge",
                "Bridge",
                kind="select",
                choices=lambda c: [
                    (b["title"], b["title"])
                    for b in (c.facts.get("home_assistant") or {}).get("bridges", [])
                ],
            ),
            Field(
                "entity",
                "What",
                r"[^\x00-\x1f]{1,120}",
                hint="its name in Home Assistant, or its entity ID like light.office",
            ),
            Field(
                "show",
                "Show it",
                kind="select",
                choices=lambda c: [("yes", "Yes"), ("no", "No, take it out")],
            ),
        ),
    ),
]
