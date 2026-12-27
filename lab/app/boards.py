# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   boards.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Home Assistant dashboards as files in git: shown as cards,
#              changed one card at a time, and published as a job.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import collections, difflib, functools, json, re, textwrap

import yaml

from jobkit import Field, Job, Plan, Step, Stop

ENTITY = re.compile(
    r"\b(?:light|switch|media_player|fan|climate|scene|script|cover|lock|sensor|binary_sensor|input_\w+|automation|button|vacuum|humidifier|weather|remote|number|select|camera|person|calendar|todo|timer|alarm_control_panel)\.[a-z0-9_]+\b"
)
# safe to put in front of a child
KIDS = (
    "light",
    "scene",
    "script",
    "media_player",
    "fan",
    "humidifier",
    "input_select",
    "input_boolean",
)
URL = r"[a-z0-9][a-z0-9_-]{0,60}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE FILE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | read | ###
### -------- ###
# Turns YAML into plain data. Dates become text, because Home Assistant
# takes JSON.
def read(text):
    try:
        data = yaml.safe_load(text)
        data = json.loads(json.dumps(data, default=str))
    except yaml.YAMLError as e:
        at = getattr(e, "problem_mark", None)
        raise Stop(
            f"The YAML has a mistake{f' on line {at.line + 1}' if at else ''}: "
            f"{getattr(e, 'problem', '') or e}"
        ) from None
    except (RecursionError, ValueError):
        raise Stop("The YAML refers to itself, so it can't be used") from None
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("views"), list)
        or not all(isinstance(v, dict) for v in data["views"])
    ):
        raise Stop("A dashboard needs a list of views at the top level")
    return data

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | dump | ###
### -------- ###
# Writes data as YAML the way every file here is written.
def dump(value):
    return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=10**6)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | step | ###
### -------- ###
# The part of a YAML node that one step of a path points at.
def step(node, key):
    if isinstance(node, yaml.SequenceNode) and key.isdigit() and int(key) < len(node.value):
        return node.value[int(key)]
    for k, v in node.value if isinstance(node, yaml.MappingNode) else ():
        if k.value == key:
            return v
    raise Stop("That card is no longer there. Reload the page")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | compose | ###
### ----------- ###
# Parses YAML but keeps where everything is in the text.
@functools.lru_cache(4)
def compose(text):
    return yaml.compose(text, Loader=yaml.SafeLoader)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | find | ###
### -------- ###
# The YAML node at a path such as "views.0.cards.2".
def find(text, path):
    node = compose(text)
    for key in path.split("."):
        node = step(node, key)
    return node

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | last_line | ###
### ------------- ###
# The last line that belongs to a node. PyYAML's own end mark can run past
# blank lines and comments.
def last_line(node):
    if isinstance(node, yaml.ScalarNode):
        return node.end_mark.line - (
            node.end_mark.column == 0 and node.end_mark.line > node.start_mark.line
        )
    if node.flow_style or not node.value:
        return node.end_mark.line
    child = node.value[-1]
    return (
        max(last_line(child[1]), child[0].end_mark.line)
        if isinstance(child, tuple)
        else last_line(child)
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | spans | ###
### --------- ###
# The lines of every item in a list, each with the comments straight above
# it, and how far the dashes are indented.
def spans(text, path):
    seq, lines = find(text, path), text.split("\n")
    if not isinstance(seq, yaml.SequenceNode):
        raise Stop("That is not a list of cards")
    if seq.flow_style and seq.value:
        raise Stop("These cards are written on one line. Change them under 'Edit the YAML'")
    dash, out, floor = seq.start_mark.column, [], -1
    for node in seq.value:
        start = node.start_mark.line
        # an item can start on the line after its dash
        while not lines[start][dash:].startswith("-"):
            start -= 1
        top = start
        while top - 1 > floor and re.match(rf"\s{{{dash},}}#", lines[top - 1]):
            top -= 1
        floor = last_line(node)
        out.append((top, floor + 1, start))
    return out, dash, lines

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | source | ###
### ---------- ###
# A card exactly as written, comments included.
def source(text, path):
    parent, i = split(path)
    node, (items, _, lines) = find(text, path), spans(text, parent)
    column = node.start_mark.column
    return "\n".join(l[column:] for l in lines[node.start_mark.line : items[i][1]]) + "\n"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | block | ###
### --------- ###
# A card as list-item lines. YAML text keeps its own comments and layout.
def block(card, dash):
    body = textwrap.dedent(card).strip("\n") if isinstance(card, str) else dump(card).rstrip("\n")
    rows = body.split("\n")
    return [" " * dash + "- " + rows[0]] + [
        " " * (dash + 2) + r if r.strip() else "" for r in rows[1:]
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | split | ###
### --------- ###
# Splits the path of a card into the path of its list and its place in it.
def split(path):
    parent, _, index = path.rpartition(".")
    if not index.isdigit():
        raise Stop("That is not a card")
    return parent, int(index)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | replace | ###
### ----------- ###
# Puts another card in the place of the one at `path`. The rest of the file,
# comments included, stays as it is.
def replace(text, path, card):
    parent, i = split(path)
    find(text, path)
    items, dash, lines = spans(text, parent)
    _, to, start = items[i]
    return "\n".join(lines[:start] + block(card, dash) + lines[to:])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | remove | ###
### ---------- ###
# Takes the card at `path` out of the text.
def remove(text, path):
    parent, i = split(path)
    find(text, path)
    items, dash, lines = spans(text, parent)
    a, b, _ = items[i]
    rest = lines[:a] + lines[b:]
    if len(items) == 1:  # an empty list has to be written out
        rest[a - 1] = re.sub(r":\s*(#.*)?$", ": []", rest[a - 1])
    return "\n".join(rest)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | move | ###
### -------- ###
# Swaps a card with the one above or below it.
def move(text, path, way):
    parent, i = split(path)
    items, _, lines = spans(text, parent)
    j = i + (1 if way == "down" else -1)
    if not (0 <= i < len(items) and 0 <= j < len(items)):
        raise Stop("It is already at the end")
    (a, b, _), (c, d, _) = items[min(i, j)], items[max(i, j)]
    return "\n".join(lines[:a] + lines[c:d] + lines[b:c] + lines[a:b] + lines[d:])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | add | ###
### ------- ###
# Put cards at the end of the list at this path. The list may be empty or
# not there yet.
def add(text, path, cards):
    parent, _, key = path.rpartition(".")
    holder = find(text, parent)
    there = isinstance(holder, yaml.MappingNode) and any(k.value == key for k, _ in holder.value)
    if there and find(text, path).value:
        items, dash, lines = spans(text, path)
        at = items[-1][1]
        return "\n".join(lines[:at] + [l for c in cards for l in block(c, dash)] + lines[at:])
    if holder.flow_style:
        raise Stop("This part is written on one line. Change it under 'Edit the YAML'")
    lines, dash = text.split("\n"), holder.start_mark.column
    new = [" " * dash + key + ":"] + [l for c in cards for l in block(c, dash + 2)]
    if there:
        k, v = next((k, v) for k, v in holder.value if k.value == key)
        return "\n".join(
            lines[: k.start_mark.line]
            + ([lines[k.start_mark.line][: k.start_mark.column] + new[0].strip()] + new[1:])
            + lines[max(k.end_mark.line, last_line(v)) + 1 :]
        )
    at = last_line(holder) + 1
    return "\n".join(lines[:at] + new + lines[at:])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT THE PAGE SHOWS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------ ###
### | entities | ###
### ------------ ###
# Every entity ID mentioned anywhere in a value, each one once.
def entities(value):
    return list(dict.fromkeys(ENTITY.findall(json.dumps(value, ensure_ascii=False))))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | outline | ###
### ----------- ###
# The dashboard as nested boxes. Every card has the path that the changes
# below use.
def outline(text, states):
    data = read(text)
    name = lambda e: states.get(e, {}).get("attributes", {}).get("friendly_name") or e

    def written(path):
        try:
            return source(text, path)
        except Stop:  # cards on one line can be seen here and changed in the YAML
            return ""

    def card(c, path):
        if not isinstance(c, dict):
            return {
                "path": path,
                "title": str(c)[:60],
                "type": "text",
                "entities": [],
                "missing": [],
                "cards": None,
                "yaml": written(path),
            }
        inner, own = c.get("cards"), {k: v for k, v in c.items() if k not in ("cards", "card")}
        used = entities(own) or entities(c.get("card"))
        title = next(
            (
                str(c[k])
                for k in ("name", "title", "heading", "primary")
                if isinstance(c.get(k), (str, int))
                and str(c[k]).strip()
                and "{" not in str(c[k])
                and "[[" not in str(c[k])
            ),
            "",
        ) or (name(used[0]) if used else "")
        if not title and isinstance(c.get("content"), str):
            title = " ".join(
                re.sub(r"{[%{].*?[%}]}|[#*_`<>]", " ", c["content"], flags=re.S).split()
            )[:60]
        return {
            "path": path,
            "title": title
            or str(c.get("type", "card")).removeprefix("custom:").replace("-", " ").capitalize(),
            "type": str(c.get("type", "button")),
            "entities": used,
            "state": states[used[0]]["state"] if used and used[0] in states else "",
            "missing": (
                [e for e in entities(c) if states and e not in states]
                if not isinstance(inner, list)
                else [e for e in used if states and e not in states]
            ),
            "cards": cards(inner, path + ".cards") if isinstance(inner, list) else None,
            "yaml": written(path),
        }

    def cards(rows, path):
        return [card(c, f"{path}.{i}") for i, c in enumerate(rows)]

    views = []
    for i, v in enumerate(data["views"]):
        here, groups = f"views.{i}", []
        if isinstance(v.get("sections"), list):
            for n, s in enumerate(v["sections"]):
                if isinstance(s, dict):
                    groups.append(
                        {
                            "path": f"{here}.sections.{n}.cards",
                            "title": str(s.get("title") or f"Section {n + 1}"),
                            "cards": cards(s.get("cards") or [], f"{here}.sections.{n}.cards"),
                        }
                    )
        if isinstance(v.get("cards"), list) or not groups:
            groups.append(
                {
                    "path": f"{here}.cards",
                    "title": "",
                    "cards": cards(v.get("cards") or [], f"{here}.cards"),
                }
            )
        views.append(
            {
                "path": here,
                "title": str(v.get("title") or v.get("path") or f"View {i + 1}"),
                "groups": groups,
            }
        )
    return views

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | like | ###
### -------- ###
# A card for this entity in the style the view already uses: a copy of one
# for the same kind of thing.
def like(view, entity, name):
    kind = entity.split(".")[0]

    def every(node):
        if isinstance(node, dict):
            if (
                "type" in node
                and "cards" not in node
                and [e for e in entities(node)]
                and {e.split(".")[0] for e in entities(node)} == {kind}
                and len(entities(node)) == 1
            ):
                yield node
            for v in node.values():
                yield from every(v)
        elif isinstance(node, list):
            for v in node:
                yield from every(v)

    model = next(every(view), None)
    if model:
        new = json.loads(json.dumps(model).replace(entities(model)[0], entity))
        for k in ("name", "primary", "title"):
            if k in new:
                new[k] = name
        return new
    new = {"type": "tile", "entity": entity, "name": name}
    if kind in ("scene", "script"):
        new["tap_action"] = {
            "action": "perform-action",
            "perform_action": "scene.turn_on" if kind == "scene" else entity,
            **({"target": {"entity_id": entity}} if kind == "scene" else {}),
        }
    if kind == "light":
        new["features"] = [{"type": "light-brightness"}]
    return new

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | suggestions | ###
### --------------- ###
# For each view: things in the same room that it doesn't show yet, and cards
# that point at something that's gone.
def suggestions(data, states, registry):
    reg, devices, areas = registry["entities"], registry["devices"], registry["areas"]
    area = lambda e: reg.get(e, {}).get("area_id") or devices.get(
        reg.get(e, {}).get("device_id"), {}
    ).get("area_id")
    name = lambda e: states[e]["attributes"].get("friendly_name") or e
    out = []
    for i, v in enumerate(data["views"]):
        used, title = set(entities(v)), str(v.get("title") or v.get("path") or "")
        rooms = collections.Counter(a for e in used if (a := area(e)))
        words = {w for w in re.findall(r"[a-z]{3,}", title.lower())} - {
            "home",
            "room",
            "the",
            "kids",
        }
        # The view's own room: one named like the view, or else where most of what it shows is.
        room = next(
            (a for a, n in areas.items() if words & set(re.findall(r"[a-z]{3,}", n.lower()))), None
        ) or (rooms.most_common(1)[0][0] if rooms else None)
        found = []
        for e in sorted(states):
            kind = e.split(".")[0]
            if (
                kind not in KIDS
                or e in used
                or states[e]["state"] == "unavailable"
                or reg.get(e, {}).get("hidden_by")
                or reg.get(e, {}).get("entity_category")
                or reg.get(e, {}).get("platform") == "meross_lan"
            ):
                continue
            if room and area(e) == room:
                why = f"Also in {areas[room]}"
            elif kind in ("scene", "script") and words & set(
                re.findall(r"[a-z]{3,}", (e + " " + name(e)).lower())
            ):
                why = f"Named after {title}"
            else:
                continue
            found.append(
                {
                    "entity": e,
                    "name": name(e),
                    "why": why,
                    "kind": kind,
                    "yaml": dump(like(v, e, name(e))),
                }
            )
        out.append(
            {
                "view": f"views.{i}",
                "room": areas.get(room, ""),
                "add": sorted(found, key=lambda s: (KIDS.index(s["kind"]), s["name"]))[:12],
                "gone": [
                    e
                    for e in used
                    if states
                    and e not in states
                    and e.split(".")[0] not in ("button", "number", "select")
                ],
            }
        )
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | ideas | ###
### --------- ###
# Cards that need nothing but Home Assistant itself.
def ideas(states):
    weather = next((e for e in sorted(states) if e.startswith("weather.")), None)
    count = (
        "{% set d = (strptime('2027-06-15', '%Y-%m-%d').date() - now().date()).days %}\n"
        "{% if d > 0 %}\n## {{ d }} sleeps until summer vacation\n{% elif d == 0 %}\n## Today "
        "is the day!\n{% endif %}\n"
    )
    night = (
        "{% set h = now().hour %}\n## {{ 'Good morning!' if 5 <= h < 12 else 'Time to wind "
        "down' if h >= 19 else 'Hello!' }}\n"
    )
    out = [
        {
            "title": "Countdown",
            "about": "Sleeps until a birthday or a trip. Change the date and the words.",
            "card": {"type": "markdown", "content": count},
        },
        {
            "title": "Greeting for the time of day",
            "about": "Good morning, hello, or time to wind down.",
            "card": {"type": "markdown", "content": night},
        },
        {
            "title": "Clock",
            "about": "A big clock.",
            "card": {"type": "clock", "clock_size": "large"},
        },
        {
            "title": "Heading",
            "about": "Names a group of cards.",
            "card": {"type": "heading", "heading": "My lights", "icon": "mdi:lightbulb"},
        },
    ]
    if weather:
        out.append(
            {
                "title": "Weather",
                "about": "Today and the next days.",
                "card": {
                    "type": "weather-forecast",
                    "entity": weather,
                    "show_forecast": True,
                    "forecast_type": "daily",
                },
            }
        )
    bed = next(
        (
            e
            for e in sorted(states)
            if e.startswith(("scene.", "script.")) and re.search("bed|night|sleep", e)
        ),
        None,
    )
    if bed:
        out.append(
            {"title": "Bedtime button", "about": f"Runs {bed}.", "card": like({}, bed, "Bedtime")}
        )
    return [{**i, "yaml": dump(i.pop("card"))} for i in out]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# DRAFTS AND PUBLISHING
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------- ###
### | published | ###
### ------------- ###
# The dashboard as it is in git, or "" when it is not in the code.
def published(ctx, url):
    try:
        return (ctx.root / "dashboards" / f"{url}.yaml").read_text()
    except FileNotFoundError:
        return ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | draft_file | ###
### -------------- ###
# Where the draft of a dashboard is kept. Refuses a name that is not a
# dashboard address, because it becomes part of a path.
def draft_file(ctx, url):
    if not re.fullmatch(URL, url):
        raise Stop("There is no such dashboard")
    return ctx.state / "drafts" / f"{url}.yaml"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | draft | ###
### --------- ###
# The draft of a dashboard, or the published text when there is none.
def draft(ctx, url):
    f = draft_file(ctx, url)
    return f.read_text() if f.exists() else published(ctx, url)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | in_home_assistant | ###
### --------------------- ###
# The dashboard as Home Assistant has it right now.
def in_home_assistant(ctx, url):
    return ctx.ha.ws({"type": "lovelace/config", "url_path": url, "force": True})[0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | listing | ###
### ----------- ###
# The dashboards in Home Assistant that can be edited here.
def listing(ctx):
    rows = ctx.ha.ws({"type": "lovelace/dashboards/list"})[0]
    return [
        {
            "url": r["url_path"],
            "title": r["title"],
            "in_code": bool(published(ctx, r["url_path"])),
            "draft": draft_file(ctx, r["url_path"]).exists(),
        }
        for r in rows
        if r.get("mode") == "storage" and re.fullmatch(URL, r["url_path"])
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | show | ###
### -------- ###
# Everything the Dashboards tab needs for one dashboard: its cards in words,
# its YAML, and suggestions.
def show(ctx, url):
    text = draft(ctx, url)
    if not text:
        return {"url": url, "in_code": False}
    ha = ctx.ha
    states = {s["entity_id"]: s for s in ha.get("/api/states")}
    e, d, a = ha.ws(*({"type": f"config/{t}_registry/list"} for t in ("entity", "device", "area")))
    registry = {
        "entities": {x["entity_id"]: x for x in e},
        "devices": {x["id"]: x for x in d},
        "areas": {x["area_id"]: x["name"] for x in a},
    }
    data, base = read(text), published(ctx, url)
    diff = [
        x
        for x in difflib.unified_diff(base.splitlines(), text.splitlines(), lineterm="", n=0)
        if x[:1] in "+-" and x[:3] not in ("+++", "---")
    ]
    pickable = [
        {"entity": i, "name": s["attributes"].get("friendly_name") or i}
        for i, s in sorted(states.items())
        if i.split(".")[0]
        in (*KIDS, "sensor", "binary_sensor", "climate", "switch", "weather", "calendar")
    ]
    return {
        "url": url,
        "in_code": True,
        "views": outline(text, states),
        "text": text,
        "draft": draft_file(ctx, url).exists(),
        "changed": len(diff),
        "entities": pickable,
        "suggest": suggestions(data, states, registry),
        "ideas": ideas(states),
        "open": f"{ha.url}/{url}",
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | as_cards | ###
### ------------ ###
# Pasted YAML: one card, or a list of cards.
def as_cards(text):
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        at = getattr(e, "problem_mark", None)
        raise Stop(
            f"The YAML has a mistake{f' on line {at.line + 1}' if at else ''}: "
            f"{getattr(e, 'problem', '') or e}"
        ) from None
    if isinstance(data, dict) and "views" in data:
        raise Stop("That is a whole dashboard. Paste it under 'Edit the YAML' instead")
    if isinstance(data, dict) and "type" in data:
        return [text]
    if isinstance(data, list) and data and all(isinstance(c, dict) and "type" in c for c in data):
        return [dump(c) for c in data]
    raise Stop("A card starts with 'type:'. Paste one card, or a list of them")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# One change to the draft. Nothing reaches Home Assistant until the draft is
# published.
def change(ctx, url, body):
    f, op, path = draft_file(ctx, url), body.get("op"), str(body.get("path", ""))
    if op == "discard":
        f.unlink(missing_ok=True)
        return
    text = draft(ctx, url)
    given = str(body.get("yaml", "")).replace("\r\n", "\n").replace("\t", "  ")
    if op == "fetch":
        new = dump(in_home_assistant(ctx, url))
    elif op == "text":
        new = given
    elif not text:
        raise Stop("Bring this dashboard into the code first")
    elif not re.fullmatch(r"views(\.\w+)+", path):
        raise Stop("That card is no longer there. Reload the page")
    elif op == "remove":
        new = remove(text, path)
    elif op == "move":
        new = move(text, path, body.get("way"))
    elif op == "replace":
        cards = as_cards(given)
        if len(cards) != 1:
            raise Stop("Put one card here")
        new = replace(text, path, cards[0])
    elif op == "add":
        if body.get("entity"):
            view = read(text)["views"][int(path.split(".")[1])]
            entity = str(body["entity"])
            if not re.fullmatch(r"^[a-z_]+\.[a-z0-9_]+$", entity):
                raise Stop("Pick something from the list")
            given = dump(like(view, entity, str(body.get("name") or entity)[:60]))
        new = add(text, path, as_cards(given))
    else:
        raise Stop("That can't be done here")
    if not new.strip():
        raise Stop("The dashboard would be empty")
    read(new)  # never keep a draft that can't be read
    f.parent.mkdir(mode=0o700, exist_ok=True)
    if new.rstrip() == published(ctx, url).rstrip():
        f.unlink(missing_ok=True)
    else:
        f.write_text(new.rstrip("\n") + "\n")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | choices | ###
### ----------- ###
# The dashboards that can be published: those in the code or with a draft.
def choices(ctx):
    files = {p.stem for p in (ctx.root / "dashboards").glob("*.yaml")} | {
        p.stem for p in (ctx.state / "drafts").glob("*.yaml")
    }
    return [(n, n) for n in sorted(files)]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | publish | ###
### ----------- ###
# Job: sends the draft to Home Assistant and saves it in git. The preview
# shows every line that changes.
def publish(ctx, v):
    url = v["dashboard"]
    text, was = draft(ctx, url), published(ctx, url)
    new, old = read(text), in_home_assistant(ctx, url)
    if old == new and text == was:
        raise Stop("Home Assistant already has this version")
    diff = list(
        difflib.unified_diff(
            dump(old).splitlines(),
            dump(new).splitlines(),
            "in Home Assistant",
            "after",
            lineterm="",
            n=2,
        )
    )
    file, waiting = ctx.root / "dashboards" / f"{url}.yaml", draft_file(ctx, url)
    send = (
        lambda c: ctx.ha.ws({"type": "lovelace/config/save", "url_path": url, "config": c}) and None
    )

    def save():
        send(new)
        file.parent.mkdir(exist_ok=True)
        file.write_text(text)

    def back():
        send(old)
        waiting.parent.mkdir(mode=0o700, exist_ok=True)
        waiting.write_text(text)  # the work isn't lost
        file.write_text(was) if was else file.unlink(missing_ok=True)

    def check():
        if in_home_assistant(ctx, url) != new:
            raise Stop("Home Assistant saved something different")
        waiting.unlink(missing_ok=True)

    states = {s["entity_id"] for s in ctx.ha.get("/api/states")}
    # Services such as light.turn_on look like entities, so only the ones after "entity" count.
    gone = sorted(
        {
            e
            for e in re.findall(r'"entity(?:_id)?": "([a-z_]+\.[a-z0-9_]+)"', json.dumps(new))
            if e not in states
        }
    )
    warning = (
        [f"Home Assistant doesn't have {', '.join(gone[:6])}, so those cards will show a warning."]
        if gone
        else []
    )
    if was and read(was) != old:
        warning.append(
            "Someone changed this dashboard in Home Assistant since it was last published. "
            "Publishing replaces that. To keep it, cancel and use 'Take over from Home "
            "Assistant'."
        )
    added = sum(d.startswith("+") for d in diff[2:])
    return Plan(
        (
            [
                f"Publish the '{url}' dashboard",
                f"{added} lines added, {sum(d.startswith('-') for d in diff[2:])} removed",
            ]
            if diff
            else [f"Save '{url}' in the code. Home Assistant already shows the same"]
        ),
        [Step("Send it to Home Assistant", save, back), Step("Read it back", check)],
        detail="\n".join(diff),
        warning=" ".join(warning),
        after="Open screens update by themselves. Check it as your child's Home Assistant user, "
        "not your own.",
    )

JOBS = [
    Job(
        "publish-dashboard",
        "Publish a dashboard",
        "Home Assistant",
        "Sends the version in the code, or your draft.",
        publish,
        (Field("dashboard", "Dashboard", kind="select", choices=choices),),
    )
]
