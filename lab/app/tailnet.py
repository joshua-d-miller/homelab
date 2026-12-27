# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   tailnet.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Tailscale's access rules in plain words, and the jobs that
#              change them. The policy file is tailscale/policy.hujson,
#              comments and all.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import difflib, json, re

import live
from jobkit import Field, Job, Plan, Step, Stop

FILE, ADOPT = "tailscale/policy.hujson", "tailscale/adopt.json"
OURS = {'tailscale_acl.policy["policy"]': "update"}
PEOPLE = {
    "*": "everyone and everything",
    "autogroup:member": "everyone in the family network",
    "autogroup:admin": "admins",
    "autogroup:owner": "the owner",
    "autogroup:tagged": "every tagged device",
    "autogroup:shared": "people a device was shared with",
}
PLACES = {
    "*": "everything",
    "autogroup:internet": "the internet, through an exit node",
    "autogroup:self": "their own devices",
    "autogroup:member": "everyone's own devices",
    "autogroup:tagged": "every tagged device",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE FILE: JSON WITH COMMENTS AND TRAILING COMMAS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | Node | ###
### -------- ###
# One value in the policy file, and where it is in the text.
class Node:
    def __init__(self, start):
        self.start, self.end, self.value, self.items, self.keys = start, start, None, [], {}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | parse | ###
### --------- ###
# The policy as a tree that remembers where everything is, so one rule can
# change and the rest stays exactly as written.
def parse(text):
    space, strings = re.compile(r"(?:\s|//[^\n]*|/\*.*?\*/)*", re.S), re.compile(
        r'"(?:[^"\\\n]|\\.)*"'
    )
    other = re.compile(r"true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")

    def wrong(at, why):
        raise Stop(f"Line {text.count(chr(10), 0, at) + 1} of the policy: {why}")

    def skip(at):
        return space.match(text, at).end()

    def read(at, depth=0):
        n, c = Node(at), text[at : at + 1]
        if depth > 50:
            wrong(at, "too many brackets inside each other")
        if c in ("{", "["):
            close, at, n.value = "}" if c == "{" else "]", skip(at + 1), {} if c == "{" else []
            while text[at : at + 1] != close:
                if c == "{":
                    m = strings.match(text, at) or wrong(
                        at, 'expected a name in "quotes" or a closing }'
                    )
                    key, at = json.loads(m[0]), skip(m.end())
                    if text[at : at + 1] != ":":
                        wrong(at, f'expected a : after "{key}"')
                    at = skip(at + 1)
                child = read(at, depth + 1)
                if c == "{":
                    n.keys[key], n.value[key] = child, child.value
                else:
                    n.items.append(child)
                    n.value.append(child.value)
                at = skip(child.end)
                if text[at : at + 1] == ",":
                    at = skip(at + 1)
                elif text[at : at + 1] != close:
                    wrong(at, f"expected a comma or a closing {close}")
            n.end = at + 1
            return n
        m = (strings if c == '"' else other).match(text, at) or wrong(at, "expected a value")
        try:
            n.value, n.end = json.loads(m[0]), m.end()
        except ValueError:
            wrong(at, "this text has a character that isn't allowed")
        return n

    top = read(skip(0))
    if not isinstance(top.value, dict):
        wrong(0, "the file must start with {")
    if skip(top.end) != len(text):
        wrong(skip(top.end), "there is something after the closing }")
    return top

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | same | ###
### -------- ###
# Whether two versions of the policy mean the same. Comments and spacing
# don't count.
def same(a, b):
    try:
        return parse(a).value == parse(b).value
    except Stop:
        return a.strip() == b.strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | rows | ###
### -------- ###
# Every rule that lets someone reach something.
def rows(text):
    top, out = parse(text), []
    for kind in ("grants", "acls"):
        for i, node in enumerate(top.keys[kind].items if kind in top.keys else []):
            r = node.value if isinstance(node.value, dict) else {}
            dst, ports = r.get("dst", []), r.get("ip", [])
            if kind == "acls":  # "host:22,80" holds both. An IPv6 address is written in brackets
                pairs = [d.rpartition(":") for d in dst]
                dst, sets = [p[0] for p in pairs], {p[2] for p in pairs}
                ports = sets.pop().split(",") if len(sets) == 1 else None
            out.append(
                {
                    "id": f"{kind}-{i}",
                    "kind": kind,
                    "node": node,
                    "value": r,
                    "src": r.get("src", []),
                    "dst": dst,
                    "ports": ports,
                }
            )
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | person | ###
### ---------- ###
# Who or what a name in the policy stands for.
def person(x, table=PEOPLE):
    kind, _, name = x.partition(":")
    return table.get(x) or (
        f"the group '{name}'"
        if kind == "group"
        else f"devices tagged '{name}'" if kind == "tag" else x
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | sentence | ###
### ------------ ###
# A rule in words.
def sentence(r):
    who, to = (
        " and ".join(map(person, r["src"])) or "nobody",
        " and ".join(person(d, PLACES) for d in r["dst"]) or "nothing",
    )
    ports = (
        ""
        if r["ports"] and "*" in r["ports"]
        else (
            " with different ports for each"
            if r["ports"] is None
            else " on port " + ", ".join(r["ports"]) if r["ports"] else ""
        )
    )
    return f"{who[0].upper() + who[1:]} can reach {to}{ports}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | view | ###
### -------- ###
# Everything the Tailscale page shows. Comes from Tailscale itself, not from
# the code.
def view(live_text, code_text):
    try:
        found, value = rows(live_text), parse(live_text).value
    except Stop as e:
        return {
            "error": str(e),
            "text": live_text,
            "rules": [],
            "names": [],
            "taken_over": bool(code_text.strip()),
            "differs": not same(live_text, code_text),
        }
    show = lambda v: ", ".join(map(str, v)) if isinstance(v, list) else str(v)
    names = (
        [
            [f"Group '{k.removeprefix('group:')}'", show(v)]
            for k, v in value.get("groups", {}).items()
        ]
        + [[f"Name '{k}'", show(v)] for k, v in value.get("hosts", {}).items()]
        + [
            [f"Tag '{k.removeprefix('tag:')}'", "can be given out by " + (show(v) or "admins")]
            for k, v in value.get("tagOwners", {}).items()
        ]
    )
    auto = value.get("autoApprovers", {})
    names += [
        [f"Route {k}", f"approved by itself when {show(v)} offers it"]
        for k, v in auto.get("routes", {}).items()
    ] + (
        [["Exit node", f"approved by itself when {show(auto['exitNode'])} offers it"]]
        if auto.get("exitNode")
        else []
    )
    names += [
        [
            "SSH",
            f"{show([person(x) for x in r.get('src', [])])} to "
            f"{show([person(x, PLACES) for x in r.get('dst', [])])} as {show(r.get('users', []))}",
        ]
        for r in value.get("ssh", [])
    ]
    return {
        "rules": [
            {
                "id": r["id"],
                "text": sentence(r),
                "edits": r["ports"] is not None,
                "form": {
                    "who": ", ".join(r["src"]),
                    "to": ", ".join(r["dst"]),
                    "ports": ", ".join(r["ports"] or []),
                },
            }
            for r in found
        ],
        "names": names,
        "tests": len(value.get("tests", [])),
        "text": live_text,
        "taken_over": bool(code_text.strip()),
        "differs": not same(live_text, code_text),
        "error": "",
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# CHANGING THE TEXT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------- ###
### | written | ###
### ----------- ###
# A rule the way the policy file writes it.
def written(kind, v, old=None):
    split = lambda t: [x.strip() for x in t.split(",") if x.strip()]
    src, dst, ports = split(v["who"]), split(v["to"]), split(v["ports"]) or ["*"]
    if kind == "grants":
        return json.dumps(
            {
                **(old or {}),
                "src": src,
                "dst": dst,
                **({"ip": ports} if v["ports"] or not old or "ip" in old else {}),
            },
            ensure_ascii=False,
        )
    if any(":" in p for p in ports):
        raise Stop(
            "Ports: this policy uses the older kind of rule, so use numbers only, like 443 or "
            "8000-8100"
        )
    return json.dumps(
        {
            **(old or {"action": "accept"}),
            "src": src,
            "dst": [f"{d}:{','.join(ports)}" for d in dst],
        },
        ensure_ascii=False,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | added | ###
### --------- ###
# The policy with one more rule. The rest of the text stays as it is.
def added(text, v):
    top = parse(text)
    kind = next((k for k in ("grants", "acls") if k in top.keys), None)
    if not kind:
        return (
            text[: top.start + 1]
            + '\n\t"grants": [\n\t\t'
            + written("grants", v)
            + ",\n\t],"
            + text[top.start + 1 :]
        )
    node, new = top.keys[kind], written(kind, v)
    if not node.items:
        return text[: node.start + 1] + f"\n\t\t{new},\n\t" + text[node.start + 1 :]
    last = node.items[-1]
    indent = re.search(r"[ \t]*$", text[: last.start])[0] or "\t\t"
    return text[: last.end] + f",\n{indent}{new}" + text[last.end :]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | pick | ###
### -------- ###
# One rule, by its ID.
def pick(text, rule):
    found = next((r for r in rows(text) if r["id"] == rule), None)
    if not found:
        raise Stop("That rule is no longer there. Reload the page")
    return found

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | replaced | ###
### ------------ ###
# The policy with another version of one rule.
def replaced(text, rule, v):
    r = pick(text, rule)
    return text[: r["node"].start] + written(r["kind"], v, r["value"]) + text[r["node"].end :]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | removed | ###
### ----------- ###
# The policy without one rule, and without the comment that was about it.
def removed(text, rule):
    n = pick(text, rule)["node"]
    end = re.compile(r"[ \t]*,?[ \t]*(?://[^\n]*)?").match(text, n.end).end()
    # Comment lines straight above a rule are about that rule.
    start = re.search(r"(?:\n[ \t]*//[^\n]*)*\s*$", text[: n.start]).start()
    return text[:start] + text[end:]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE JOBS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | policy | ###
### ---------- ###
# The policy in the code. Stops when Tailscale has a different one.
def policy(ctx):
    text = ctx.code.read(FILE)
    if not text.strip():
        raise Stop(
            "Tailscale's rules are not in the code yet. Run 'Copy Tailscale's rules into the "
            "code' first. It changes nothing in Tailscale"
        )
    if not same(ctx.tailscale.policy(), text):
        raise Stop(
            "Tailscale's rules were changed somewhere else. Run 'Copy Tailscale's rules into "
            "the code' to keep that change, or 'Match Tailscale to the code' to put it back"
        )
    return text

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# The plan for a new policy. Tailscale checks it before anything is applied.
def change(ctx, old, new, lines):
    parse(new)
    if new.strip() == old.strip():
        raise Stop("Nothing is different")
    # Tailscale itself checks the new file here, with its tests
    tf = ctx.code.plan("tailscale", {FILE: new}, OURS)
    diff = "\n".join(
        difflib.unified_diff(old.splitlines(), new.splitlines(), "now", "after", lineterm="", n=2)
    )

    def works():
        live.internet(None, None, None)
        if not same(ctx.tailscale.policy(), new):
            raise Stop("Tailscale has something different from what was sent")
        return "Tailscale has the new rules"

    return Plan(
        lines + ["Tailscale checked the new rules and accepts them"],
        [Step("Change Tailscale", tf.apply, tf.undo), Step("Read it back", works)],
        detail=diff,
        discard=tf.discard,
        confirm="Turn off Wi-Fi on your phone, turn on Tailscale, and open one of your apps.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | add_access | ###
### -------------- ###
# Job: lets someone reach something.
def add_access(ctx, v):
    old = policy(ctx)
    new = added(old, v)
    line = sentence(next(r for r in rows(new) if r["id"] not in {x["id"] for x in rows(old)}))
    return change(
        ctx,
        old,
        new,
        [f"Add: {line}"]
        + (
            [
                "The policy still has a rule that lets everyone reach everything, so this adds "
                "nothing until that one is gone"
            ]
            if any(r["src"] == ["*"] and r["dst"] == ["*"] for r in rows(old))
            else []
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | edit_access | ###
### --------------- ###
# Job: changes a rule.
def edit_access(ctx, v):
    old = policy(ctx)
    new = replaced(old, v["rule"], v)
    return change(
        ctx,
        old,
        new,
        [f"Before: {sentence(pick(old, v['rule']))}", f"After: {sentence(pick(new, v['rule']))}"],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | remove_access | ###
### ----------------- ###
# Job: deletes a rule.
def remove_access(ctx, v):
    old = policy(ctx)
    return change(
        ctx,
        old,
        removed(old, v["rule"]),
        [f"Delete: {sentence(pick(old, v['rule']))}", "Tailscale blocks whatever no rule allows"],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | edit_policy | ###
### --------------- ###
# Job: saves the whole policy file as it was typed.
def edit_policy(ctx, v):
    old, new = policy(ctx), v["text"].replace("\r\n", "\n").strip() + "\n"
    a, b = ({sentence(r) for r in rows(t)} for t in (old, new))
    return change(
        ctx,
        old,
        new,
        [f"No longer: {x}" for x in sorted(a - b)] + [f"New: {x}" for x in sorted(b - a)]
        or ["Change the policy file. Who can reach what stays the same"],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | copy_policy | ###
### --------------- ###
# Job: takes Tailscale's rules into the code. Changes nothing in Tailscale.
def copy_policy(ctx, v):
    old, now = ctx.code.read(FILE), ctx.tailscale.policy()
    parse(now)
    if now.strip() == old.strip():
        raise Stop("The code already has Tailscale's rules as they are")
    adopt = {} if old.strip() else {"policy": "acl"}
    tf = ctx.code.plan("tailscale", {FILE: now, ADOPT: adopt}, {})

    def do():
        tf.apply()
        ctx.code.write(ADOPT, {})

    return Plan(
        [
            f"Copy Tailscale's policy file into the code ({len(rows(now))} rules). Nothing in "
            "Tailscale changes"
        ],
        [Step("Copy it", do)],
        detail="\n".join(
            difflib.unified_diff(
                old.splitlines(), now.splitlines(), "in the code", "in Tailscale", lineterm="", n=2
            )
        ),
        discard=tf.discard,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | match_policy | ###
### ---------------- ###
# Job: puts Tailscale back to what the code says.
def match_policy(ctx, v):
    code = ctx.code.read(FILE)
    now = ctx.tailscale.policy()
    if not code.strip():
        raise Stop("Tailscale's rules are not in the code yet")
    if same(now, code):
        raise Stop("Tailscale already matches the code")
    a, b = ({sentence(r) for r in rows(t)} for t in (now, code))
    p = change(
        ctx,
        now,
        code,
        [f"No longer: {x}" for x in sorted(a - b)] + [f"Back: {x}" for x in sorted(b - a)]
        or ["Put the policy file back"],
    )
    p.steps[0].undo = None  # the code already says this, so there is nothing to go back to
    p.confirm = ""
    return p

LIST = r"[\w@.*:/+\-, \[\]]{1,500}"
rule = Field(
    "rule",
    "Rule",
    kind="select",
    choices=lambda c: (
        [(r["id"], r["text"]) for r in view(c.code.read(FILE), "")["rules"]]
        if c.code.read(FILE).strip()
        else []
    ),
)
SHAPE = (
    Field(
        "who",
        "Who",
        LIST,
        hint="emails, group:kids, tag:server, autogroup:member (everyone) or autogroup:admin. "
        "Separate with commas",
    ),
    Field(
        "to",
        "Can reach",
        LIST,
        hint="an address like 10.0.10.15, a network like 10.0.10.0/24, tag:server, or * for "
        "everything",
    ),
    Field(
        "ports",
        "On ports",
        r"[\w:*\-, ]{1,200}",
        optional=True,
        hint="like 443 or 443, 8443. Blank means every port",
    ),
)
JOBS = [
    Job(
        "copy-tailscale",
        "Copy Tailscale's rules into the code",
        "Tailscale",
        "Run once to start, or after a change in Tailscale.",
        copy_policy,
    ),
    Job(
        "match-tailscale",
        "Match Tailscale to the code",
        "Tailscale",
        "Puts back rules changed outside the code.",
        match_policy,
    ),
    Job(
        "add-access",
        "Let someone reach something",
        "Tailscale",
        "Adds one Tailscale rule.",
        add_access,
        SHAPE,
        hidden=True,
    ),
    Job(
        "edit-access",
        "Change a Tailscale rule",
        "Tailscale",
        "The rest of the file stays as written.",
        edit_access,
        (rule, *SHAPE),
        hidden=True,
    ),
    Job(
        "remove-access",
        "Delete a Tailscale rule",
        "Tailscale",
        "The rest of the file stays as written.",
        remove_access,
        (rule,),
        hidden=True,
    ),
    Job(
        "edit-policy",
        "Edit the whole Tailscale policy",
        "Tailscale",
        "For groups, tags, SSH and tests. Tailscale checks it before anything changes.",
        edit_policy,
        (
            Field(
                "text",
                "Policy file",
                r"[^\x00]{2,50000}",
                kind="textarea",
                default=lambda c: c.code.read(FILE),
            ),
        ),
        hidden=True,
    ),
]
