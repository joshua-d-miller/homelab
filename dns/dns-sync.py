#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   dns-sync
#
#   Version:   2.1.0
#   Author:    Joshua Miller
#   Created:   2026-12-20
#   Updated:   2026-12-20
#
#   Purpose:   Keep DNS (BIND) and Omada client names in step with the DHCP
#              leases in OPNsense (Kea), using one list of names.
#
#              DNS (default run, every minute). Names come from, in this order:
#                1. names.ini, "mac = Area | Device" per line, # starts a
#                   comment. The DNS name is worked out as device.area (letters
#                   and digits only), unless the line ends with
#                   "; some.dns.name", which is used instead.
#                2. The FreeRADIUS user list (username = MAC, description =
#                   name), for devices that are not in names.ini.
#              Zones with auto_names = yes also name devices in neither list:
#              their own hostname, or hostname-<last 4 of MAC> when the
#              hostname is generic (see [names] generic) or missing.
#
#              Omada (--omada, every few minutes). Sets each Omada client's
#              name to its names.ini name exactly as typed, and sets it again
#              whenever Omada's differs. Never clears a name.
#
#   Runs as:   root, from systemd timers (dns-sync.timer and omada-names.timer),
#              on the host that runs BIND. Needs nsupdate and a TSIG key per
#              zone.
#
#   Usage:     dns-sync.py [--dry-run] [--full] [--omada] [--selftest]
#                --dry-run   print what would change, touch nothing
#                --full      re-push every DNS record (use after restoring BIND
#                            zones; the state file is otherwise trusted)
#                --omada     sync client names to Omada instead of DNS
#                --selftest  check the name parsing, needs no config
#
#   Returns:   0 on success. Non-zero if a lookup fails or an Omada rename
#              fails.
#
#   Known limitations
#     - IPv4 and A records only (no PTR records).
#     - Talks to BIND at 127.0.0.1, so it has to run on the BIND host.
#     - Omada: only clients the controller lists right now are renamed; the
#       others get their name the next time they connect.
#     - Omada: the controller's certificate is not checked unless ca_file or
#       verify_tls = yes is set in [omada].
#     - Omada: a pinned ca_file stops working when the controller makes a new
#       certificate; fetch it again (see README).
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 2.1.0   | 2026-12-20 | Joshua Miller | Hardening. Omada: ca_file checks|
#   |         |            |               | the controller's certificate.   |
#   |         |            |               | Lease addresses that are not a  |
#   |         |            |               | plain IPv4 address are skipped, |
#   |         |            |               | so a bad lease can't put extra  |
#   |         |            |               | commands in the BIND update.    |
#   |         |            |               | config.ini must be chmod 600    |
#   |         |            |               | and owned by the user running   |
#   |         |            |               | this, or the run stops.         |
#   | 2.0.0   | 2026-12-20 | Joshua Miller | Merged the Omada client-name    |
#   |         |            |               | sync into this script (--omada).|
#   |         |            |               | names.ini is now the main list: |
#   |         |            |               | one name per device, with the   |
#   |         |            |               | DNS name derived from it.       |
#
#   Earlier versions (not in this repo) only synced Kea leases to BIND, with
#   names from FreeRADIUS.
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import base64, configparser, ipaddress, json, os, re, ssl, subprocess, sys, tempfile, time, urllib.request

CONF = "/etc/dns-sync/config.ini"
NAMES_FILE = "/etc/dns-sync/names.ini"
STATE = "/var/lib/dns-sync/state.json"
NAMES_CACHE = "/var/lib/dns-sync/names.json"
TTL = 60
LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
MAC = re.compile(r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$")


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# CHECKS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------------- ###
### | check_private | ###
### ----------------- ###
# Stops the run unless the config file exists, is owned by whoever is running
# this, and nobody else can read it (it holds API secrets).
def check_private(path):
    try:
        st = os.stat(path)
    except OSError as e:
        sys.exit(f"cannot read {path}: {e}")
    if st.st_uid != os.geteuid() or st.st_mode & 0o077:
        sys.exit(f"{path} must be owned by the user running this and be chmod 600 (it holds API secrets)")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# NAMES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | slug | ###
### -------- ###
# Turns text into something safe to use in a DNS name: lowercase, apostrophes
# dropped, "&" spelled out, anything else that is not a letter or digit becomes
# a single dash.
def slug(text):
    s = text.lower().replace("'", "").replace("&", "and")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------------ ###
### | drop_duplicate_names | ###
### ------------------------ ###
# Removes every MAC whose name is claimed by more than one MAC, and says so.
# Returns the same dict.
def drop_duplicate_names(names):
    claims = {}
    for mac, label in names.items():
        claims.setdefault(label, []).append(mac)
    for label, macs in claims.items():
        if len(macs) > 1:
            print(f"skip duplicate name {label}: {macs}", file=sys.stderr)
            for m in macs:
                del names[m]
    return names

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | names_from_radius | ###
### --------------------- ###
# FreeRADIUS user rows -> {mac: dns_label}. Skips disabled users, usernames that
# are not a MAC, descriptions that make no usable name, and any name claimed by
# more than one MAC.
def names_from_radius(rows):
    names = {}
    for r in rows:
        mac = str(r.get("username", "")).strip().lower()
        label = slug(str(r.get("description", "")))
        if str(r.get("enabled")) not in ("1", "true", "True") or not MAC.match(mac):
            continue
        if not LABEL.match(label):
            print(f"skip {mac}: description {r.get('description')!r} makes no usable name", file=sys.stderr)
            continue
        names[mac] = label
    return drop_duplicate_names(names)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | dns_name | ###
### ------------ ###
# 'Device.Room.Area' -> 'device.room.area'. Each dot-separated part is slugged
# and must be a valid DNS label. Returns '' if any part is unusable.
def dns_name(text):
    parts = [slug(p) for p in text.split(".")]
    return ".".join(parts) if all(LABEL.match(p) for p in parts) else ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | derive_dns | ###
### -------------- ###
# 'Basement | Pat's Office Lights' -> 'patsofficelights.basement'
# (device first, then area, letters and digits only).
def derive_dns(text):
    parts = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in text.split("|")]
    return ".".join(reversed(parts)) if len(parts) == 2 else "".join(parts)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | read_names_file | ###
### ------------------- ###
# names.ini -> {mac: (dns_name, shown_name)}. A missing file means no names. A
# bad line is skipped with a note.
def read_names_file(path):
    names = {}
    if not os.path.exists(path):
        return names
    for n, line in enumerate(open(path), 1):
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        mac, _, rest = line.partition("=")
        shown, _, override = rest.partition(";")
        mac, shown, override = mac.strip().lower(), shown.strip(), override.strip()
        if override and not re.fullmatch(r"[A-Za-z0-9.-]+", override):  # an old-style "dns ; Friendly" line
            override, shown = "?", ""
        dns = dns_name(override or derive_dns(shown))
        if not MAC.match(mac) or not shown or not dns:
            print(f"skip {path} line {n}: need 'aa:bb:cc:dd:ee:ff = Area | Device'", file=sys.stderr)
            continue
        names[mac] = (dns, shown)
    return names

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | mac4 | ###
### -------- ###
# The last four hex digits of a lease's MAC address.
def mac4(row):
    return row["hwaddr"].lower().replace(":", "")[-4:]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | auto_label | ###
### -------------- ###
# Name for a device with no entry in either list: its own hostname, or
# hostname-<mac4> when the hostname is generic (on the list) or unusable.
# Returns (label, kind) with kind plain|suffixed.
def auto_label(row, generic):
    host = slug((row.get("hostname") or "").split(".")[0])[:50].strip("-")
    if LABEL.match(host) and host not in generic:
        return host, "plain"
    return f"{host if LABEL.match(host) else 'device'}-{mac4(row)}", "suffixed"


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# DNS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | plan | ###
### -------- ###
# Works out what to change. zones: {if_descr: (zone, tsig_keyfile, auto_names)};
# state: {fqdn: {ip, zone, key}}. auto_names zones also name devices missing from
# `names` (see auto_label). Returns (changes, removals) as {fqdn: {ip, zone,
# key}} and [fqdn].
def plan(rows, names, zones, state, now, full=False, generic=frozenset()):
    entries = []  # (label, kind, row, zone)
    for r in rows:
        zone = zones.get(r.get("if_descr"))
        mac = (r.get("hwaddr") or "").lower()
        if not zone or not MAC.match(mac):
            continue
        try:  # the address goes into an nsupdate command, so it must be a plain IPv4 address
            ipaddress.IPv4Address(r.get("address"))
        except ValueError:
            continue
        # reservations always count; dynamic leases only while active and unexpired
        if r.get("lease_type") != "static" and (r.get("state") != 0 or r.get("expire", 0) < now):
            continue
        if mac in names:
            entries.append((names[mac], "radius", r, zone))
        elif zone[2]:
            entries.append((*auto_label(r, generic), r, zone))
    owners = {}  # (label, zone) -> set of MACs claiming it
    for label, _, r, zone in entries:
        owners.setdefault((label, zone[0]), set()).add(r["hwaddr"].lower())
    want = {}
    for label, kind, r, zone in entries:
        if kind == "plain" and len(owners[(label, zone[0])]) > 1:  # two devices, one hostname: suffix both
            label = f"{label}-{mac4(r)}"
        want[f"{label}.{zone[0]}"] = {"ip": r["address"], "zone": zone[0], "key": zone[1]}
    changes = {f: v for f, v in want.items() if full or state.get(f, {}).get("ip") != v["ip"]}
    removals = [f for f in state if f not in want]
    return changes, removals

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | opn_get | ###
### ----------- ###
# Reads one list from the OPNsense API. Refuses a partial answer, so a short
# list can never cause records to be deleted.
def opn_get(c, path):
    tok = base64.b64encode(f"{c['opnsense']['key']}:{c['opnsense']['secret']}".encode()).decode()
    req = urllib.request.Request(c["opnsense"]["url"] + path, headers={"Authorization": "Basic " + tok})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = json.JSONDecoder().raw_decode(r.read().decode())[0]  # ignore anything after the first JSON document
    rows = data["rows"]
    if data.get("total") != len(rows):  # never delete records on a partial answer
        sys.exit(f"partial answer from {path}: total={data.get('total')} rows={len(rows)}")
    return rows

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | load_names | ###
### -------------- ###
# FreeRADIUS names, saved to a cache after each good read. If OPNsense can't be
# reached, the last cached names are used rather than deleting records.
def load_names(c):
    try:
        names = names_from_radius(opn_get(c, "/api/freeradius/user/searchUser?current=1&rowCount=5000"))
        os.makedirs(os.path.dirname(NAMES_CACHE), exist_ok=True)
        json.dump(names, open(NAMES_CACHE, "w"))
        return names
    except Exception as e:  # RADIUS list unavailable: keep last known names rather than deleting records
        if not os.path.exists(NAMES_CACHE):
            sys.exit(f"cannot read FreeRADIUS users and no cache: {e}")
        print(f"warning: using cached names ({e})", file=sys.stderr)
        return json.load(open(NAMES_CACHE))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | nsupdate | ###
### ------------ ###
# Sends one batch of record changes for a zone to BIND.
def nsupdate(zone, key, lines):
    text = f"server 127.0.0.1\nzone {zone}\n" + "\n".join(lines) + "\nsend\n"
    subprocess.run(["nsupdate", "-k", key], input=text, text=True, check=True)


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# OMADA
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------------- ###
### | omada_renames | ###
### ----------------- ###
# [(omada_mac, old, new)] for the clients whose Omada name differs from names.ini.
def omada_renames(clients, shown):
    out = []
    for x in clients:
        mac = (x.get("mac") or "").lower().replace("-", ":")
        if mac in shown and x.get("name") != shown[mac]:
            out.append((x["mac"], x.get("name"), shown[mac]))
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | omada_tls | ###
### ------------- ###
# The TLS settings for talking to Omada. ca_file (the controller's own
# certificate, or the CA that signed it) checks the controller is the one you
# trust. The hostname is not compared, because a self-signed certificate rarely
# names the IP. verify_tls = yes uses the system's CAs instead. With neither,
# nothing is checked.
def omada_tls(o):
    if o.get("ca_file"):
        ctx = ssl.create_default_context(cafile=o["ca_file"])
        ctx.check_hostname = False
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT  # self-signed controller certs often fail the strict checks
        return ctx
    if o.getboolean("verify_tls", fallback=False):
        return ssl.create_default_context()
    return ssl._create_unverified_context()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | omada_sync | ###
### -------------- ###
# Sets each Omada client's name to its names.ini name. Only clients Omada lists
# right now are touched; the others get their name the next time they connect.
def omada_sync(c, shown, dry):
    o = c["omada"]
    ctx = omada_tls(o)
    base, oid = o["url"].rstrip("/"), o["omada_id"]

    def api(path, headers=None, body=None, method=None):
        req = urllib.request.Request(base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        with urllib.request.urlopen(req, context=ctx, timeout=20) as r:
            data = json.load(r)
        if data.get("errorCode") not in (0, None):
            raise RuntimeError(f"{path}: {data.get('msg')}")
        return data

    tok = api("/openapi/authorize/token?grant_type=client_credentials",
              body={"omadacId": oid, "client_id": o["client_id"], "client_secret": o["client_secret"]})
    h = {"Authorization": "AccessToken=" + tok["result"]["accessToken"]}
    want = o.get("site", "")
    sites = [s for s in api(f"/openapi/v1/{oid}/sites?page=1&pageSize=100", h)["result"]["data"]
             if not want or s.get("name") == want]
    if len(sites) != 1:
        sys.exit(f"omada: expected one site{' named ' + want if want else ''}, found {len(sites)}; set site = in [omada]")
    sid = sites[0]["siteId"]
    clients, page = [], 1
    while True:
        r = api(f"/openapi/v1/{oid}/sites/{sid}/clients?page={page}&pageSize=100", h)["result"]
        clients += r["data"]
        if not r["data"] or len(clients) >= r["totalRows"]:
            break
        page += 1
    failed = 0
    for mac, old, new in omada_renames(clients, shown):
        print(f"rename {mac}: {old} -> {new}")
        if dry:
            continue
        try:
            api(f"/openapi/v1/{oid}/sites/{sid}/clients/{mac}/name", h, {"name": new}, "PATCH")
        except Exception as e:
            failed += 1
            print(f"  failed: {e}", file=sys.stderr)
    if failed:
        sys.exit(1)


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SELF-TEST AND MAIN
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------ ###
### | selftest | ###
### ------------ ###
# Checks the name parsing and the Omada rename list. Needs no config and talks
# to nothing. The "skip" notes it prints are expected: they come from the two
# bad lines in the sample file.
def selftest():
    assert derive_dns("Basement | Pat's Office Lights") == "patsofficelights.basement"
    assert derive_dns("Basement Bathroom | Fan") == "fan.basementbathroom"
    assert dns_name("a..b") == "" and dns_name("lights.office") == "lights.office"
    with tempfile.NamedTemporaryFile("w", suffix=".ini") as f:
        f.write("# c\n02:00:00:00:00:aa = Basement | Office Light\naa:bb:cc:dd:ee:ff = Kitchen | Lamp ; lamp.kitchen2\n"
                "bad line\n11:22:33:44:55:66 = old-dns-name ; Hall | Old\n")
        f.flush()
        got = read_names_file(f.name)
    assert got == {"02:00:00:00:00:aa": ("officelight.basement", "Basement | Office Light"),
                   "aa:bb:cc:dd:ee:ff": ("lamp.kitchen2", "Kitchen | Lamp")}, got
    assert omada_renames([{"mac": "02-00-00-00-00-AA", "name": "x"}, {"mac": "AA-AA-AA-AA-AA-AA", "name": "y"}],
                         {"02:00:00:00:00:aa": "Z"}) == [("02-00-00-00-00-AA", "x", "Z")]
    zone = {"IoT": ("iot.example.com", "k", False)}
    lease = {"if_descr": "IoT", "hwaddr": "02:00:00:00:00:aa", "address": "10.0.0.5", "lease_type": "static"}
    assert plan([lease], {"02:00:00:00:00:aa": "a.b"}, zone, {}, 0)[0] == {
        "a.b.iot.example.com": {"ip": "10.0.0.5", "zone": "iot.example.com", "key": "k"}}
    for bad in ("10.0.0.5\nupdate delete x.iot.example.com", "::1", "300.1.1.1", None):
        assert plan([{**lease, "address": bad}], {"02:00:00:00:00:aa": "a.b"}, zone, {}, 0) == ({}, []), bad
    with tempfile.NamedTemporaryFile() as f:
        os.chmod(f.name, 0o600)
        check_private(f.name)
        os.chmod(f.name, 0o644)
        try:
            check_private(f.name)
            raise AssertionError("a world-readable config was accepted")
        except SystemExit:
            pass
    print("selftest ok")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | main | ###
### -------- ###
# Reads the config and the names, then does the Omada sync (--omada) or the DNS
# sync (default).
def main():
    dry, full = "--dry-run" in sys.argv, "--full" in sys.argv
    if "--selftest" in sys.argv:
        return selftest()
    check_private(CONF)
    c = configparser.ConfigParser(interpolation=None)
    c.read(CONF)
    file_names = read_names_file(NAMES_FILE)
    if "--omada" in sys.argv:
        return omada_sync(c, {m: v[1] for m, v in file_names.items()}, dry)
    zones = {s[5:]: (c[s]["zone"], c[s]["tsig_key"], c[s].getboolean("auto_names", fallback=False))
             for s in c.sections() if s.startswith("zone:")}
    generic = {slug(g) for g in c.get("names", "generic", fallback="").split(",") if g.strip()}
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    leases = opn_get(c, "/api/kea/leases4/search")
    names = drop_duplicate_names({**load_names(c), **{m: v[0] for m, v in file_names.items()}})  # names.ini wins
    changes, removals = plan(leases, names, zones, state, time.time(), full, generic)

    by_zone = {}  # (zone, key) -> nsupdate lines
    for f, v in changes.items():
        by_zone.setdefault((v["zone"], v["key"]), []).extend(
            [f"update delete {f} A", f"update add {f} {TTL} A {v['ip']}"])
        print(f"set    {f} -> {v['ip']}")
    for f in removals:
        by_zone.setdefault((state[f]["zone"], state[f]["key"]), []).append(f"update delete {f} A")
        print(f"remove {f}")
    if dry or not by_zone:
        return
    for (zone, key), lines in by_zone.items():
        nsupdate(zone, key, lines)
    state.update(changes)
    for f in removals:
        state.pop(f, None)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, "w"), indent=1)


if __name__ == "__main__":
    main()
