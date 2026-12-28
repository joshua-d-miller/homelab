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

from jobkit import Field, Job, Plan, Step, Stop

FILE = "proxmox/containers.json"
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
# Where a new container can go: host, memory, number and address.
class Room:

    def __init__(self, ctx, memory):
        self.ctx, self.s, self.pve = ctx, ctx.settings["proxmox"], ctx.proxmox
        self.guests = self.pve.get("/cluster/resources?type=vm")
        nodes = self.pve.get("/nodes")
        self.node = self.s["node"] or (nodes[0]["node"] if len(nodes) == 1 else "")
        if not self.node:
            raise Stop(
                "There is more than one Proxmox host. Set proxmox.node in config/settings.json"
            )
        m = self.pve.get(f"/nodes/{self.node}/status")["memory"]
        self.after = 100 * (m["used"] + memory * 2**20) / m["total"]
        if self.after > self.s["max_memory_percent"]:
            raise Stop(
                f"This would take the host to about {self.after:.0f}% of its memory. The limit "
                f"is {self.s['max_memory_percent']}%"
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
            raise Stop("Proxmox has no Debian 13 template downloaded")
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
### ----------- ###
### | same_host | ###
### ----------- ###
# After a rebuild or a rename, the Proxmox host can have another name than the
# one the containers were built on. The code and its state follow it.
def same_host(ctx):
    here = {n["node"] for n in ctx.proxmox.get("/nodes")}
    code = ctx.code.read(FILE)
    gone = {c["node"] for c in code.values()} - here
    if not gone:
        return
    if len(here) != 1:
        raise Stop(f"The code has containers on {', '.join(sorted(gone))}, which Proxmox lacks")
    new = min(here)
    ctx.code.rename_host(gone, new)
    ctx.code.write(FILE, {k: {**c, "node": new} for k, c in code.items()})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | create_container | ###
### -------------------- ###
# Job: builds a container from code, updates Debian and installs Docker if
# asked. Undo deletes it again.
def create_container(ctx, v):
    name, docker = v["name"], v["install"] == "docker"
    memory, cores, disk = int(v["memory"]), int(v["cores"]), int(v["disk"])
    room = Room(ctx, memory)
    same_host(ctx)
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
            f"The host goes to about {room.after:.0f}% of its memory",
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
    same_host(ctx)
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
                r"((25[0-5]|2[0-4]\d|1?\d?\d)(\.(?!$)|$)){4}",
                optional=True,
                hint="blank picks the next free one on the main network",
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
