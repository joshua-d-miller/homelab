# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   rebuild.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Rebuilds a container, or the firewall, from git: the recipe in
#              rebuild/, plus the data its nightly backup kept. It is tried on
#              a copy for as long as the real one exists.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, json, math, re

import addons, containers, modules
from jobkit import Field, Job, Plan, Step, Stop, hosts

RECIPES = "rebuild/recipes.json"
HOUSE = "homeassistant"  # a VM, so it is not one of the recipes
# What makes the VM what it is. The rest is Home Assistant's own.
VM = r"name|cores|cpu|memory|balloon|machine|scsihw|ostype|localtime|onboot|startup|net\d|usb\d"
# What a recipe in rebuild/ builds. Its number, address and size are your own.
ABOUT = {
    "chalkboard": "Family Chalk Planner, the calendar on the wall",
    "dns": "BIND and dns-sync, the names of the smart home devices",
    "homekit-provisioner": "hk-provision, which sets up Meross devices again after a reset",
    "kellex": "Kellex Server Manager, which runs the Minecraft servers",
    "nginxproxymanager": "Nginx Proxy Manager, which every page in the house goes through",
    "omada": "Omada, which runs the Wi-Fi and the switches",
    "syncthing": "Syncthing, with the offsite backup and the shared folders",
    "tailscale": "Tailscale, the way in from away",
}
TUN = ("tailscale",)  # these make a network card of their own
RADIO = ("homekit-provisioner",)  # these get the server's Wi-Fi radio. A copy never does

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | recipes | ###
### ----------- ###
# Every recipe: the public ones and your own.
def recipes(ctx):
    return {**ctx.code.read(RECIPES), **addons.recipes(ctx.root)}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | given | ###
### --------- ###
# The address a running container got from the router, if it always gets that
# one. A rebuilt container has it as its own.
def given(ctx, guest):
    now = containers.has_now(ctx, guest)
    kept = {r["address"] for r in ctx.fresh("opnsense")["reservations"]} if now else set()
    return next((a for a in now if a in kept), None)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | house_vm | ###
### ------------ ###
# The Home Assistant VM as the code has it. None when it was never copied.
def house_vm(ctx):
    return ctx.code.maybe(f"rebuild/{HOUSE}.json")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | describe_house | ###
### ------------------ ###
# What to write down about the Home Assistant VM: (settings, note). Nothing
# without the key to its backups, because the VM alone is of no use.
def describe_house(ctx, guests):
    number = ctx.settings["proxmox"].get("home_assistant_id", 102)
    g = next((g for g in guests if g["vmid"] == number and g["type"] == "qemu"), None)
    if not g or house_vm(ctx) or not modules.on(ctx.settings, "home_assistant"):
        return None, ""
    if not ctx.secrets.get("ha_backup_key"):
        return None, "Not copied: Home Assistant. Its backup key is missing. Run lab setup in infra"
    c = ctx.proxmox.get(f"/nodes/{g['node']}/qemu/{number}/config")
    disk = c.get("scsi0", "")
    size = re.search(r"\bsize=(\d+)G", disk)
    if c.get("bios") != "ovmf" or not size:
        return None, "Not copied: Home Assistant. Its VM is not made like its own image needs it"
    return {
        "id": number,
        "storage": disk.split(":")[0],
        "disk_gb": int(size[1]),
        "settings": {k: c[k] for k in sorted(c) if re.fullmatch(VM, k)},
    }, ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | describe | ###
### ------------ ###
# Job: writes down the containers that a recipe can build, as they are now, so
# each comes back with the same number, address and size.
def describe(ctx, v):
    new, notes = {}, []
    guests = ctx.proxmox.get("/cluster/resources?type=vm")
    vm, note = describe_house(ctx, guests)
    if note:
        notes.append(note)
    for g in guests:
        name = g.get("name")
        if g["type"] != "lxc" or name not in ABOUT or name in recipes(ctx):
            continue
        c = ctx.proxmox.get(f"/nodes/{g['node']}/lxc/{g['vmid']}/config")
        ip = re.search(r"\bip=([\d.]+)/", c.get("net0", ""))
        ip = ip[1] if ip else given(ctx, g)
        if not ip:
            notes.append(
                f"Not copied: {name}. Its address can change. Start it, and run the job Keep a "
                "container's address"
            )
            continue
        new[name] = {
            "about": ABOUT[name],
            "id": g["vmid"],
            "address": ip,
            "cores": c.get("cores", 1),
            "memory_mb": int(c.get("memory", 512)),
            "disk_gb": math.ceil(g["maxdisk"] / 2**30),
        }
    if not new and not vm:
        raise Stop(
            ". ".join(notes) or "The code already has every container that a recipe can build"
        )
    old = ctx.code.read(RECIPES)

    def write(recipes, house):
        ctx.code.write(RECIPES, recipes)
        if vm:
            ctx.code.write(f"rebuild/{HOUSE}.json", house)

    return Plan(
        [
            "Nothing in Proxmox changes",
            *(
                f"From now on {n} can be built from the code: number {r['id']} at {r['address']}"
                for n, r in new.items()
            ),
            *(
                [f"From now on Home Assistant can be built from the code: VM {vm['id']}"]
                if vm
                else []
            ),
            *notes,
        ],
        [
            Step(
                "Write it down",
                lambda: write({**old, **new}, vm),
                lambda: write(old, None),
            )
        ],
        after="Its data is saved tonight at 1:30, or now with the job Back up now. Then try it "
        "with the job Rebuild from git.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | choices | ###
### ----------- ###
# What can be rebuilt.
def choices(ctx):
    return [(n, f"{n}: {r['about']}") for n, r in recipes(ctx).items()] + [
        ("opnsense", "opnsense: the firewall, from its last saved settings"),
        *([(HOUSE, f"{HOUSE}: the VM, from its own newest backup")] if house_vm(ctx) else []),
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | extras | ###
### ---------- ###
# What the real container has and the rebuilt one lacks. These are the
# things the recipe forgot.
def extras(real, copy):
    more = {}
    for kind, name in sorted(
        {tuple(l.split("\t", 1)) for l in real.splitlines() if "\t" in l}
        - {tuple(l.split("\t", 1)) for l in copy.splitlines() if "\t" in l}
    ):
        more.setdefault(kind, []).append(name)
    return "; ".join(f"{kind}: {', '.join(names)}" for kind, names in more.items())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | firewall | ###
### ------------ ###
# OPNsense is a VM, and must be possible without this page.
# rebuild/opnsense.py on the host does the work.
def firewall(ctx):
    vm, data = (
        json.loads((ctx.root / "rebuild/opnsense.json").read_text()),
        ctx.state / "data/opnsense.tgz.enc",
    )
    if not data.exists():
        raise Stop(
            "There is no copy of OPNsense's settings yet. It is made every night at 1:30. To "
            "make one now, run the job Back up now"
        )
    # It can only be on the host with the modem's cable, the main one.
    room = containers.Room(ctx, 2048, next(iter(hosts(ctx)), ""), back=vm["id"])
    here = {g["vmid"]: g.get("name") for g in room.guests}
    real = vm["id"] not in here
    if not real and vm["test_id"] in here:
        raise Stop(
            f"There is still a VM {vm['test_id']} from an earlier try. On the Proxmox host, run: "
            "/usr/local/lib/lab/opnsense.py delete test"
        )
    mode, saved = "real" if real else "test", datetime.datetime.fromtimestamp(data.stat().st_mtime)
    ask = lambda step: ctx.remote.run("proxmox", f"opnsense {step} {mode}", timeout=3600).strip()
    steps = [
        Step("Create it and load the settings", lambda: ask("new"), lambda: ask("delete")),
        Step("Check it works", lambda: ask("check")),
    ]
    lines = [
        (
            f"OPNsense is gone, so this builds VM {vm['id']} again, with the same network cards"
            if real
            else "OPNsense is running and stays as it is. This builds a copy as VM "
            f"{vm['test_id']}, on a network that leads nowhere"
        ),
        "Start from OPNsense's own image, for the version you run",
        f"Load its settings from {saved:%A %-d %B, %H:%M}",
        (
            "Check that it answers names and the internet works"
            if real
            else "Check that a pretend device gets an address from it, that it answers names, "
            "and that its page opens"
        ),
    ]
    if not real:
        steps.append(Step("Delete the copy", lambda: ask("delete") or None))
        lines.append("Delete the copy")
    return Plan(
        lines,
        steps,
        after=(
            "It now updates itself and adds the plugins it had, such as FreeRADIUS. That takes "
            "about 15 minutes and can restart it once."
            if real
            else "The rebuild works. Its plugins, such as FreeRADIUS, are only added to a real "
            "one, because the copy has no internet."
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | house | ###
### --------- ###
# Home Assistant is a VM too. rebuild/homeassistant.py on the host does the
# work.
def house(ctx):
    number = house_vm(ctx)["id"]
    if not (ctx.state / "data" / f"{HOUSE}.tgz.enc").exists():
        raise Stop(
            "There is no copy of Home Assistant's network settings yet. It is made every night at "
            "1:30. To make one now, run the job Back up now"
        )
    if not ctx.secrets.get("ha_backup_key"):
        raise Stop("Home Assistant's backup key is missing. Run lab setup in infra")
    room = containers.Room(ctx, 2048, next(iter(hosts(ctx)), ""), back=number)
    here = {g["vmid"] for g in room.guests}
    real = number not in here
    if not real and 901 in here:
        raise Stop(
            "There is still a VM 901 from an earlier try. On the Proxmox host, run: "
            "/usr/local/lib/lab/homeassistant.py delete test"
        )
    mode = "real" if real else "test"
    ask = lambda step: ctx.remote.run(
        "proxmox", f"homeassistant {step} {mode}", timeout=4 * 3600
    ).strip()
    steps = [
        Step("Create it and give it the backup", lambda: ask("new"), lambda: ask("delete")),
        Step("Check it works", lambda: ask("check")),
    ]
    if real:
        lines = [
            f"Home Assistant is gone, so this builds VM {number} again, with the same network cards",
            "Start from Home Assistant's own image, the version it recommends",
            "Load its newest backup, with all its apps and history",
            "Put the settings of its network cards back, and restart it",
        ]
    else:
        lines = [
            "Home Assistant is running and stays as it is. This builds an empty one as VM 901",
            "Give it the newest backup, and check that your key opens it",
            "It does not load the backup, because two of them would switch the same lights",
            "Delete the copy",
        ]
        steps.append(Step("Delete the copy", lambda: ask("delete") or None))
    return Plan(
        lines,
        steps,
        after=(
            "" if real else "The image, the backup and your key work. Only a real rebuild loads it."
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | rebuild | ###
### ----------- ###
# Job: builds a container from its recipe and puts the saved data back.
def rebuild(ctx, v):
    name = v["container"]
    if name == "opnsense":
        return firewall(ctx)
    if name == HOUSE:
        return house(ctx)
    file = next(f for f in (f"local/{name}.sh", f"rebuild/{name}.sh") if (ctx.root / f).exists())
    recipe, script = recipes(ctx)[name], ctx.code.read(file)
    data = ctx.state / "data" / f"{name}.tgz.enc"
    kept = data.exists()
    if not kept and not recipe.get("starts_empty"):
        raise Stop(
            f"There is no backup of {name}'s data yet. It is made every night at 1:30. To make "
            "one now, run the job Back up now"
        )
    saved = (
        datetime.datetime.fromtimestamp(data.stat().st_mtime) if kept else datetime.datetime.now()
    )
    containers.follow(ctx)
    code = ctx.code.read(containers.FILE)
    room = containers.Room(
        ctx, recipe["memory_mb"], code.get(name, {}).get("node"), back=recipe["id"]
    )
    here = {g["vmid"]: g.get("name") for g in room.guests}
    real = recipe["id"] not in here and name not in here.values()
    if not real and here.get(recipe["id"]) != name:
        raise Stop(
            f"The recipe says {name} is number {recipe['id']}, but Proxmox disagrees. Correct "
            "rebuild/recipes.json"
        )
    new = name if real else name + "-test"
    if new in here.values():
        raise Stop(
            f"There is still a {new} from an earlier try. Remove it with 'Delete a container' first"
        )
    if real:
        if ctx.remote.run("proxmox", f"in-use {recipe['address']}").strip() == "yes":
            raise Stop(
                f"Something already answers at {recipe['address']}, the address of {name}. Stop "
                "that one first"
            )
        number, address = recipe["id"], recipe["address"]
    else:
        number, address = room.number(), room.address()
    row = room.row(number, address, recipe["cores"], recipe["memory_mb"], recipe["disk_gb"])
    # Only this one: on a new host the others are gone too, and wait for their own turn.
    tf = ctx.code.plan(
        "proxmox",
        {containers.FILE: {**code, new: row}},
        {containers.address(new): "create"},
        containers.address(new),
    )
    ask = lambda what, stdin="", timeout=600: ctx.remote.run(
        "proxmox", what, stdin, timeout=timeout
    ).strip()

    # Names what is only half there if the power goes, or if it can't be removed after a failure.
    # See half_built in lab.py.
    note, own = ctx.state / "building", f"{number} {name}\n"

    def half(there):
        lines = note.read_text().splitlines(True) if note.exists() else []
        lines = [x for x in lines if x != own] + [own] * there
        note.write_text("".join(lines)) if lines else note.unlink(missing_ok=True)

    def create():
        if real:
            half(True)
        return tf.apply()

    def check():
        said = ask(f"recipe {number} check", script, 3600)
        half(False)
        missing = "" if real else extras(ask(f"contents {recipe['id']}"), ask(f"contents {number}"))
        return said + (
            f". Only the real one has: {missing}"
            if missing
            else "" if real else ". Nothing else is on the real one"
        )

    # Also after a rebuild that failed: half a container would look as if it were back.
    def remove():
        left = {k: c for k, c in ctx.code.read(containers.FILE).items() if k != new}
        ctx.code.plan("proxmox", {containers.FILE: left}, only=containers.address(new)).apply()
        half(False)

    steps = [
        Step("Create it", create, remove),
        Step(
            "Install Debian's updates", lambda: ask(f"setup-debian {number}", timeout=3600) and None
        ),
        *(
            [Step("Let it make a network card", lambda: ask(f"tun {number}") and None)]
            if name in TUN
            else []
        ),
        *(
            [Step("Give it the Wi-Fi radio", lambda: ask(f"radio {number}"))]
            if name in RADIO and real
            else []
        ),
        *(
            [Step("Copy its source code in", lambda: ask(f"source {number} {name}") and None)]
            if recipe.get("source")
            else []
        ),
        Step("Follow the recipe", lambda: ask(f"recipe {number} install", script, 3600) and None),
        *(
            [Step("Put its data back", lambda: ask(f"restore {number} {name}", timeout=1800))]
            if kept
            else []
        ),
        Step(
            "Start it",
            lambda: ask(f"recipe {number} start {'real' if real else 'test'}", script) and None,
        ),
        Step("Check it works", check),
    ]
    lines = [
        (
            f"{name} is gone, so this builds it again as number {number} at {address}"
            if real
            else f"{name} is running and stays as it is. This builds a copy, {new}, as number "
            f"{number} at {address}"
        ),
        f"Follow the recipe in {file}"
        + (
            ". It builds some of its parts from source, which can take 20 minutes"
            if name == "nginxproxymanager"
            else ""
        ),
        f"Put back its data from {saved:%A %-d %B, %H:%M}" if kept else "Start it empty",
    ]
    if not real:
        steps.append(Step("Delete the copy", remove))
        lines += [
            "Check that the copy works, and list what the real one has that the copy lacks",
            "Delete the copy",
        ]
    old = datetime.datetime.now() - saved > datetime.timedelta(days=2)
    return Plan(
        lines,
        steps,
        detail=tf.text,
        discard=tf.discard,
        warning=(
            f"There is no backup of {name}'s data, so it starts empty. That is right the first "
            "time."
            if not kept
            else (
                "Its data has not been backed up for more than two days. The job Back up "
                "now makes a new copy and says what goes wrong."
                if old
                else ""
            )
        ),
        after=(
            (
                "Its folders are still empty. To get them from the offsite backup, run on the "
                'Proxmox host: SSH_ORIGINAL_COMMAND="sync refill" lab-remote'
                if name == "syncthing"
                else ""
            )
            if real
            else "The recipe works. Before you trust it alone, look at what only the real "
            f"{name} has. If something in that list matters, it belongs in the recipe. Keep "
            f"the normal backup of {name} until then."
        ),
    )

JOBS = [
    Job(
        "rebuild-container",
        "Rebuild from git",
        "Containers",
        "Tries it on a copy. If the real one is gone, it builds that.",
        rebuild,
        (Field("container", "What", kind="select", choices=choices),),
    )
]
