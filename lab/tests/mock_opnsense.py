# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   mock_opnsense.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Stand-in for OPNsense, for tests only. Serves the API calls the
#              lab uses and a config.xml in OPNsense's layout. Every value
#              holding SECRET must never leave the collector. POST
#              /api/test/set {"fail": "part of a path"} makes calls fail.
#
#   Usage:     mock_opnsense.py <port>
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import base64, html, http.server, json, re, sys, uuid

LOGINS = {
    "Basic " + base64.b64encode(f"{k}:{k}-secret".encode()).decode(): k
    for k in ("view-key-0123456789abc", "jobs-key-0123456789abc")
}
BLOCKS = {"sb": "Steven Black", "oisd1": "OISD Big", "hgz003": "HaGeZi Pro", "hgz011": "HaGeZi TIF"}
CHOICES = {"type", "lists", "allowlists", "blocklists", "wildcards", "source_nets", "subnet"}
SUBNETS = {"aaaaaaaa-0000-4000-8000-0000000000%d0" % n: f"10.0.{n}0.0/24" for n in (1, 2, 3, 4)}
IOT = [k for k, v in SUBNETS.items() if v == "10.0.20.0/24"][0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | rule | ###
### -------- ###
# A firewall rule the way OPNsense stores it.
def rule(
    seq,
    iface,
    action,
    src,
    dst,
    descr,
    enabled="1",
    dport="",
    sport="",
    src_not="0",
    dst_not="0",
    proto="any",
    ver="inet46",
):
    return dict(
        enabled=enabled,
        sequence=str(seq),
        interface=iface,
        interfacenot="0",
        action=action,
        quick="1",
        direction="in",
        ipprotocol=ver,
        protocol=proto,
        source_net=src,
        source_not=src_not,
        source_port=sport,
        destination_net=dst,
        destination_not=dst_not,
        destination_port=dport,
        log="0",
        description=descr,
    )

S = {
    "host": {
        str(uuid.uuid4()): dict(
            enabled="1",
            hostname=h,
            domain="example.net",
            rr="A",
            server="10.0.10.13",
            description="By hand",
        )
        for h in ("firewall", "omada", "ha", "home", "proxmox", "proxymanager", "mcaccess")
    },
    "blocklist": {
        "11111111-1111-4111-8111-111111111111": dict(
            enabled="1",
            type="hgz003,hgz011,oisd1,sb",
            lists="",
            allowlists="ok.example.com",
            source_nets="",
            wildcards="",
            address="",
            nxdomain="0",
            cache_ttl="72000",
            blocklists="aic-ngfts.lge.com,aic.lgtviot.com",
            description="Main",
        )
    },
    "reservation": {
        str(uuid.uuid4()): dict(
            subnet=IOT,
            ip_address="10.0.20.51",
            hw_address="02:00:00:00:00:51",
            hostname="",
            description="Bedroom fan",
        )
    },
    "user": {
        str(uuid.uuid4()): dict(enabled="1", username=m, password=m, description=d, vlan="20")
        for m, d in (
            ("02:00:00:00:00:01", "Office Lights"),
            ("02:00:00:00:00:02", "Kitchen Island"),
        )
    },
    "client": {
        str(uuid.uuid4()): dict(enabled="1", name=n, secret="SECRET-radius", ip=ip, require_ma="1")
        for n, ip in (
            ("Basement-AP", "10.0.10.6"),
            ("Upstairs-AP", "10.0.10.7"),
            ("Omada", "10.0.10.3"),
        )
    },
    "rules": [
        rule(
            1,
            "lan",
            "block",
            "10.0.10.15/32",
            "RFC1918",
            "Minecraft no direct internet",
            dst_not="1",
            sport="MC_Game_Port",
            proto="UDP",
        ),
        rule(5, "lan", "pass", "lan", "any", "Default allow LAN"),
        rule(10, "opt1", "pass", "opt1", "opt1ip", "IoT DNS", dport="53", proto="TCP/UDP"),
        rule(12, "opt1", "pass", "any", "mDNS_Multicast", "IoT mDNS", dport="5353", proto="UDP"),
        rule(
            14, "opt1", "pass", "Ceiling_Fans", "any", "Fan cloud", dport="55055-55065", proto="UDP"
        ),
        rule(20, "opt1", "reject", "Home_TVs", "any", "Block TVs from Internet"),
        rule(30, "opt1", "pass", "opt1", "any", "IoT cloud", dport="Cloud_Web_Access", proto="TCP"),
        rule(40, "opt1", "block", "any", "any", "Block the rest"),
        rule(50, "opt2", "pass", "opt2", "opt2ip", "Guest DNS", dport="53", proto="TCP/UDP"),
        rule(
            52,
            "opt2",
            "pass",
            "opt2",
            "fd12:3456:30::1/128",
            "Guest DNS v6",
            dport="53",
            proto="TCP/UDP",
            ver="inet6",
        ),
        rule(55, "opt2", "block", "opt2", "(self)", "Block Firewall Access"),
        rule(60, "opt2", "pass", "opt2", "Internal_All", "Guest internet", dst_not="1"),
        rule(70, "opt3", "pass", "opt3", "opt3ip", "Work DNS", dport="53", proto="TCP/UDP"),
        rule(75, "opt3", "block", "any", "(self)", "Block Firewall Access"),
        rule(80, "opt3", "pass", "opt3", "Internal_All", "Work internet", dst_not="1"),
    ],
    "alias": {
        "Home_TVs": ("mac", "02:00:00:00:00:61\n02:00:00:00:00:63"),
        "Cloud_Web_Access": ("port", "80\n443\n5223"),
        "MC_Game_Port": ("port", "19142\n19144"),
        "Omada_APs": ("host", "10.0.10.6\n10.0.10.7"),
        "Internal_All": ("network", "10.0.0.0/8\n172.16.0.0/12\n192.168.0.0/16\nfd00::/8"),
    },
    "radius": dict(enabled="1", vlanassign="1", fallbackvlan_enabled="1", fallbackvlan_id=""),
    "mdns": "10.0.10.20/32,10.0.20.20/32",
    "nat": "",
    "upnp": "0",
    "leases": {"total": 57, "rows": []},
    "fail": "",
    "calls": [],
}

S["rules"] = {f"00000000-0000-4000-8000-{i:012d}": r for i, r in enumerate(S["rules"])}
S["alias"] = {
    f"00000000-0000-4000-9000-{i:012d}": dict(
        enabled="1", name=n, type=t, content=c, description=""
    )
    for i, (n, (t, c)) in enumerate(S["alias"].items())
}
# What OPNsense fills in for a rule, and the fields it returns as {option: {value, selected}}.
PICKS = (
    "interface categories action direction ipprotocol protocol icmptype tcpflags1 tcpflags2 "
    "sched statetype state-policy overload shaper1 shaper2 gateway replyto prio set-prio "
    "set-prio-low tos"
).split()
RULE = {
    **dict.fromkeys(PICKS, ""),
    "statetype": "keep",
    "nosync": "0",
    "allowopts": "0",
    "log": "0",
    "nopfsync": "0",
    "disablereplyto": "0",
    "tcpflags_any": "0",
    "interfacenot": "0",
    "source_not": "0",
    "destination_not": "0",
    **dict.fromkeys(
        "sort_order source_port destination_port statetimeout adaptivestart adaptiveend max "
        "max-src-nodes max-src-states max-src-conn max-src-conn-rate max-src-conn-rates tag "
        "tagged".split(),
        "",
    ),
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | xml | ###
### ------- ###
# A value as config.xml writes it.
def xml(tag, value, attr=""):
    if isinstance(value, dict):
        body = "".join(xml(k, v) for k, v in value.items())
    else:
        body = html.escape(str(value))
    return f"<{tag}{attr}>{body}</{tag}>"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | many | ###
### -------- ###
# Several rows of the same kind.
def many(tag, rows):
    return "".join(xml(tag, r, f' uuid="{u}"') for u, r in rows.items())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | config | ###
### ---------- ###
# The whole config.xml.
def config():
    VLAN = {"lan": 10, "opt1": 20, "opt2": 30, "opt3": 40}
    faces = {
        "wan": ("igb0", ""),
        "lan": ("vtnet0", "LAN"),
        "opt1": ("vtnet0_vlan20", "IoT"),
        "opt2": ("vtnet0_vlan30", "Guest"),
        "opt3": ("vtnet0_vlan40", "Work"),
    }
    subnets = {
        u: dict(
            subnet=n, description="", pools=n.replace("0/24", "100-") + n.replace("0/24", "199")
        )
        for u, n in SUBNETS.items()
    }
    return (
        "<?xml version=\"1.0\"?>\n<opnsense><system><user><name>root</name><password>SECRET-hash"
        "</password><otp_seed>SECRET-otp</otp_seed></user></system>"
        "<interfaces>"
        + "".join(
            xml(
                k,
                {
                    "if": i,
                    "descr": d,
                    "enable": "1",
                    **(
                        {"ipaddr": "dhcp"}
                        if k == "wan"
                        else {"ipaddr": f"10.0.{VLAN[k]}.1", "subnet": "24"}
                    ),
                },
            )
            for k, (i, d) in faces.items()
        )
        + "</interfaces>"
        "<vlans>"
        + "".join(
            xml("vlan", {"if": "vtnet0", "tag": t, "vlanif": f"vtnet0_vlan{t}"})
            for t in (20, 30, 40)
        )
        + "</vlans>"
        "<nat><outbound><mode>automatic</mode></outbound>"
        + S["nat"]
        + "</nat><filter><rule><type>pass</type><interface>lan</interface><disabled>1</disabled>"
        "</rule></filter>"
        "<OPNsense><Firewall><Filter><rules>"
        + many("rule", S["rules"])
        + "</rules></Filter><Alias><aliases>"
        + many("alias", S["alias"])
        + "</aliases></Alias></Firewall>"
        "<freeradius><general>"
        + "".join(xml(k, v) for k, v in S["radius"].items())
        + "</general><client><clients>"
        + many("client", S["client"])
        + "</clients></client>"
        "<user><users>" + many("user", S["user"]) + "</users></user></freeradius>"
        "<Kea><dhcp4><subnets>"
        + many("subnet4", subnets)
        + "</subnets><reservations>"
        + many("reservation", S["reservation"])
        + "</reservations></dhcp4></Kea>"
        "<unboundplus><hosts>"
        + many("host", S["host"])
        + "</hosts><dnsbl>"
        + many("blocklist", S["blocklist"])
        + "</dnsbl></unboundplus>"
        f"<MDNSRepeater><enabled>1</enabled><blocklist>{S['mdns']}</blocklist></MDNSRepeater>"
        "<wireguard><privkey>SECRET-wg</privkey></wireguard></OPNsense>"
        f"<installedpackages><miniupnpd><config><enable>{S['upnp']}</enable></config></miniupnpd>"
        "</installedpackages></opnsense>"
    ).encode()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | shown | ###
### --------- ###
# OPNsense returns choice fields as {option: {value, selected}}.
def shown(kind, row):
    if kind == "rules":
        row = {**RULE, **row}
        return {
            "rule": {
                k: {o: {"value": o, "selected": 1} for o in v.split(",")} if k in PICKS else v
                for k, v in row.items()
            }
        }
    if kind == "alias":
        row = {
            **dict.fromkeys(
                ("proto", "interface", "categories", "updatefreq", "path_expression"), ""
            ),
            "counters": "0",
            **row,
        }
        pick = lambda text, cut=",": {o: {"value": o, "selected": 1} for o in text.split(cut) if o}
        return {
            "alias": {
                **row,
                "type": pick(row["type"]),
                "proto": pick(row["proto"]),
                "interface": pick(row["interface"]),
                "categories": pick(row["categories"]),
                "content": {
                    **pick(row["content"], "\n"),
                    "Some_Other": {"value": "Some_Other", "selected": 0},
                },
            }
        }
    out = dict(row)
    for key in CHOICES & row.keys():
        chosen = [v for v in row[key].split(",") if v]
        out[key] = {
            o: {"value": o, "selected": int(o in chosen)}
            for o in (BLOCKS if key == "type" else SUBNETS if key == "subnet" else chosen)
        }
    if kind == "host":
        out["rr"] = {
            o: {"value": o, "selected": int(o == row["rr"])} for o in ("A", "AAAA", "MX", "TXT")
        }
    return {kind: out}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Handler | ###
### ----------- ###
# Answers the API calls.
class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, body, code=200):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        path = self.path.split("?")[0].lower().replace("_", "")
        if path == "/api/test/set":  # tests change state from here
            S.update(body)
            return self.reply({})
        if path == "/api/test/dump":
            return self.reply(S)
        who = LOGINS.get(self.headers.get("Authorization"))
        if not who:
            return self.reply({"message": "Authentication Failed"}, 401)
        S["calls"].append(self.command + " " + path)
        if S["fail"] and S["fail"] in path:
            return self.reply({"message": "Simulated failure"}, 500)
        if path == "/api/core/backup/download/this":
            return self.reply(config())
        if who.startswith("view"):
            return self.reply({"message": "Forbidden"}, 403)
        if re.fullmatch(
            r"/api/(unbound|kea|freeradius)/service/(reconfigure|status|reconfiguregeneral|dnsbl)",
            path,
        ):
            return self.reply({"status": "running" if path.endswith("status") else "ok"})
        if path == "/api/unbound/diagnostics/testblocklist":
            d, out = body["domain"], []
            for u, b in S["blocklist"].items():
                hit = (
                    d.startswith("ads.")
                    and "hgz003" in b["type"]
                    and d not in b["allowlists"].split(",")
                )
                out = [
                    {
                        "status": "OK",
                        "domain": d,
                        **(
                            {
                                "action": "Block",
                                "bl": BLOCKS["hgz003"],
                                "category": "HaGeZi",
                                "source_nets": [],
                            }
                            if hit
                            else {"action": "Pass"}
                        ),
                    }
                ]
            return self.reply(out)
        if path == "/api/core/firmware/status":
            return self.reply(
                {
                    "status": "none",
                    "status_msg": "",
                    "product": {"product_version": "26.7.11p3", "product_check": {}},
                    "all_packages": {},
                }
            )
        if path == "/api/kea/leases4/search":
            return self.reply(S["leases"])
        if path == "/api/freeradius/user/searchuser":
            return self.reply(
                {"total": len(S["user"]), "rows": [{"uuid": u, **r} for u, r in S["user"].items()]}
            )
        if path == "/api/freeradius/client/searchclient":
            return self.reply(
                {
                    "rows": [
                        {"uuid": u, **{k: r[k] for k in ("enabled", "name", "secret", "ip")}}
                        for u, r in S["client"].items()
                    ]
                }
            )
        m = re.fullmatch(r"/api/firewall/aliasutil/(add|delete)/(\w+)", path)
        if m:
            row = next(r for r in S["alias"].values() if r["name"].lower().replace("_", "") == m[2])
            rows = row["content"].split("\n")
            rows = [r for r in rows if r != body["address"]] + [body["address"]] * (m[1] == "add")
            row["content"] = "\n".join(rows)
            return self.reply({"status": "done"})
        if path == "/api/unbound/settings/searchdnsbl":
            return self.reply({"rows": [{"uuid": u, **r} for u, r in S["blocklist"].items()]})
        if path == "/api/firewall/alias/searchitem":  # it also lists the ones OPNsense makes itself
            return self.reply(
                {
                    "rows": [{"uuid": "bogons", "name": "bogons", "type": "external"}]
                    + [
                        {"uuid": u, "name": r["name"], "type": r["type"]}
                        for u, r in S["alias"].items()
                    ]
                }
            )
        if path == "/api/firewall/alias/reconfigure":
            return self.reply({"status": "ok"})
        if path == "/api/firewall/filter/apply":
            return self.reply({"status": "OK\n\n"})
        path = re.sub(
            "^/api/firewall/alias/(add|get|set|del)item", r"/api/firewall/filter/\1alias", path
        )
        m = re.fullmatch(
            r"/api/(?:unbound/settings|kea/dhcpv4|freeradius/user|freeradius/client|firewall/filter)/(add|get|set|del)(hostoverride|dnsbl|reservation|user|client|rule|alias)(?:/([\w-]+))?",
            path,
        )
        if not m:
            print("NOT FOUND", self.command, self.path, flush=True)
            return self.reply({"message": "Not found"}, 404)
        action, kind, key = (
            m[1],
            {"hostoverride": "host", "dnsbl": "blocklist"}.get(m[2], m[2]),
            m[3],
        )
        body = {("rules" if k == "rule" else k): v for k, v in body.items()}
        kind = "rules" if kind == "rule" else kind
        rows = S[kind]
        if action == "add":
            if kind == "reservation" and any(
                r["ip_address"] == body[kind]["ip_address"] for r in rows.values()
            ):
                return self.reply(
                    {
                        "result": "failed",
                        "validations": {"reservation.ip_address": "Duplicate IP address"},
                    }
                )
            key = str(uuid.uuid4())
            rows[key] = body[kind]
            return self.reply({"result": "saved", "uuid": key})
        if key not in rows:
            return self.reply([] if action == "get" else {"result": "not found"})
        if action == "get":
            return self.reply(shown(kind, rows[key]))
        if action == "set":
            rows[key].update(body[kind])
            return self.reply({"result": "saved"})
        del rows[key]
        return self.reply({"result": "deleted"})

    do_GET = do_POST = handle_any

    def log_message(self, *args):
        pass

http.server.ThreadingHTTPServer(("0.0.0.0", int(sys.argv[1])), Handler).serve_forever()
