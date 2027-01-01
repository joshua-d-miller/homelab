# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   adopt
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Two jobs that keep the systems and the code the same. One lets
#              OpenTofu write the code for settings that were made by hand
#              (settings.tf). The other finds everything that is missing or
#              different, after a restore for example, and puts it back.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import difflib, json, re

import containers, house, lists, modules, rebuild, tailnet, wifi
from clients import ApiError
from jobkit import Field, Job, Plan, Step, Stop, together

SYSTEMS = {"opnsense": "OPNsense", "proxmox": "Proxmox"}
HEAD = """\
# Written by OpenTofu from what {} has, with the job "Copy settings into the code".
# Change a value here and run "Check everything against the code" to apply it, or change it in
# {} and run the first job again.

"""

# What is copied: OpenTofu's name for it, ours, and where its list is. A list
# of None means there is only one, with that ID.
KINDS = {
    "opnsense": (
        ("opnsense_interfaces_vlan", "VLAN", "interfaces/vlan_settings/searchItem"),
        ("opnsense_kea_dhcpv4_subnet", "DHCP range", "kea/dhcpv4/searchSubnet"),
        (
            "opnsense_kea_dhcpv4_reservation",
            "reserved address",
            "kea/dhcpv4/searchReservation",
        ),
        ("opnsense_unbound_settings", "DNS settings", None),
        ("opnsense_unbound_host_override", "DNS name", "unbound/settings/searchHostOverride"),
        ("opnsense_unbound_forward", "DNS forward", "unbound/settings/searchForward"),
        ("opnsense_firewall_nat", "outbound NAT rule", "firewall/source_nat/searchRule"),
        ("opnsense_firewall_nat_port_forward", "port forward", "firewall/d_nat/searchRule"),
    ),
    "proxmox": (
        ("proxmox_backup_job", "backup job", "/cluster/backup"),
        ("proxmox_storage_directory", "folder storage", "/storage?type=dir"),
        ("proxmox_storage_lvmthin", "disk storage", "/storage?type=lvmthin"),
    ),
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# COPYING SETTINGS INTO THE CODE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | found | ###
### ------- ###
# {ID: a name for it} of everything of one kind.
def found(ctx, part, kind, where):
    if where is None:
        return {kind.removeprefix("opnsense_"): "main"}
    if part == "proxmox":
        rows = ctx.proxmox.get(where)
        return {i: i for r in rows for i in [r.get("storage") if "type=" in where else r["id"]]}
    body = {"current": 1, "rowCount": 5000, "searchPhrase": ""}
    rows = [
        r
        for r in ctx.opnsense.call(where, body)["rows"]
        if re.fullmatch(r"[0-9a-f-]{36}", str(r.get("uuid")))  # not what OPNsense adds itself
    ]
    # OPNsense lets a port forward leave this open. The code can't.
    if kind == "opnsense_firewall_nat_port_forward" and (
        both := [r.get("descr") or r["uuid"] for r in rows if r.get("ipprotocol") in ("", "inet46")]
    ):
        raise ApiError(f"In OPNsense, set the version to IPv4 or IPv6 for: {', '.join(both)}")
    return {
        r["uuid"]: next(
            (
                str(r[k])
                for k in (
                    *(["hostname"] if kind == "opnsense_unbound_host_override" else []),
                    *("descr", "description", "subnet", "domain", "tag"),
                )
                if r.get(k)
            ),
            "",
        )
        for r in rows
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | names | ###
### --------- ###
# {ID: its name in the code}. One that is in the code keeps its name.
def names(there, known):
    out = {i: known[i] for i in there if i in known}
    for i, text in sorted(there.items(), key=lambda x: (x[1], x[0])):
        if i not in out:
            name = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "unnamed"
            name = ("_" if name[0].isdigit() else "") + name
            n, free = 2, name
            while free in out.values():
                n, free = n + 1, f"{name}_{n}"
            out[i] = free
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | block | ###
### ------- ###
# The code that takes over things that exist already.
def block(kind, ids):
    return "".join(
        f"import {{\n  to = {kind}.{name}\n  id = {json.dumps(i)}\n}}\n" for i, name in ids.items()
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | tidy | ###
### ------ ###
# OpenTofu's code without its notes and without what is not set, sorted by
# name. An edit that needs something made again is refused.
def tidy(text):
    text = re.sub(r"(?m)^(#.*| *[\w\"-]+ *= null\b.*|)\n", "", text)
    keep = "\n  lifecycle {\n    prevent_destroy = true\n  }\n}\n"
    return "\n".join(sorted(b + keep for b in re.split(r"(?m)^}\n?", text) if b.strip()))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | copy_settings | ###
### ----------------- ###
# Job: makes the code say what a system has.
def copy_settings(ctx, v):
    if v["system"] == "home_assistant":
        return house.copy_house(ctx, v)
    if v["system"] == "containers":
        return rebuild.describe(ctx, v)
    part = v["system"]
    system, file, takes = SYSTEMS[part], f"{part}/settings.tf", f"{part}/adopt-settings.tf"
    known, code, new, notes = ctx.code.named(part), {}, {}, []
    listed = known.pop("listed", ())  # in the code already, in one of the lists
    count = {}
    for kind, what, where in KINDS[part]:
        try:
            there = found(ctx, part, kind, where)
            ids = names({i: t for i, t in there.items() if i not in listed}, known.get(kind, {}))
            if ids:
                code[kind] = tidy(ctx.code.written(part, block(kind, ids)))
                new[kind] = {i: n for i, n in ids.items() if i not in known.get(kind, {})}
                count[kind] = f"{len(ids)} × {what}" if where else what
        except ApiError as e:
            if known.get(kind):  # leaving it out now would look like deleting it
                raise Stop(f"The {what} part can't be read, so nothing was changed. {e}") from None
            if "Datastore.Allocate" in str(e):
                e = (
                    "The page isn't allowed to, on purpose: that right would also let it delete "
                    "backups. A new Proxmox makes its standard storage by itself"
                )
            notes.append(f"Not copied: {what}. {e}")
    old = ctx.code.maybe(file)

    def plan():
        text = HEAD.format(system, system) + "\n".join(code[k] for k in code)
        text = ctx.code.neat(part, text)
        if not code or (text == old and not any(new.values())):
            raise Stop(
                ". ".join(notes) or f"The code already has these settings as they are in {system}"
            )
        edits = {file: text, takes: "\n".join(block(k, ids) for k, ids in new.items())}
        return ctx.code.plan(part, edits)

    tf = plan()
    # Only a perfect copy goes in. A kind that OpenTofu would change stays out.
    wrong = {a.split(".")[0] for a in tf.changes}
    if wrong:
        tf.discard()
        if wrong - code.keys():
            raise Stop(
                f"{system} is not the same as the code yet. Run 'Check everything against the "
                "code' first"
            )
        for kind, what, _ in KINDS[part]:
            if kind in wrong:
                if known.get(kind):
                    raise Stop(f"The {what} part can't be copied exactly, so nothing was changed")
                notes.append(f"Not copied: {what}. OpenTofu can't write it down exactly")
                code.pop(kind), new.pop(kind), count.pop(kind)
        tf = plan()
        if tf.changes:
            tf.discard()
            raise Stop("The settings can't be copied exactly, so nothing was changed")

    def do():
        tf.apply()
        ctx.code.write(takes, None)
        return ", ".join(count.values()) + " in the code"

    return Plan(
        [
            f"Nothing in {system} changes",
            f"OpenTofu writes {file} from what {system} has now",
            *(f"In it: {c}" for c in count.values()),
            *notes,
        ],
        [Step("Copy them", do)],
        detail="\n".join(
            difflib.unified_diff(
                (old or "").splitlines(), tf.edits[file].splitlines(), "now", "after", lineterm=""
            )
        ),
        discard=tf.discard,
        after=f"You can read them under Code, in {file}.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# PUTTING EVERYTHING BACK
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------- ###
### | whole | ###
### --------- ###
# All steps of rebuilding one container, as a single step.
def whole(ctx, name):
    plan = rebuild.rebuild(ctx, {"container": name})
    if plan.steps[-1].label == "Delete the copy":
        plan.discard()
        return "it is back already"
    return together(plan.steps)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | lost | ###
### -------- ###
# The containers with a recipe and saved data that Proxmox no longer has, and
# Home Assistant if it is gone.
def lost(ctx):
    here = {
        x for g in ctx.proxmox.get("/cluster/resources?type=vm") for x in (g["vmid"], g.get("name"))
    }
    return [
        n
        for n, r in rebuild.recipes(ctx).items()
        if not here & {n, r["id"]} and (ctx.state / "data" / f"{n}.tgz.enc").exists()
    ] + ([rebuild.HOUSE] if (vm := rebuild.house_vm(ctx)) and vm["id"] not in here else [])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | match_all | ###
### ------------- ###
# Job: finds what is missing or different and puts it back.
def match_all(ctx, v):
    lines, steps, details, notes, confirm, back = [], [], [], [], "", []
    failed = []
    try:
        back = lost(ctx)
    except ApiError as e:
        notes.append(f"Containers were not checked: {e}")
    for name in back:
        lines.append(f"{name} is gone. Build it again and put its last saved data back")
        steps.append(Step(f"Rebuild {name}", lambda name=name: attempt(name)))

    # One that fails does not keep the rest from coming back.
    def attempt(name):
        try:
            return whole(ctx, name)
        except Exception as e:
            failed.append(f"{name} is not back: {e}")
            return failed[-1]

    def verdict():
        if failed:
            raise Stop(". ".join(failed))

    def again(part, shown):
        tf = ctx.code.plan(part)
        more = tf.changes.items() - shown.items()
        if more or not tf.changes:
            tf.discard()
        if more:
            raise Stop("something else changed after the preview. Preview it again")
        return tf.apply() if tf.changes else "nothing left to do"

    for part, system in SYSTEMS.items():
        try:
            if part == "proxmox":
                containers.follow(ctx)  # or one that was moved by hand would be built again
            tf = ctx.code.plan(part)
        except ApiError as e:
            notes.append(f"{system} was not checked: {e}")
            continue
        tf.discard()  # rebuilding changes the state, so it is planned again when it runs
        titles = lists.titles(ctx) if part == "opnsense" else {}
        kinds = {k: what for k, what, _ in KINDS[part]}
        name = lambda a: titles.get(a) or " ".join(kinds.get(x, x) for x in a.split(".", 1))
        own = {containers.address(n) for n in back}
        todo = {a: x for a, x in tf.changes.items() if a not in own}
        if todo:
            lines += [f"{system}: {x} {name(a)}" for a, x in todo.items()]
            details.append(tf.text)
            steps.append(
                Step(f"Repair {system}", lambda part=part, shown=tf.changes: again(part, shown))
            )
    for module, system, job in (
        ("tailscale", "Tailscale", tailnet.match_policy),
        ("home_assistant", "Home Assistant", house.match_house),
        ("omada", "Omada", wifi.match_wifi),
    ):
        if not modules.on(ctx.settings, module):
            continue
        try:
            p = job(ctx, {})
        except Stop as e:
            if "already matches" not in str(e):
                notes.append(f"{system}: {e}")
            continue
        except ApiError as e:
            notes.append(f"{system} was not checked: {e}")
            continue
        lines += [f"{system}: {x}" for x in p.lines]
        steps += p.steps
        details.append(p.detail)
        confirm = confirm or p.confirm
    if not steps:
        raise Stop(". ".join(notes) or "Everything matches the code")
    if back:
        steps.append(Step("Check that every container is back", verdict))
    return Plan(
        lines + notes,
        steps,
        detail="\n\n".join(d for d in details if d),
        confirm=confirm,
        warning="Read the full plan. If a change was one you wanted, cancel and copy it into the "
        "code instead. Most of this has no undo.",
    )

JOBS = [
    Job(
        "copy-settings",
        "Copy settings into the code",
        "This page",
        "What was made by hand in OPNsense, Proxmox and Home Assistant.",
        copy_settings,
        (
            Field(
                "system",
                "From",
                kind="select",
                choices=lambda c: [
                    *SYSTEMS.items(),
                    ("containers", "Containers, to rebuild them"),
                    *[("home_assistant", "Home Assistant")]
                    * modules.on(c.settings, "home_assistant"),
                ],
            ),
        ),
    ),
    Job(
        "match-all",
        "Check everything against the code",
        "This page",
        "Brings back what is missing and repairs what is different. For after a restore, too.",
        match_all,
    ),
]
