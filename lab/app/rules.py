# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   rules.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   The house rules. Each returns text when it passes, raises
#              Broken when it fails and Unknown when it can't tell.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, socket, ssl, urllib.request

import modules
from clients import tls

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Broken | ###
### ---------- ###
# A rule does not hold.
class Broken(Exception):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Unknown | ###
### ----------- ###
# There is not enough to tell.
class Unknown(Exception):
    pass

ANY = ("any", "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | fact | ###
### -------- ###
# One fact. Raises Unknown when it was not read, so a missing answer never
# counts as a pass.
def fact(facts, source, *path):
    node = facts.get(source)
    if node is None:
        raise Unknown(f"{source} was not read")
    for p in path:
        if not isinstance(node, (dict, list)) or (isinstance(node, dict) and p not in node):
            raise Unknown(f"{source} did not report {p}")
        node = node[p]
    if node is None:
        raise Unknown(f"{source} did not report {path[-1]}")
    return node

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | interface | ###
### ------------- ###
# What OPNsense calls the network on a VLAN.
def interface(facts, vlan):
    found = [k for k, v in fact(facts, "opnsense", "interfaces").items() if v["vlan"] == vlan]
    if len(found) != 1:
        raise Unknown(f"found {len(found)} OPNsense interfaces on VLAN {vlan}")
    return found[0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | rules_on | ###
### ------------ ###
# Enabled inbound rules that can match on one interface, in the order
# OPNsense tries them.
def rules_on(facts, name):
    rules = fact(facts, "opnsense", "rules")
    if not rules:
        raise Unknown("OPNsense has no rules in the new format")
    if fact(facts, "opnsense", "old_rules"):
        raise Unknown("OPNsense also has rules turned on in the old format, which this can't read")
    floating, own = [], []
    for r in rules:
        if not r["enabled"] or r["direction"] == "out":
            continue
        if len(r["interfaces"]) == 1 and not r["not_interfaces"]:
            if r["interfaces"][0] == name:
                own.append(r)
        elif not r["interfaces"] or (name in r["interfaces"]) != r["not_interfaces"]:
            floating.append(r)
    return floating + own

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | bare | ###
### -------- ###
# One address, written with or without its /32 or /128.
def bare(address):
    return address.removesuffix("/32").removesuffix("/128")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | title | ###
### --------- ###
# A rule's name, in quotes.
def title(rule):
    return f'"{rule["description"] or rule["id"]}"'

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | alias | ###
### --------- ###
# A list that has to be there, turned on and filled.
def alias(facts, name):
    a = fact(facts, "opnsense", "aliases").get(name)
    if not a or not a["enabled"] or not a["content"]:
        raise Broken(f"the alias {name} is missing, turned off or empty")
    return a

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | radius | ###
### ---------- ###
# RADIUS is on and never returns VLAN 10.
def radius(facts, s):
    r = fact(facts, "opnsense", "radius")
    if not r["enabled"]:
        raise Broken("RADIUS is turned off")
    ten = [u["name"] or u["mac"] for u in r["users"] if u["vlan"] == "10"]
    if ten:
        raise Broken("RADIUS returns VLAN 10 for " + ", ".join(ten))
    if not r["fallback"]:
        raise Broken("the VLAN fallback is off, so unknown devices are rejected")
    if r["fallback_vlan"]:
        raise Broken(f"the fallback VLAN is {r['fallback_vlan']}; it must be blank")
    return f"{len(r['users'])} devices listed, none on VLAN 10, fallback on and blank"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | network | ###
### ----------- ###
# One Wi-Fi network, by name.
def network(facts, name):
    found = [n for n in fact(facts, "omada", "networks") if n["name"] == name]
    if len(found) != 1:
        raise Unknown(f"Omada has {len(found)} networks named {name}")
    return found[0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | main_wifi | ###
### ------------- ###
# The main Wi-Fi stays on the Default VLAN.
def main_wifi(facts, s):
    n = network(facts, s["wifi"]["main"])
    if n["vlan"] is not None:
        raise Broken(f"{n['name']} is set to VLAN {n['vlan']}; it must be Default")
    return f"{n['name']} uses the Default VLAN"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | iot_wifi | ###
### ------------ ###
# The IoT Wi-Fi keeps the settings that simple devices need.
def iot_wifi(facts, s):
    n, wrong = network(facts, s["wifi"]["iot"]), []
    for field, want, what in (
        ("security", 3, "security is not WPA-Personal"),
        ("wpa", 2, "it is not WPA2 only"),
        ("pmf", 3, "PMF is not off"),
        ("vlan", s["vlans"]["iot"], f"VLAN is {n['vlan']}"),
    ):
        if n[field] is None and field != "vlan":
            raise Unknown(f"Omada did not report {field} for {n['name']}")
        if n[field] != want:
            wrong.append(what)
    if wrong:
        raise Broken(f"{n['name']}: " + "; ".join(wrong))
    return f"{n['name']} is WPA2 only, PMF off, VLAN {n['vlan']}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | load_balancing | ###
### ------------------ ###
# Omada's load balancing is off.
def load_balancing(facts, s):
    aps = [d for d in fact(facts, "omada", "devices") if d["type"] == "ap"]
    if not aps:
        raise Unknown("Omada listed no access points")
    # It matters because it kicks weak IoT devices, and those never use 6 GHz.
    on = [
        f"{d['name']} ({', '.join(k)})"
        for d in aps
        if (k := [x for x in d["load_balancing"] if not x.lower().endswith("6g")])
    ]
    if on:
        raise Broken("on for " + "; ".join(on))
    return f"off on {len(aps)} access points"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | tv_block | ###
### ------------ ###
# The TVs can't reach the internet.
def tv_block(facts, s):
    alias(facts, s["aliases"]["tvs"])
    name = interface(facts, s["vlans"]["iot"])
    rules = rules_on(facts, name)
    block = next(
        (
            i
            for i, r in enumerate(rules)
            if r["action"] in ("block", "reject")
            and r["source"] == s["aliases"]["tvs"]
            and not r["source_not"]
            and r["destination"] in ANY
            and not r["destination_port"]
            and r["protocol"] == "any"
        ),
        None,
    )
    if block is None:
        raise Broken("the rule that blocks TVs from the internet is missing or turned off")
    # A pass that a TV matches and that reaches the internet. Asking for the time is fine.
    opens = [
        (i, r)
        for i, r in enumerate(rules)
        if r["action"] == "pass"
        and (r["source_not"] or r["source"] in (*ANY, name, s["aliases"]["tvs"]))
        and (r["destination_not"] or r["destination"] in ANY)
        and r["destination_port"] not in ("123", "ntp")
    ]
    early = [title(r) for i, r in opens if i < block]
    if early:
        raise Broken(f"{early[0]} comes before the TV block, so TVs can get online")
    covered = rules[block]["version"]
    if any(r["version"] != covered for _, r in opens) and covered != "inet46":
        raise Broken(
            f"the TV block only covers {'IPv4' if covered == 'inet' else 'IPv6'}, and a later "
            "rule lets the other through"
        )
    return "TVs are blocked before anything that reaches the internet"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | minecraft_block | ###
### ------------------- ###
# The Minecraft server can't be reached around its tunnel.
def minecraft_block(facts, s):
    alias(facts, s["aliases"]["minecraft_ports"])
    rules = rules_on(facts, "lan")
    want = lambda r: (
        r["action"] in ("block", "reject")
        and bare(r["source"]) == s["minecraft_address"]
        and r["source_port"] == s["aliases"]["minecraft_ports"]
        and (r["destination_not"] or r["destination"] in ANY)
    )
    if not any(map(want, rules)):
        raise Broken("the Minecraft direct-internet block is missing or turned off")
    if not want(rules[0]):
        raise Broken(f"{title(rules[0])} now comes before the Minecraft block")
    return "on, and first on LAN"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | isolated | ###
### ------------ ###
# Makes the check that a network can't reach the others.
def isolated(vlan):
    def check(facts, s):
        name, internal = interface(facts, s["vlans"][vlan]), s["aliases"]["internal"]
        inside = " ".join(alias(facts, internal)["content"])
        missing = [
            n
            for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8")
            if n not in inside
        ]
        if missing:
            raise Broken(f"{internal} no longer covers " + ", ".join(missing))
        rules, out, firewall = rules_on(facts, name), None, None
        for i, r in enumerate(rules):
            if r["action"] != "pass":
                if (
                    r["destination"] == "(self)"
                    and r["source"] in (*ANY, name)
                    and firewall is None
                    and r["protocol"] == "any"
                ):
                    firewall = i
                continue
            if r["destination"] == internal and r["destination_not"]:
                out = i if out is None else out
            elif not (
                r["destination_port"] in ("53", "domain")
                and not r["destination_not"]
                and bare(r["destination"]) in (name + "ip", *s["guest_dns"])
            ):
                raise Broken(f"{title(r)} lets it reach more than the internet and DNS")
        if out is None:
            raise Broken("the internet rule is missing or turned off")
        if firewall is None or firewall > out:
            raise Broken("the rule that blocks access to the firewall is missing, off or too low")
        return f"only reaches !{internal} and DNS"

    return check

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | nothing_open | ###
### ---------------- ###
# No port is open to the internet.
def nothing_open(facts, s):
    forwards = fact(facts, "opnsense", "port_forwards")
    wan = [
        f["description"] or "unnamed"
        for f in forwards
        if not f["interfaces"] or "wan" in f["interfaces"]
    ]
    if wan:
        raise Broken("port forward from the internet: " + ", ".join(wan))
    if fact(facts, "opnsense", "upnp"):
        raise Broken("UPnP is on")
    return "no port forwards, UPnP off"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | mdns | ###
### -------- ###
# Home Assistant is left out of the mDNS Repeater.
def mdns(facts, s):
    missing = [a for a in s["ha_addresses"] if a not in fact(facts, "opnsense", "mdns_blocklist")]
    if missing:
        raise Broken("missing from the mDNS Repeater blocklist: " + ", ".join(missing))
    return "both Home Assistant addresses are listed"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | backups | ###
### ----------- ###
# Every running guest is in a backup job.
def backups(facts, s):
    p = fact(facts, "proxmox")
    if not any(j["enabled"] for j in fact(facts, "proxmox", "jobs")):
        raise Broken("no Proxmox backup job is turned on")
    left = [
        f"{g['id']} {g['name']}"
        for g in p["guests"]
        if g["running"] and g["id"] in p["not_backed_up"]
    ]
    if left:
        raise Broken("not in a backup job: " + ", ".join(left))
    return "every running guest is in a job"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | wildcard | ###
### ------------ ###
# The ID of the wildcard certificate that lasts longest.
def wildcard(facts, s):
    found = [
        k
        for k, c in fact(facts, "npm", "certificates").items()
        if f"*.{s['domain']}" in c["domains"]
    ]
    return max(found, key=lambda k: facts["npm"]["certificates"][k]["expires"]) if found else None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | served | ###
### ---------- ###
# The day the certificate a site really hands out expires. NPM's own list
# can be ahead of its web server.
def served(address, name):
    host, port = address.rsplit(":", 1)
    try:
        with (
            socket.create_connection((host, int(port)), 10) as raw,
            tls().wrap_socket(raw, server_hostname=name) as c,
        ):
            return datetime.datetime.fromtimestamp(
                ssl.cert_time_to_seconds(c.getpeercert()["notAfter"]), datetime.timezone.utc
            ).date()
    except ssl.SSLError as e:
        raise Broken(
            f"{name} does not serve a valid certificate: "
            f"{getattr(e, 'verify_message', '') or e.reason}. {RESTART}"
        ) from None
    except OSError as e:
        raise Unknown(f"could not reach {name}: {e}") from None

RESTART = (
    "If NPM shows it as online, restart NPM's web server: pct exec 201 -- systemctl "
    "restart openresty"
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | late | ###
### -------- ###
# The sites that could use the wildcard certificate and don't. None when there
# is no such certificate.
def late(facts, s):
    wild = wildcard(facts, s)
    # It covers one level only, so the bare domain and deeper names keep their own.
    covered = lambda x: all(
        n.endswith("." + s["domain"]) and "." not in n[: -len(s["domain"]) - 1] for n in x["names"]
    )
    return wild and [
        x["names"][0]
        for x in fact(facts, "npm", "sites")
        if x["enabled"] and str(x["certificate_id"]) != wild and covered(x)
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | certificates | ###
### ---------------- ###
# Every site has a certificate that won't expire soon.
def certificates(facts, s):
    certs, sites = fact(facts, "npm", "certificates"), [
        x for x in fact(facts, "npm", "sites") if x["enabled"]
    ]
    used = {str(x["certificate_id"]) for x in sites}
    if "0" in used:
        raise Broken(
            "no certificate on "
            + ", ".join(x["names"][0] for x in sites if not x["certificate_id"])
        )
    if not used <= set(certs):
        raise Unknown("a site uses a certificate that NPM did not list")
    today = datetime.date.today()
    days = {k: (datetime.date.fromisoformat(certs[k]["expires"]) - today).days for k in used}
    low = [f"{certs[k]['name']} ({d} days)" for k, d in days.items() if d <= 14]
    if low:
        raise Broken("expires soon: " + ", ".join(sorted(low)))
    # A day's slack, because NPM may write the date in its own time zone.
    old = [
        n
        for x in sites
        for n in x["names"]
        if "*" not in n
        and (
            datetime.date.fromisoformat(certs[str(x["certificate_id"])]["expires"])
            - served(s["npm"]["https"], n)
        ).days
        > 1
    ]
    if old:
        raise Broken("still serving an old certificate: " + ", ".join(old) + ". " + RESTART)
    wild = wildcard(facts, s)
    # Until the first site moves over, separate certificates are how it is meant to be.
    if wild and wild in used and (left := late(facts, s)):
        raise Broken("not on the wildcard certificate yet: " + ", ".join(left))
    return f"{len(sites)} sites, {min(days.values(), default=0)} days or more left"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | list_downloads | ###
### ------------------ ###
# The blocklists can still be downloaded.
def list_downloads(facts, s):
    urls = sorted(
        {u for b in fact(facts, "opnsense", "blocklists") if b["enabled"] for u in b["urls"]}
    )
    bad = []
    for u in urls:
        try:
            with urllib.request.urlopen(
                urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=20
            ) as r:
                if not r.read(100):
                    bad.append(u)
        except Exception as e:
            if not hasattr(e, "code"):
                raise Unknown(f"could not reach {u}")
            bad.append(f"{u} ({e.code})")
    if bad:
        raise Broken("no longer downloads: " + ", ".join(bad))
    return f"{len(urls)} added lists download" if urls else "only built-in lists are used"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | bridges | ###
### ----------- ###
# Every HomeKit bridge runs.
def bridges(facts, s):
    b = fact(facts, "home_assistant", "bridges")
    bad = [f"{x['title']} ({x['state']})" for x in b if x["state"] != "loaded"]
    if not b:
        raise Unknown("Home Assistant listed no HomeKit bridges")
    if bad:
        raise Broken("not running: " + ", ".join(bad))
    return f"{len(b)} HomeKit entries running"

RULES = [
    ("radius", "RADIUS never returns VLAN 10", radius),
    ("main-wifi", "Main Wi-Fi uses the Default VLAN", main_wifi),
    ("iot-wifi", "IoT Wi-Fi stays WPA2 only", iot_wifi),
    ("load-balancing", "Omada load balancing is off", load_balancing),
    ("tvs", "TVs can't reach the internet", tv_block),
    ("minecraft", "Minecraft can't expose the home IP", minecraft_block),
    ("work", "Work is isolated", isolated("work")),
    ("guest", "Guest is isolated", isolated("guest")),
    ("open", "Nothing is open to the internet", nothing_open),
    ("mdns", "mDNS ignores Home Assistant", mdns),
    ("backups", "Every guest is backed up", backups),
    ("certificates", "Certificates are current", certificates),
    ("lists", "Blocklists still download", list_downloads),
    ("bridges", "HomeKit bridges are running", bridges),
]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | run | ###
### ------- ###
# Settings can list checks to leave out under "skip_checks", for things this
# network doesn't have.
def run(facts, settings, extra=(), only=None):
    results, skip = [], {*settings.get("skip_checks", []), *modules.off(settings, "checks")}
    for key, name, check in [
        r for r in [*RULES, *extra] if r[0] not in skip and (only is None or r[0] in only)
    ]:
        try:
            outcome, detail = "pass", check(facts, settings)
        except Broken as e:
            outcome, detail = "fail", str(e)
        except Unknown as e:
            outcome, detail = "unknown", str(e)
        except Exception as e:  # a rule that trips over odd data must never look like a pass
            outcome, detail = "unknown", f"the check itself failed ({type(e).__name__}: {e})"
        results.append({"id": key, "name": name, "outcome": outcome, "detail": detail})
    return results
