# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   mock_proxmox.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Stand-in for the Proxmox API, for tests only.
#
#   Usage:     mock_proxmox.py <port>
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import http.server, json, re, sys, urllib.parse

G = 2**30
NAMES = {
    100: "OPNsense",
    102: "homeassistant",
    101: "omada",
    103: "tailscale",
    104: "dns",
    105: "homekit-provisioner",
    201: "npm",
    202: "minecraft",
    204: "syncthing",
    206: "homepage",
}
S = {
    "guests": {
        str(i): dict(
            vmid=i,
            name=n,
            type="qemu" if i in (100, 102) else "lxc",
            node="pve",
            status="running",
            maxcpu=2,
            cpu=0.02,
            mem=G // 2,
            maxmem=G,
            maxdisk=8 * G,
        )
        for i, n in NAMES.items()
    },
    "made": {},
    "backup": {
        "backup-1": {
            "id": "backup-1",
            "type": "vzdump",
            "schedule": "sun 03:00",
            "storage": "local",
            "enabled": 1,
            "all": 1,
            "mode": "snapshot",
            "compress": "zstd",
            "prune-backups": {"keep-last": "1"},
        }
    },
    "storage": {
        "local": {
            "storage": "local",
            "type": "dir",
            "path": "/var/lib/vz",
            "content": "iso,vztmpl,backup",
            "digest": "x",
        },
        "local-lvm": {
            "storage": "local-lvm",
            "type": "lvmthin",
            "vgname": "pve",
            "thinpool": "data",
            "content": "rootdir,images",
            "digest": "x",
        },
    },
    "used": 11 * G,
    "unsaved": [],
    "calls": [],
}
TOKENS = {
    "PVEAPIToken=labview@pve!lab=0123456789abcdef": "view",
    "PVEAPIToken=labbuild@pve!lab=0123456789abcdef": "build",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Handler | ###
### ----------- ###
# Answers the API calls.
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, data, code=200):
        out = json.dumps({"data": data}).encode()
        # Proxmox puts its reason in the first line of the answer
        self.send_response(code, "Configuration file does not exist" if code == 500 else None)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def handle_any(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
        u = urllib.parse.urlsplit(self.path)
        p, q = u.path, dict(urllib.parse.parse_qsl(u.query))
        if p == "/test/set":
            S.update(json.loads(raw))
            return self.reply(None)
        if p == "/test/dump":
            return self.reply(S)
        who = TOKENS.get(self.headers.get("Authorization"))
        if not who:
            return self.reply(None, 401)
        form = (
            dict(urllib.parse.parse_qsl(raw))
            if "json" not in self.headers.get("Content-Type", "")
            else json.loads(raw or "{}")
        )
        p = p.removeprefix("/api2/json")
        S["calls"].append(f"{who} {self.command} {p}")
        if self.command != "GET" and who == "view":
            return self.reply(None, 403)
        if p == "/version":
            return self.reply({"version": "9.2.3", "release": "9.2", "repoid": "x"})
        if p == "/cluster/resources":
            rows = list(S["guests"].values())
            if "type" not in q:
                rows = [
                    dict(
                        type="node",
                        node="pve",
                        status="online",
                        cpu=0.07,
                        maxcpu=4,
                        mem=S["used"],
                        maxmem=16 * G,
                    )
                ] + rows
            return self.reply(rows)
        kind, _, one = p.removeprefix("/cluster").strip("/").partition("/")
        if kind in ("backup", "storage") and p != "/cluster/storage":
            rows = S[kind]
            if self.command == "PUT":
                form.update({k: int(form[k]) for k in ("enabled", "all") if k in form})
                if "prune-backups" in form:
                    pairs = form["prune-backups"].split(",")
                    form["prune-backups"] = dict(x.split("=") for x in pairs)
                gone = [k for k in form.pop("delete", "").split(",") if k]
                rows[one] = {k: v for k, v in {**rows[one], **form}.items() if k not in gone}
                return self.reply(None)
            if one:
                return self.reply(rows.get(one), 200 if one in rows else 500)
            return self.reply([r for r in rows.values() if q.get("type") in (None, r.get("type"))])
        if p == "/cluster/backup-info/not-backed-up":
            return self.reply([{"vmid": i, "name": NAMES[i], "type": "lxc"} for i in S["unsaved"]])
        if p == "/cluster/status":
            return self.reply([{"type": "node", "name": "pve", "local": 1, "online": 1}])
        if p == "/nodes":
            return self.reply([{"node": "pve", "status": "online"}])
        if p == "/nodes/pve/status":
            return self.reply(
                {"memory": {"used": S["used"], "total": 16 * G, "free": 16 * G - S["used"]}}
            )
        if p == "/nodes/pve/storage/local/content":
            return self.reply(
                [
                    {
                        "volid": f"local:vztmpl/debian-13-standard_13.{v}-1_{a}.tar.zst",
                        "content": "vztmpl",
                    }
                    for v, a in ((1, "amd64"), (2, "amd64"), (3, "arm64"))
                ]
            )
        if p == "/nodes/pve/lxc" and self.command == "POST":
            S["made"][form["vmid"]] = form
            S["guests"][form["vmid"]] = dict(
                vmid=int(form["vmid"]),
                name=form["hostname"],
                type="lxc",
                node="pve",
                status="running",
                maxcpu=1,
                cpu=0,
                mem=0,
                maxmem=0,
                maxdisk=0,
                pool=form.get("pool"),
            )
            return self.reply("UPID:pve:00000001:00000001:00000001:vzcreate:1:labbuild@pve!lab:")
        if p.startswith("/nodes/pve/tasks/"):
            return self.reply(
                {
                    "status": "stopped",
                    "exitstatus": "OK",
                    "upid": "x",
                    "type": "x",
                    "node": "pve",
                    "pid": 1,
                    "starttime": 1,
                    "user": "x",
                    "id": "1",
                    "pstart": 1,
                }
                if p.endswith("/status")
                else []
            )
        m = re.fullmatch(r"/nodes/pve/lxc/(\d+)(?:/(.+))?", p)
        if (
            m
            and m[2] == "config"
            and self.command == "GET"
            and m[1] in S["guests"]
            and m[1] not in S["made"]
        ):
            return self.reply(
                {
                    "hostname": S["guests"][m[1]]["name"],
                    "net0": f"name=eth0,bridge=vmbr0,ip=10.0.10.{int(m[1]) % 90}/24,gw=10.0.10.1",
                }
            )
        if m and m[1] in S["made"]:
            c, what = S["made"][m[1]], m[2]
            if self.command == "DELETE":
                del S["made"][m[1]], S["guests"][m[1]]
                return self.reply(
                    "UPID:pve:00000001:00000001:00000001:vzdestroy:1:labbuild@pve!lab:"
                )
            if what == "config":
                keep = {
                    k: v
                    for k, v in c.items()
                    if k
                    in (
                        "hostname",
                        "description",
                        "features",
                        "net0",
                        "ostype",
                        "arch",
                        "cmode",
                        "tty",
                        "console",
                    )
                }
                size = (
                    c["rootfs"].split(":")[1].split(",")[0]
                    if ":" in c["rootfs"]
                    else re.search(r"size=(\d+)", c["rootfs"])[1]
                )
                keep.update({k: int(keep[k]) for k in ("tty", "console") if k in keep})
                return self.reply(
                    {
                        "arch": "amd64",
                        **keep,
                        "cores": int(c.get("cores", 1)),
                        "memory": int(c["memory"]),
                        "swap": int(c.get("swap", 0)),
                        "onboot": int(c.get("onboot", 0)),
                        "unprivileged": int(c.get("unprivileged", 0)),
                        "rootfs": f"local-lvm:vm-{m[1]}-disk-0,size={size}G",
                        "digest": "x",
                    }
                )
            if what == "status/current":
                return self.reply(
                    {
                        "status": S["guests"][m[1]]["status"],
                        "vmid": int(m[1]),
                        "name": c["hostname"],
                    }
                )
            if what and what.startswith("status/"):
                S["guests"][m[1]]["status"] = "running" if what.endswith("start") else "stopped"
                return self.reply("UPID:pve:00000001:00000001:00000001:vzstart:1:labbuild@pve!lab:")
            if what == "interfaces":
                return self.reply(
                    [{"name": "eth0", "hwaddr": "02:00:00:00:00:99", "inet": "10.0.10.50/24"}]
                )
        print("NOT FOUND", self.command, self.path, raw[:300], flush=True)
        self.reply(None, 404 if not (m and self.command == "GET") else 500)

    do_GET = do_POST = do_PUT = do_DELETE = handle_any

    def log_message(self, *args):
        pass

http.server.ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), Handler).serve_forever()
