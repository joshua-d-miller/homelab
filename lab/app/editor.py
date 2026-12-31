# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   editor.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Changes a file of the code from the page. Nothing is saved
#              before the preview shows what it does to the real system.
#
#   Known limitations
#     - settings.tf may only hold plain settings. Code that reads files, runs
#       programs or uses a variable is refused, because the page would then
#       do that with its own rights.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import hashlib, json, re, yaml

import byhand, firewall, house, lists, source, tailnet, wifi, words
from adopt import KINDS, SYSTEMS
from clients import ApiError
from jobkit import Field, Job, Plan, Step, Stop

LISTS = ("sites", "reservations", "blocklists", "allowed", "rules", "lists")
FILES = {
    *(f"opnsense/{x}.json" for x in LISTS),
    *("opnsense/settings.tf", "proxmox/settings.tf", "proxmox/containers.json"),
    *("omada/wifi.json", "omada/devices.json"),
    *(house.FILE.format(x) for x in house.WORDS if x != "files"),
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | mark | ###
### ------ ###
# Tells two versions of a file apart.
def mark(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | which | ###
### ------- ###
# The job that changes a file, or "".
def which(path, local):
    if not local:
        return ""
    if path == "tailscale/policy.hujson":
        return "edit-policy"
    return "edit-code" if path in FILES or path.startswith(house.FILES + "/") else ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | files | ###
### --------- ###
# What the page shows, with how to change each file.
def files(root):
    seen = source.files(root)
    for f in seen["files"]:
        f["job"], f["mark"] = which(f["path"], f["local"]), mark(f["text"])
    return seen

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | plain | ###
### --------- ###
# Stops when OpenTofu code is more than settings of the kinds the page knows.
def plain(part, text):
    def bad(why, at=None):
        line = "" if at is None else f"Line {bare.count(chr(10), 0, at) + 1}: "
        return Stop(f"{line}This file may only hold plain settings: {why}")

    bare = re.sub(
        r'"((?:[^"\\\n]|\\.)*)"|#.*|//.*',
        # a comment leaves nothing, or it could hide what stands around it
        lambda m: (
            "" if m[1] is None else '"' if re.search(r"(?<!\$)\$\{|(?<!%)%\{", m[1]) else "@"
        ),
        text,
    )
    if '"' in bare or "<<" in bare or "/*" in bare:
        raise bad("no ${ } or %{ } in a text, no block comments and no texts of several lines")
    if m := re.search(r"[A-Za-z_][\w-]*\s*[.\[]|[\w-]*\s*\(", bare):
        raise bad(f"'{m[0].strip()}' is a function or points at something else", m.start())
    if m := re.search(r"(?m)^\s*(provisioner|connection|dynamic)\b", bare):
        raise bad(f"no {m[1]} block", m.start(1))
    kinds = {k for k, _, _ in KINDS[part]}
    for line in re.findall(r"(?m)^[^\s}#/].*", text):
        m = re.fullmatch(r'resource "(\w+)" "[\w-]+" \{', line.rstrip())
        if not m or m[1] not in kinds:
            raise bad(f"every block starts like resource \"{min(kinds)}\" \"name\" {{, not {line}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | once | ###
### -------- ###
# JSON keeps only the last of two entries with one name, so the first would
# go without a word.
def once(pairs):
    names = [k for k, _ in pairs]
    if twice := next((k for k in names if names.count(k) > 1), None):
        raise Stop(f'"{twice}" is in there twice')
    return dict(pairs)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | read | ###
### -------- ###
# What was typed, as the file will hold it.
def read(ctx, file, text):
    text = text.replace("\r\n", "\n").rstrip() + "\n"
    if file.endswith(".json"):
        try:
            new = json.loads(text, object_pairs_hook=once)
        except json.JSONDecodeError as e:
            raise Stop(f"Line {e.lineno}: {e.msg}") from None
        if type(new) is not type(ctx.code.read(file)):
            raise Stop("The outer brackets of this file have to stay the same kind")
        return new
    if file.endswith(".tf"):
        part = file.split("/")[0]
        try:
            text = ctx.code.neat(part, text)
        except ApiError as e:
            what, line = re.search(r"Error: (.+?)(?: on <stdin>|\n|$)", str(e)), re.search(
                r"line (\d+)", str(e)
            )
            if not what or not line:
                raise
            raise Stop(f"Line {line[1]}: {what[1].strip()}") from None
        plain(part, text)
    elif file.endswith(".hujson"):
        tailnet.parse(text)
    elif file.endswith((".yaml", ".yml")):
        try:  # only its form: Home Assistant has tags of its own, such as !include
            top = yaml.compose(text)
        except yaml.YAMLError as e:
            at = getattr(e, "problem_mark", None)
            raise Stop(
                (f"Line {at.line + 1}: " if at else "") + (getattr(e, "problem", "") or str(e))
            ) from None
        if not file.startswith(house.FILES + "/") and not isinstance(top, yaml.MappingNode):
            raise Stop("Every entry in this file needs its ID or name in front")
    return text

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | mine | ###
### -------- ###
# The text of a file that can be edited here. Stops for any other.
def mine(ctx, file):
    for f in files(ctx.root)["files"]:
        if f["path"] == file and f["job"]:
            return f["text"]
    raise Stop("This file can't be edited here")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | known | ###
### --------- ###
# What the editor can fill in for a file.
def known(ctx, v):
    file = str(v.get("file", ""))
    return words.show(ctx, file, mine(ctx, file))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | check | ###
### --------- ###
# What is wrong with a text while it is being typed, or nothing. Reads only.
def check(ctx, v):
    file, text = str(v.get("file", "")), str(v.get("text", ""))
    mine(ctx, file)
    try:
        read(ctx, file, text)
    except Stop as e:
        line = re.match(r"Line (\d+)", str(e))
        return {"error": str(e), "line": int(line[1]) if line else 0}
    return {"error": "", "line": 0}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | tofu | ###
### -------- ###
# The plan for a file that OpenTofu reads.
def tofu(ctx, part, edits, lines):
    if ctx.code.differs(part):
        raise Stop(
            f"Something in {SYSTEMS[part]} is not as the code says yet. Run the checks, and keep "
            "that change or put it back first"
        )
    tf = ctx.code.plan(part, edits, deletes=True)
    known = lists.titles(ctx) if part == "opnsense" else {}
    if any("delete" in x and a.startswith("module.container") for a, x in tf.changes.items()):
        tf.discard()
        raise Stop("This would delete a container. Use 'Delete a container' for that")
    if not tf.changes:
        tf.discard()
        return Plan(
            [*lines, f"Nothing in {SYSTEMS[part]} changes"],
            [byhand.save(ctx, edits)],
            detail=byhand.diff(ctx, edits),
        )
    word = {"create": "Add", "update": "Change", "delete": "Delete"}
    for a, x in tf.changes.items():
        lines.append(
            f"{SYSTEMS[part]}: {word.get(x, 'Delete and make again')} "
            + byhand.say(part, a, known, tf.found.get(a) or tf.after.get(a))
        )
        lines += byhand.words(tf, a, SYSTEMS[part])
    return Plan(
        lines,
        [Step(f"Change {SYSTEMS[part]}", tf.apply, tf.undo)],
        detail=byhand.diff(ctx, edits) + "\n\n" + tf.text,
        discard=tf.discard,
        warning="Something is deleted. Check that this is what you meant."
        * any("delete" in x for x in tf.changes.values()),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | other | ###
### --------- ###
# The plan for a file that one of our own jobs reads.
def other(ctx, job, edits, lines):
    first = byhand.save(ctx, edits)
    first.do()
    try:
        p = job(ctx, {})
    except Stop as e:
        if "already matches" not in str(e):
            raise
        p = Plan(["Nothing changes in the real thing"], [])
    finally:
        first.undo()
    p.lines, p.steps = [*lines, *p.lines], [first, *p.steps]
    p.detail = byhand.diff(ctx, edits) + ("\n\n" + p.detail if p.detail else "")
    return p

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | edit | ###
### -------- ###
# Job: saves a file and makes the real thing match it.
def edit(ctx, v):
    file = v["file"]
    part, old = file.split("/")[0], ctx.code.read(file)
    if mark((ctx.root / file).read_text()) != v["mark"]:
        raise Stop("This file changed since you opened it. Copy your text, and open it again")
    new = read(ctx, file, v["text"])
    if new == old:
        raise Stop("Nothing is different")
    edits, lines = {file: new}, [f"Change {file}"]
    if file == firewall.FILE:  # these two know the house rules, and go back without a yes
        return firewall.change(ctx, old, new, lines)
    if file == lists.FILE:
        return lists.change(ctx, old, new, lines)
    if part in SYSTEMS:
        return tofu(ctx, part, edits, lines)
    return other(ctx, wifi.match_wifi if part == "omada" else house.match_house, edits, lines)

JOBS = [
    Job(
        "edit-code",
        "Edit a file",
        "This page",
        "The preview shows what your change does. Nothing is saved before you press Apply.",
        edit,
        (
            Field(
                "file",
                "File",
                kind="hidden",
                choices=lambda c: [
                    (f["path"], f["path"])
                    for f in files(c.root)["files"]
                    if f["job"] == "edit-code"
                ],
            ),
            Field("mark", "Version", r"[0-9a-f]{16}", kind="hidden"),
            Field("text", "Text", r"[^\x00]{1,900000}", kind="textarea"),
        ),
        hidden=True,
    )
]
