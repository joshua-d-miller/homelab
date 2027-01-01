# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   containers.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Containers built from code: what a new one needs, and the jobs
#              that create and delete them. They live in
#              proxmox/containers.json.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import ipaddress, re

from code_tools import reservation
from jobkit import Field, Job, Plan, Step, Stop, hosts

FILE = "proxmox/containers.json"
IP = r"((25[0-5]|2[0-4]\d|1?\d?\d)(\.(?!$)|$)){4}"
SITE = r"[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | address | ###
### ----------- ###
# What OpenTofu calls a container.
def address(name):
    return f'module.container["{name}"].proxmox_virtual_environment_container.this'

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | in_pool | ###
### ----------- ###
# Whether the router may hand this address to any device. A pool is
# 10.0.10.100-10.0.10.200 or 10.0.10.128/25.
def in_pool(address, pools):
    for p in pools:
        first, _, last = p.partition("-")
        if (
            ipaddress.ip_address(first.strip()) <= address <= ipaddress.ip_address(last.strip())
            if last
            else address in ipaddress.ip_network(p, strict=False)
        ):
            return True
    return False

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------------- ###
### | container_addresses | ###
### ----------------------- ###
# Fixed addresses of all containers, so a stopped one keeps its address.
def container_addresses(pve, guests):
    nets = [
        pve.get(f"/nodes/{g['node']}/lxc/{g['vmid']}/config").get("net0", "")
        for g in guests
        if g["type"] == "lxc"
    ]
    return sorted(
        ipaddress.ip_address(m[1]) for n in nets if (m := re.search(r"\bip=([\d.]+)/", n))
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Room | ###
### -------- ###
# Where a new container can go: host, memory, number and address. Without a
# host, it is the one with the most free memory.
class Room:

    # back: the number of a container or VM that may be lost. What was here before gets more room
    # than something new.
    def __init__(self, ctx, memory, host="", back=None):
        self.ctx, self.s, self.pve = ctx, ctx.settings["proxmox"], ctx.proxmox
        self.guests = self.pve.get("/cluster/resources?type=vm")
        host = host or self.s["node"]
        up = [n["node"] for n in self.pve.get("/nodes") if n.get("status") != "offline"]
        room = {n: self.pve.get(f"/nodes/{n}/status")["memory"] for n in ([host] if host else up)}
        self.node = max(room, key=lambda n: room[n]["total"] - room[n]["used"])
        m = room[self.node]
        self.after = 100 * (m["used"] + memory * 2**20) / m["total"]
        limit = self.s["max_memory_percent"]
        if back and back not in {g["vmid"] for g in self.guests}:
            limit = max(limit, 95)
        if memory and self.after > limit:
            raise Stop(
                f"This would take {self.node} to about {self.after:.0f}% of its memory. The limit "
                f"is {limit}%"
            )
        self.lan = ipaddress.ip_network(ctx.settings["npm"]["address"] + "/24", strict=False)

    def number(self):
        return next(i for i in range(208, 1000) if i not in {g["vmid"] for g in self.guests})

    def address(self, wanted=""):
        net, lan = self.ctx.fresh("opnsense"), self.lan
        if str(lan) not in net["subnets"].values():
            raise Stop(f"OPNsense has no DHCP network for {lan}, the main network")
        others = container_addresses(self.pve, self.guests)

        def taken(a):
            if a == lan[1] or a in others:
                return f"{a} belongs to something else"
            if any(r["address"] == str(a) for r in net["reservations"]) or any(
                h["address"] == str(a) for h in net["dns_names"]
            ):
                return f"{a} is already reserved or has a name"
            if in_pool(a, net["pools"]):
                return f"{a} is one the router hands out to other devices"
            return (
                f"Something already answers at {a}"
                if self.ctx.remote.run("proxmox", f"in-use {a}").strip() == "yes"
                else ""
            )

        if wanted:
            found = ipaddress.ip_address(wanted)
            if found not in lan:
                raise Stop(f"Use an address in {lan}, the main network")
            if why := taken(found):
                raise Stop(why)
        else:  # the first free one after the other containers
            start = max([a for a in others if a in lan], default=lan[9])
            found = next((a for a in lan.hosts() if a > start and not taken(a)), None)
            if not found:
                raise Stop(f"No free address was found after {start}. Type one")
        return found

    def row(self, number, address, cores, memory, disk, ssh_key=""):
        templates = [
            t["volid"]
            for t in self.pve.get(
                f"/nodes/{self.node}/storage/{self.s['template_storage']}/content?content=vztmpl"
            )
            if re.search(r"debian-13-standard.*amd64", t["volid"])
        ]
        if not templates:
            raise Stop(f"{self.node} has no Debian 13 template downloaded")
        return {
            "id": number,
            "node": self.node,
            "address": f"{address}/{self.lan.prefixlen}",
            "gateway": str(self.lan[1]),
            "cores": cores,
            "memory_mb": memory,
            "disk_gb": disk,
            "template": sorted(templates)[-1],
            "storage": self.s["disk_storage"],
            "bridge": self.s["bridge"],
            "pool": self.s["pool"],
            "ssh_key": ssh_key,
            "console": "shell",
        }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | follow | ###
### ---------- ###
# A container can be on another host than the one it was built on: it was
# moved in Proxmox, or the host has another name since a rebuild. The code
# and its state follow it. lost: {number: host} of ones that are gone and have
# to come back there.
def follow(ctx, lost=None):
    code = ctx.code.read(FILE)
    here = {n["node"] for n in ctx.proxmox.get("/nodes")}
    on = {g["vmid"]: g["node"] for g in ctx.proxmox.get("/cluster/resources?type=vm")}
    on = {**(lost or {}), **on}
    moved = {}
    for c in code.values():
        host = on.get(c["id"]) or (c["node"] if c["node"] in here else Room(ctx, 0).node)
        if host != c["node"]:
            moved[c["id"]] = host
    if moved:
        ctx.code.move(moved)
        ctx.code.write(
            FILE, {k: {**c, "node": moved.get(c["id"], c["node"])} for k, c in code.items()}
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | create_container | ###
### -------------------- ###
# Job: builds a container from code, updates Debian and installs Docker if
# asked. Undo deletes it again.
def create_container(ctx, v):
    name, docker = v["name"], v["install"] == "docker"
    memory, cores, disk = int(v["memory"]), int(v["cores"]), int(v["disk"])
    follow(ctx)
    room = Room(ctx, memory, v.get("host"))
    if any(g.get("name") == name for g in room.guests):
        raise Stop(f"Proxmox already has a guest named {name}")
    number, where = room.number(), room.address(v["address"])
    new = {**ctx.code.read(FILE), name: room.row(number, where, cores, memory, disk, v["ssh_key"])}
    tf = ctx.code.plan("proxmox", {FILE: new}, {address(name): "create"})
    return Plan(
        [
            f"Create LXC {number} '{name}' on {room.node}",
            f"{cores} core, {memory} MB memory, {disk} GB disk, Debian 13, at {where}",
            "Install Debian's updates"
            + (
                ", then Docker with Compose, and check that Docker can start a container"
                if docker
                else ""
            ),
            f"{room.node} goes to about {room.after:.0f}% of its memory",
        ],
        [
            Step("Create it", tf.apply, tf.undo),
            Step(
                "Set it up",
                lambda: ctx.remote.run(
                    "proxmox", f"setup-{v['install']} {number}", timeout=1800
                ).strip()[-200:],
            ),
        ],
        detail=tf.text,
        discard=tf.discard,
        after=f"Open its shell from Network → Proxmox. The address is {where}. When its app is "
        "running, 'Publish a website' gives it a name and a certificate.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | last_key | ###
### ------------ ###
# The SSH key used last, so it does not have to be pasted again.
def last_key(ctx):
    return next((c["ssh_key"] for c in reversed(ctx.code.read(FILE).values()) if c["ssh_key"]), "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | built | ###
### --------- ###
# The containers that were built here.
def built(ctx):
    return [(n, n) for n in sorted(ctx.code.read(FILE))]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | delete_container | ###
### -------------------- ###
# Job: deletes a container that was built here. Its name has to be typed.
def delete_container(ctx, v):
    if v["confirm"] != v["container"]:
        raise Stop("Type the container's name exactly to confirm")
    follow(ctx)
    tf = ctx.code.plan(
        "proxmox",
        {FILE: {k: c for k, c in ctx.code.read(FILE).items() if k != v["container"]}},
        {address(v["container"]): "delete"},
    )
    return Plan(
        [f"Delete the container {v['container']} and everything on its disk"],
        [Step("Delete it", tf.apply)],
        detail=tf.text,
        discard=tf.discard,
        warning="This can't be undone. Make a Proxmox backup first if anything on it matters.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | has_now | ###
### ----------- ###
# The addresses a running container has on its network card.
def has_now(ctx, guest):
    path = f"/nodes/{guest['node']}/lxc/{guest['vmid']}/interfaces"
    return [
        i["inet"].partition("/")[0]
        for i in (guest["status"] == "running" and ctx.proxmox.get(path)) or []
        if i["name"] == "eth0" and i.get("inet")
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | through | ###
### ----------- ###
# The websites that Nginx Proxy Manager sends to each address. Their names lead
# to NPM, so what is behind it needs no DNS name of its own.
def through(facts):
    out = {}
    for x in (facts.get("npm") or {}).get("sites", []):
        host = re.search(r"://([^:/]+)", x.get("target", ""))
        if host and x["enabled"]:
            out.setdefault(host[1], []).extend(x["names"])
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | keep_address | ###
### ---------------- ###
# Job: reserves a container's address and gives it a DNS name. It keeps the one
# it has now, unless it is from the router, which can hand it to other devices.
# One that is set in Proxmox stays set there.
def keep_address(ctx, v):
    net, rows = ctx.fresh("opnsense"), ctx.proxmox.get("/cluster/resources?type=vm")
    guest = next((g for g in rows if str(g["vmid"]) == v["container"]), None)
    if not guest:
        raise Stop("That container is gone")
    name, path = guest["name"], f"/nodes/{guest['node']}/lxc/{guest['vmid']}/config"
    card = ctx.proxmox.get(path).get("net0", "")
    mac = re.search(r"\bhwaddr=([0-9A-Fa-f:]{17})", card)
    fixed = re.search(r"\bip=([\d.]+)/", card)
    if fixed and v["address"] not in ("", fixed[1]):
        raise Stop(f"The address of {name} is set in Proxmox: {fixed[1]}. Change it there first")
    ip = fixed[1] if fixed else next(iter(has_now(ctx, guest)), None)
    if not mac:
        raise Stop(f"{name} has no network card")
    mac = mac[1].lower()
    if not ip:
        raise Stop(f"{name} has no address right now. Start it first")
    room, now, wanted = Room(ctx, 0), ipaddress.ip_address(ip), v["address"]
    held = next((r["address"] for r in net["reservations"] if r["mac"] == mac), None)
    if held and not fixed:
        if wanted not in ("", held):
            raise Stop(f"{held} is already reserved for {name}. Change it in OPNsense")
        ip = held
    elif (
        not fixed and wanted != ip and (wanted or (now in room.lan and in_pool(now, net["pools"])))
    ):
        ip = str(room.address(wanted))
    subnet = next(
        (
            k
            for k, s in net["subnets"].items()
            if ipaddress.ip_address(ip) in ipaddress.ip_network(s)
        ),
        None,
    )
    if not subnet:
        raise Stop(f"OPNsense has no DHCP network for {ip}")
    full = f"{name}.{ctx.settings['domain']}"
    sites = through(ctx.facts).get(ip) or through(ctx.facts).get(str(now))
    leads = [h["name"] for h in net["dns_names"] if h["address"] == ip]
    named = next((h["address"] for h in net["dns_names"] if h["name"] == full), None)
    if sites:
        why = f"It needs no DNS name: {', '.join(sites)} reaches it through NPM"
    elif leads:
        why = f"It has a DNS name already: {', '.join(leads[:3])}"
    elif named:
        why = f"{full} exists already and stays as it is, at {named}"
    else:
        why = ""
    if why and held == ip:
        raise Stop(f"Nothing to do. {ip} is reserved for {name}. {why}")
    tf = reservation(ctx, net, mac, ip, name, subnet, "" if why else name)
    return Plan(
        [
            (
                f"{ip} is reserved for {name} already, and stays so"
                if held == ip
                else f"Always give {name} the address {ip}"
            )
            + (", the one it has now" if ip == str(now) else f". Now it has {now}"),
            why or f"Make {full} lead to it",
        ],
        [Step("Reserve it", tf.apply, tf.undo)],
        detail=tf.text,
        discard=tf.discard,
        warning=(
            ""
            if ip == str(now)
            else f"{name} moves to {ip} when it restarts. What points at {now} by number, like a "
            "website in NPM or a firewall rule, needs the new one."
        ),
        after="" if ip == str(now) else f"Restart {name} in Proxmox, so it takes {ip}.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | host_choices | ###
### ---------------- ###
# The hosts a new container can go on. Nothing to choose with only one.
def host_choices(ctx):
    names = [(h, h) for h in hosts(ctx)]
    if len(names) < 2:
        return []
    own = ctx.settings["proxmox"]["node"]
    return names if own else [("", "The one with the most free memory"), *names]

JOBS = [
    Job(
        "create-container",
        "Create a container",
        "Containers",
        "Picks an address, installs updates and Docker.",
        create_container,
        (
            Field("name", "Name", SITE, hint="lowercase letters, numbers and dashes"),
            Field(
                "install",
                "Set it up with",
                kind="select",
                choices=lambda c: [("debian", "Debian, updated"), ("docker", "Debian and Docker")],
            ),
            Field(
                "address",
                "Address",
                IP,
                optional=True,
                hint="blank picks the next free one on the main network",
            ),
            Field(
                "host",
                "Proxmox host",
                kind="select",
                choices=host_choices,
                default=lambda c: c.settings["proxmox"]["node"],
                optional=True,
                skip_one=True,
            ),
            Field("cores", "Cores", r"[1-4]", default="1", hint="1 to 4"),
            Field("memory", "Memory (MB)", r"(?!0)\d{3,5}", default="512", hint="like 512"),
            Field("disk", "Disk (GB)", r"(?!0)\d{1,3}", default="8", hint="like 8"),
            Field(
                "ssh_key",
                "SSH public key",
                r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+( [\w@.-]+)?",
                optional=True,
                default=last_key,
                hint="the .pub line, starting with ssh-. Blank means its shell only opens "
                "through Proxmox",
            ),
        ),
    ),
    Job(
        "keep-address",
        "Keep a container's address",
        "Containers",
        "Reserves one outside the DHCP range and gives it a DNS name.",
        keep_address,
        (
            Field(
                "container",
                "Container",
                kind="select",
                choices=lambda c: [
                    (str(g["id"]), g["name"])
                    for g in (c.facts.get("proxmox") or {}).get("guests", [])
                    if g["kind"] == "LXC"
                ],
            ),
            Field(
                "address",
                "Address",
                IP,
                optional=True,
                hint="blank keeps the one it has, or picks a free one outside the DHCP range",
            ),
        ),
    ),
    Job(
        "delete-container",
        "Delete a container",
        "Containers",
        "Only ones created from here.",
        delete_container,
        (
            Field("container", "Container", kind="select", choices=built),
            Field("confirm", "Type its name to confirm", SITE),
        ),
    ),
]
