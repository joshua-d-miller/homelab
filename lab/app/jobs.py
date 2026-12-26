"""Every job the page can run. A job first makes a Plan (what will happen); Apply then runs its steps in order."""
import dataclasses, datetime, difflib, ipaddress, json, re, socket, ssl, time

import yaml

import collect, netmap
from clients import ApiError, HomeAssistant, NPM, OPNsense, Proxmox, Remote
from code_tools import Code
from rules import RESTART

SITE = r"[a-z0-9]([a-z0-9-]{0,40}[a-z0-9])?"
HOSTNAME = r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
DOMAIN = r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
MAC = r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}"
NAME = r"[A-Za-z0-9][A-Za-z0-9 '&()+.-]{0,38}"


class Stop(Exception):
    """The job can't go ahead, for a reason worth telling the person."""


@dataclasses.dataclass
class Step:
    label: str
    do: object            # returns a short note or None
    undo: object = None   # None: nothing to put back


@dataclasses.dataclass
class Plan:
    lines: list
    steps: list
    warning: str = ""
    detail: str = ""      # the full OpenTofu plan or a diff
    after: str = ""       # what is left for the person to do
    discard: object = None


@dataclasses.dataclass
class Field:
    name: str
    label: str
    pattern: str = ""
    kind: str = "text"    # text, password, select
    choices: object = None
    hint: str = ""
    optional: bool = False
    default: object = ""  # text, or a function that looks it up


@dataclasses.dataclass
class Job:
    id: str
    title: str
    area: str
    about: str
    plan: object
    fields: tuple = ()


class Context:
    """What a job can reach. Logins are only opened when a job needs them."""

    def __init__(self, root, state, settings, secrets, facts, poll=5):
        self.root, self.state, self.settings, self.secrets, self.facts, self.poll = root, state, settings, secrets, facts, poll
        self.code = Code(root, state, settings, secrets)
        self.remote = Remote(settings, state)

    def fresh(self, source):
        return collect.sources(self.settings, self.secrets)[source]()

    ha = property(lambda s: HomeAssistant(s.settings, s.secrets))
    npm = property(lambda s: NPM(s.settings, s.secrets))
    opnsense = property(lambda s: OPNsense(s.settings, s.secrets, "jobs"))
    proxmox = property(lambda s: Proxmox(s.settings, s.secrets))

    def wait(self, what, check, minutes):
        end, last = time.monotonic() + minutes * 60, ""
        while time.monotonic() < end:
            try:
                got = check()
                if got:
                    return got
            except (ApiError, OSError) as e:
                last = f" ({e})"
            time.sleep(self.poll)
        raise Stop(f"{what} did not happen within {minutes} minutes{last}")


def clean(job, values, ctx):
    out = {}
    for f in job.fields:
        v = str(values.get(f.name) or "").strip()
        if not v and f.optional:
            out[f.name] = ""
            continue
        if f.kind == "select":
            if v not in [c[0] for c in f.choices(ctx)]:
                raise Stop(f"{f.label}: pick one from the list")
        elif not re.fullmatch(f.pattern, v):
            raise Stop(f"{f.label}: " + (f.hint or "that doesn't look right"))
        out[f.name] = v
    return out


# ---- Home Assistant -------------------------------------------------------------------------------------------------

def bridge_states(ha):
    return {e["title"]: e["state"] for e in ha.get("/api/config/config_entries/entry?domain=homekit")}


def ha_ready(ctx, before):
    """Home Assistant is running and every HomeKit entry that was there is loaded."""
    def check():
        ha = ctx.ha
        now = bridge_states(ha)
        return ha.get("/api/config")["state"] == "RUNNING" and set(before) <= set(now) and all(now[t] == "loaded" for t in before)
    ctx.wait("Home Assistant coming back with its HomeKit bridges", check, 20)
    return f"running, {len(before)} HomeKit entries loaded"


def check_pins(ctx):
    out = ctx.remote.run("homekit", "pin").strip()
    if "would pin" in out:
        raise Stop("some accessories are not pinned. Run 'Name and pin Meross devices'. " + out.splitlines()[0][:200])
    return out.splitlines()[0][:200] if out else None


def update_ha(ctx, v):
    h = ctx.settings["home_assistant"]
    if not h["restore_tested"]:
        raise Stop("No Home Assistant restore has been tested yet, so there would be no proven way back. Test one, then use 'I tested an HA restore'")
    ha, entity = ctx.ha, h["update"]
    s = ha.get(f"/api/states/{entity}")
    if s["state"] != "on":
        raise Stop(f"Home Assistant {s['attributes'].get('installed_version')} is already up to date")
    old, new = s["attributes"]["installed_version"], s["attributes"]["latest_version"]
    before = bridge_states(ha)

    def backup():
        last = lambda: ctx.ha.ws({"type": "backup/info"})[0]["last_completed_automatic_backup"]
        was = last()
        ctx.ha.service("backup/create_automatic", {}, timeout=1800)
        return "finished " + ctx.wait("The backup finishing", lambda: last() != was and last(), 30)[:16].replace("T", " ")

    def install():
        try:
            ctx.ha.service("update/install", {"entity_id": entity, "version": new}, timeout=1800)
        except ApiError as e:
            if getattr(e, "code", None) and e.code < 500:
                raise  # a real refusal; a dropped connection is Home Assistant restarting
        ctx.wait(f"Home Assistant reporting version {new}",
                 lambda: ctx.ha.get(f"/api/states/{entity}")["attributes"].get("installed_version") == new, 40)

    return Plan([f"Update Home Assistant from {old} to {new}", "Make a full automatic backup first",
                 f"Wait for it to restart, then check {len(before)} HomeKit entries and the accessory pins"],
                [Step("Make a backup", backup), Step(f"Install {new}", install), Step("Check HomeKit came back", lambda: ha_ready(ctx, before)),
                 Step("Check accessory pins", lambda: check_pins(ctx))],
                warning="Home Assistant and Apple Home will be down for several minutes. There is no automatic undo: going back means restoring the backup. "
                        "Read the release notes for breaking changes first.")


def restore_tested(ctx, v):
    old = json.loads((ctx.root / "config/settings.json").read_text())
    new = json.loads(json.dumps(old))
    new["home_assistant"]["restore_tested"] = v["date"]

    def save(data):
        ctx.code.write("config/settings.json", data)
    return Plan([f"Record that a Home Assistant restore was tested on {v['date']}", "This unlocks 'Update Home Assistant'"],
                [Step("Save the date", lambda: save(new), lambda: save(old))])


def describe(ctx, v):
    """The things no system can report: what this page is called, and what is in front of the firewall."""
    old = ctx.code.read("config/settings.json")
    new = {**old, "title": v["title"], "network": {**old.get("network", {}), **{k: v[k] for k in ("provider", "modem", "modem_mode")}}}
    if new == old:
        raise Stop("Nothing is different")
    return Plan([f"Call this page {v['title']}", f"Internet: {v['provider'] or 'not named'}", f"Modem: {v['modem'] or 'not shown'}" + (f", {netmap.MODES[v['modem_mode']].lower()}" if v["modem"] else "")],
                [Step("Save it", lambda: ctx.code.write("config/settings.json", new), lambda: ctx.code.write("config/settings.json", old))],
                after="Reload the page to see it.")


def fix_no_response(ctx, v):
    before = bridge_states(ctx.ha)
    if not before:
        raise Stop("Home Assistant has no HomeKit bridges")

    def save():
        folder = ctx.state / "ha-logs"
        folder.mkdir(mode=0o700, exist_ok=True)
        log, ha = None, ctx.ha
        for path in ("/api/hassio/core/logs", "/api/error_log"):
            try:
                log = ha.get(path, raw=True)
                break
            except ApiError:
                pass
        name = folder / (datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S") + ".log")
        name.write_bytes(json.dumps(bridge_states(ha)).encode() + b"\n" + (log or b"The log could not be read.\n"))
        name.chmod(0o600)
        for old in sorted(folder.glob("*.log"))[:-10]:
            old.unlink()
        return f"saved to {name}" if log else "saved the bridge state, but the log could not be read"

    def restart():
        ctx.ha.service("homeassistant/check_config", {})
        try:
            ctx.ha.service("homeassistant/restart", {})
        except ApiError as e:
            if getattr(e, "code", None) and e.code < 500:
                raise

        def down():
            try:
                return ctx.ha.get("/api/config")["state"] != "RUNNING"
            except ApiError:
                return True
        ctx.wait("Home Assistant starting to restart", down, 5)

    return Plan([f"Save the state of {len(before)} HomeKit entries and the log", "Restart Home Assistant (never Reload, which is what broke it on 20 December)",
                 "Check HomeKit and the accessory pins came back"],
                [Step("Save the state and log", save), Step("Restart Home Assistant", restart), Step("Check HomeKit came back", lambda: ha_ready(ctx, before)),
                 Step("Check accessory pins", lambda: check_pins(ctx))],
                warning="First check whether accessories paired straight to Apple Home fail too. If they do, restart the home hub instead. "
                        "Home Assistant will be down for a few minutes.")


def tv_choices(ctx):
    return [(t, t.split(".", 1)[1].replace("_", " ").title()) for t in ctx.settings["home_assistant"]["tvs"]]


def fix_tv(ctx, v):
    s = ctx.ha.get(f"/api/states/{v['tv']}")
    if s["state"] in ("off", "standby", "unavailable", "unknown"):
        raise Stop(f"The TV is {s['state']}. Turn it on first, or it will come back with no inputs again")
    inputs = s["attributes"].get("source_list") or []
    if not inputs:
        raise Stop("Home Assistant has no inputs for this TV, so rebuilding it would not help. Check the TV's own entity")
    return Plan([f"Rebuild the Apple Home accessory for {s['attributes'].get('friendly_name', v['tv'])}", "Inputs it should show: " + ", ".join(inputs)],
                [Step("Rebuild the accessory", lambda: ctx.ha.service("homekit/reset_accessory", {"entity_id": v["tv"]}) and None)],
                after="Give Apple Home a minute, then check the TV's inputs.")


def dashboard_choices(ctx):
    return [(p.stem, p.stem) for p in sorted((ctx.root / "dashboards").glob("*.yaml"))]


def publish_dashboard(ctx, v):
    url = v["dashboard"]
    try:
        new = yaml.safe_load((ctx.root / "dashboards" / f"{url}.yaml").read_text())
        new = json.loads(json.dumps(new, default=str))
    except yaml.YAMLError as e:
        raise Stop(f"dashboards/{url}.yaml has a mistake: {e}") from None
    if not isinstance(new, dict) or not ("views" in new or "strategy" in new):
        raise Stop(f"dashboards/{url}.yaml has no views, so it isn't a dashboard")
    old = ctx.ha.ws({"type": "lovelace/config", "url_path": url, "force": True})[0]
    if old == new:
        raise Stop("Home Assistant already has this version")
    dump = lambda d: yaml.safe_dump(d, sort_keys=False, allow_unicode=True).splitlines()
    diff = list(difflib.unified_diff(dump(old), dump(new), "in Home Assistant", "in git", lineterm="", n=2))
    save = lambda c: ctx.ha.ws({"type": "lovelace/config/save", "url_path": url, "config": c}) and None

    def check():
        if ctx.ha.ws({"type": "lovelace/config", "url_path": url, "force": True})[0] != new:
            raise Stop("Home Assistant saved something different")
    added = sum(d.startswith("+") for d in diff[2:])
    return Plan([f"Replace the '{url}' dashboard with dashboards/{url}.yaml", f"{added} lines added, {sum(d.startswith('-') for d in diff[2:])} removed"],
                [Step("Send it to Home Assistant", lambda: save(new), lambda: save(old)), Step("Read it back", check)], detail="\n".join(diff),
                after="Check it as the kid's Home Assistant user, not your own.")


# ---- Devices --------------------------------------------------------------------------------------------------------

def norm_mac(mac):
    return mac.lower().replace("-", ":")


def device_label(v):
    return f"{v['area']} | {v['device']}"


def names_step(ctx, mac, label, dns=""):
    """dns: a hand-picked DNS name to keep, written after the ';' in names.ini."""
    old = {}

    def do():
        old["line"] = ctx.remote.run("dns", f"name-get {mac}").strip()
        ctx.remote.run("dns", "name-set", f"{mac} = {label}" + (f" ; {dns}" if dns else "") + "\n")

    def undo():
        if "line" in old:
            ctx.remote.run("dns", "name-set" if old["line"] else f"name-remove {mac}", old["line"] + "\n" if old["line"] else "")
    return Step("Set its name in DNS and Omada", do, undo)


def add_device(ctx, v):
    mac, label, net = norm_mac(v["mac"]), device_label(v), ctx.fresh("opnsense")
    iot = ctx.settings["vlans"]["iot"]
    lines, steps, detail, tf = [f"Add {label} ({mac}) to the IoT network"], [], "", None
    if v["wifi"] == "main":
        r = net["radius"]
        if any(u["mac"].lower() == mac for u in r["users"]):
            raise Stop("RADIUS already lists this MAC address")
        if not r["password_is_mac"]:
            raise Stop("The existing RADIUS users don't all use their MAC as the password, so the right password for a new one isn't clear")
        user = {"enabled": "1", "username": mac, "password": mac, "description": f"{v['area']} {v['device']}", "vlan": str(iot)}

        def find():
            rows = ctx.opnsense.call("freeradius/user/searchUser", {"current": 1, "rowCount": 5000, "searchPhrase": mac})["rows"]
            return [x["uuid"] for x in rows if x["username"].lower() == mac]

        def add():
            ctx.opnsense.save("freeradius/user/addUser", {"user": user})
            ctx.opnsense.call("freeradius/service/reconfigure", {})
            ctx.wait("RADIUS starting again", lambda: ctx.opnsense.call("freeradius/service/status")["status"] == "running", 2)

        def remove():
            for uuid in find():
                ctx.opnsense.save(f"freeradius/user/delUser/{uuid}", {})
            ctx.opnsense.call("freeradius/service/reconfigure", {})
        lines.append(f"RADIUS puts it on VLAN {iot} (HomeWiFi)")
        steps.append(Step("Add it to RADIUS", add, remove))
    else:
        lines.append(f"It joins {ctx.settings['wifi']['iot']}, which is always VLAN {iot}, so RADIUS is not changed")
    if v["address"]:
        ip = ipaddress.ip_address(v["address"])
        subnet = next((k for k, s in net["subnets"].items() if ip in ipaddress.ip_network(s) and ip.packed[2] == iot), None)
        if not subnet:
            raise Stop(f"{ip} is not in the IoT network")
        taken = [r for r in net["reservations"] if r["address"] == str(ip) or r["mac"] == mac]
        if taken:
            raise Stop(f"{taken[0]['address']} is already reserved for {taken[0]['name'] or taken[0]['mac']}")
        rows = {**ctx.code.read("opnsense/reservations.json"), mac: {"address": str(ip), "name": label.replace(" | ", " "), "subnet": subnet}}
        tf = ctx.code.plan("opnsense", {"opnsense/reservations.json": rows}, {f'opnsense_kea_dhcpv4_reservation.device["{mac}"]': "create"})
        lines.append(f"Reserve {ip} for it")
        detail = tf.text
        steps.append(Step("Reserve its address", tf.apply, tf.undo))
    lines.append(f"Name it '{label}' in DNS and Omada")
    steps.append(names_step(ctx, mac, label))
    return Plan(lines, steps, detail=detail, discard=tf and tf.discard, after="Turn the device off and on so it joins with the new settings."
                + (" RADIUS restarts briefly; devices already connected stay on." if v["wifi"] == "main" else ""))


def add_meross(ctx, v):
    mac, label = norm_mac(v["mac"]), device_label(v)
    last4 = mac.replace(":", "")[-4:]
    code = re.sub(r"\D", "", v["code"])
    return Plan([f"Add {label} ({mac}) to DNS and Omada", f"Save its setup code in the vault as {last4}. The code goes only to the vault"],
                [names_step(ctx, mac, label), Step("Save it in the vault", lambda: ctx.remote.run("homekit", f"add {last4}", f"{code}\n{label}\n") and None)],
                after="Now factory-reset the device and wait for it to pair. Then add it to the HomeKit Bridge entity list in Home Assistant, "
                      "and run 'Name and pin Meross devices' here. That bridge list is the one part this page can't edit.")


def pin_meross(ctx, v):
    out = ctx.remote.run("homekit", "check", timeout=600)
    return Plan(["Name unsaved Meross devices, link them to Meross LAN and pin their Apple Home accessories"],
                [Step("Sync and pin", lambda: ctx.remote.run("homekit", "sync", timeout=900).strip()[-300:])], detail=out,
                warning="If something needs pinning, bridged accessories show No Response for a few seconds.")


def rename_device(ctx, v):
    mac, label = norm_mac(v["mac"]), device_label(v)
    line = ctx.remote.run("dns", f"name-get {mac}").strip()
    if not line:
        raise Stop("That MAC address isn't in names.ini. Use 'Add a device to IoT' first")
    was, _, dns = (x.strip() for x in line.split("=", 1)[1].partition(";"))
    devices = ctx.ha.ws({"type": "config/device_registry/list"})[0]
    found = [d for d in devices if any(norm_mac(str(c[1])) == mac for c in d["connections"] if c[0] == "mac")]
    try:
        vault = re.search(rf"^{mac.replace(':', '')[-4:]}:", ctx.remote.run("homekit", "check", timeout=600), re.M)
    except ApiError as e:
        raise Stop(f"Couldn't check whether it is a Meross device: {e}") from None
    lines, steps = [f"Rename '{was}' to '{label}' in Omada" + (f". Its DNS name stays {dns}" if dns else " and DNS")], [names_step(ctx, mac, label, dns)]
    if vault:
        lines.append("Rename it in the vault and Home Assistant, then save how it looks")
        last4 = mac.replace(":", "")[-4:]
        steps.append(Step("Rename it in Home Assistant", lambda: ctx.remote.run("homekit", f"name {last4}", label + "\n") and None,
                          lambda: ctx.remote.run("homekit", f"name {last4}", was + "\n")))
        steps.append(Step("Save how it looks now", lambda: ctx.remote.run("homekit", "learn", timeout=600) and None))
    elif found:
        name = lambda n: [ctx.ha.ws({"type": "config/device_registry/update", "device_id": d["id"], "name_by_user": n(d)}) for d in found] and None
        lines.append(f"Rename {len(found)} Home Assistant device" + "s" * (len(found) > 1))
        steps.append(Step("Rename it in Home Assistant", lambda: name(lambda d: v["device"]), lambda: name(lambda d: d["name_by_user"])))
    else:
        lines.append("Home Assistant doesn't know this MAC, so rename it there yourself if it's there")
    return Plan(lines, steps, after=("" if dns else "Its DNS name changes with it, so check anything that uses the old name. ") + "Apple Home keeps its own name.")


# ---- Websites -------------------------------------------------------------------------------------------------------

def load_site(ctx, name):
    """Open the site through NPM the way a browser would, checking its certificate."""
    host, port = ctx.settings["npm"]["https"].rsplit(":", 1)
    try:
        with socket.create_connection((host, int(port)), 10) as raw, ssl.create_default_context().wrap_socket(raw, server_hostname=name) as s:
            s.settimeout(20)
            s.sendall(f"GET / HTTP/1.1\r\nHost: {name}\r\nConnection: close\r\nUser-Agent: lab\r\n\r\n".encode())
            code = int(s.recv(200).split()[1])
    except (OSError, IndexError, ValueError) as e:
        hint = f". {RESTART}" if isinstance(e, ssl.SSLError) else ""
        raise ApiError(f"{name} did not load: {e}{hint}") from None
    if code >= 500 or code == 403:
        raise ApiError(f"{name} answered {code}: " + ("NPM's access list refused it" if code == 403 else "NPM can't reach the service behind it"))
    return f"loaded with a valid certificate (answer {code})"


def tiles(ctx, sites):
    data = "".join(f"{json.dumps(n)}\t{json.dumps(s['title'])}\t{json.dumps(s['description'])}\n" for n, s in sorted(sites.items()))
    ctx.remote.run("homepage", f"tiles {ctx.settings['domain']}", data)


def wild_id(ctx, npm):
    certs = [c for c in npm.call("GET", "certificates") if f"*.{ctx.settings['domain']}" in c["domain_names"]]
    if not certs:
        raise Stop(f"NPM has no certificate for *.{ctx.settings['domain']} yet. Create it once in NPM (see the README)")
    return max(certs, key=lambda c: str(c["expires_on"]))["id"]


def publish_site(ctx, v):
    name, npm, domain = v["name"], ctx.npm, ctx.settings["domain"]
    full = f"{name}.{domain}"
    if any(full in h["domain_names"] for h in npm.call("GET", "proxy-hosts")):
        raise Stop(f"NPM already has {full}")
    if any(h["name"] == full for h in ctx.fresh("opnsense")["dns_names"]):
        raise Stop(f"OPNsense already has a DNS name for {full}")
    lists = [a["id"] for a in npm.call("GET", "access-lists") if a["name"] == ctx.settings["npm"]["access_list"]]
    if len(lists) != 1:
        raise Stop(f"NPM has no access list named {ctx.settings['npm']['access_list']}")
    cert, scheme, host, port = wild_id(ctx, npm), v["scheme"], v["host"], int(v["port"])
    if not 0 < port < 65536:
        raise Stop("Port: use a number from 1 to 65535")
    try:
        socket.create_connection((host, port), 5).close()
        warning = ""
    except OSError:
        warning = f"Nothing answers at {host}:{port} from here right now. The last step will fail unless it is running."
    old = ctx.code.read("opnsense/sites.json")
    new = {**old, name: {"title": v["title"], "description": v["title"]}}
    tf = ctx.code.plan("opnsense", {"opnsense/sites.json": new}, {f'opnsense_unbound_host_override.site["{name}"]': "create"})
    made = {}

    def add():
        made["id"] = ctx.npm.call("POST", "proxy-hosts", {
            "domain_names": [full], "forward_scheme": scheme, "forward_host": host, "forward_port": port, "certificate_id": cert,
            "ssl_forced": True, "http2_support": True, "block_exploits": True, "allow_websocket_upgrade": True, "access_list_id": lists[0],
            "hsts_enabled": False, "hsts_subdomains": False, "caching_enabled": False, "advanced_config": "", "locations": [], "meta": {}})["id"]

    def remove():
        ids = [made["id"]] if "id" in made else [h["id"] for h in ctx.npm.call("GET", "proxy-hosts") if h["domain_names"] == [full]]
        for i in ids:
            ctx.npm.call("DELETE", f"proxy-hosts/{i}")
    return Plan([f"Publish https://{full}, going to {scheme}://{host}:{port}", f"DNS: {full} → {ctx.settings['npm']['address']} (NPM)",
                 f"NPM: wildcard certificate, HTTPS only, '{ctx.settings['npm']['access_list']}' access list", f"Homepage: a tile named {v['title']}"],
                [Step("Add the DNS name", tf.apply, tf.undo), Step("Add the site to NPM", add, remove),
                 Step("Add the Homepage tile", lambda: tiles(ctx, new), lambda: tiles(ctx, old)),
                 Step("Load it over HTTPS", lambda: ctx.wait("The site loading", lambda: load_site(ctx, full), 1))],
                detail=tf.text, warning=warning, discard=tf.discard)


def our_sites(ctx):
    """Every site published from here, except this page: removing it would cut off the way back."""
    names = {n: f"{n}.{ctx.settings['domain']}" for n in sorted(ctx.code.read("opnsense/sites.json"))}
    return [(n, full) for n, full in names.items() if full != ctx.settings["page"]["host"]]


def remove_site(ctx, v):
    name, full = v["name"], f"{v['name']}.{ctx.settings['domain']}"
    hosts = [h for h in ctx.npm.call("GET", "proxy-hosts") if full in h["domain_names"]]
    if any(h["domain_names"] != [full] for h in hosts):
        raise Stop("NPM serves other names from the same entry. Remove it there")
    old = ctx.code.read("opnsense/sites.json")
    new = {k: s for k, s in old.items() if k != name}
    tf = ctx.code.plan("opnsense", {"opnsense/sites.json": new}, {f'opnsense_unbound_host_override.site["{name}"]': "delete"})
    keep = ("domain_names", "forward_scheme", "forward_host", "forward_port", "certificate_id", "ssl_forced", "http2_support", "block_exploits",
            "allow_websocket_upgrade", "access_list_id", "hsts_enabled", "hsts_subdomains", "caching_enabled", "advanced_config")
    gone = []

    def remove():
        for h in hosts:
            ctx.npm.call("DELETE", f"proxy-hosts/{h['id']}")
            gone.append(h)

    def restore():
        while gone:
            h = gone[-1]
            ctx.npm.call("POST", "proxy-hosts", {**{k: h[k] for k in keep}, "locations": h.get("locations") or [], "meta": {}})
            gone.pop()
    return Plan([f"Stop publishing https://{full}", "Remove its Homepage tile, NPM entry and DNS name. The service itself keeps running"],
                [Step("Remove the Homepage tile", lambda: tiles(ctx, new), lambda: tiles(ctx, old)), Step("Remove it from NPM", remove, restore),
                 Step("Remove the DNS name", tf.apply, tf.undo)], detail=tf.text, discard=tf.discard)


def old_cert_sites(ctx):
    n = ctx.facts.get("npm") or {}
    wild = {int(k) for k, c in n.get("certificates", {}).items() if f"*.{ctx.settings['domain']}" in c["domains"]}
    return [(s["names"][0], s["names"][0]) for s in n.get("sites", []) if s["enabled"] and s["certificate_id"] not in wild]


def use_wildcard(ctx, v):
    npm = ctx.npm
    host = next((h for h in npm.call("GET", "proxy-hosts") if v["site"] in h["domain_names"]), None)
    if not host:
        raise Stop("NPM no longer has that site")
    if any(not re.fullmatch(SITE + re.escape("." + ctx.settings["domain"]), d) for d in host["domain_names"]):
        raise Stop("The wildcard doesn't cover every name this site uses")
    cert, old = wild_id(ctx, npm), host["certificate_id"]
    put = lambda c: ctx.npm.call("PUT", f"proxy-hosts/{host['id']}", {"certificate_id": c}) and None
    return Plan([f"Switch {v['site']} to the wildcard certificate, then load it", "Its old certificate stays in NPM, so this can be undone"],
                [Step("Switch the certificate", lambda: put(cert), lambda: put(old)),
                 Step("Load it over HTTPS", lambda: ctx.wait("The site loading", lambda: load_site(ctx, v["site"]), 1))])


# ---- DNS ------------------------------------------------------------------------------------------------------------

def allow_plan(ctx, new, wants="update"):
    policies = ctx.code.read("opnsense/blocklists.json")
    if not policies:
        raise Stop("The blocklists aren't managed here yet. Run 'lab import-blocklists' once (see the README)")
    return ctx.code.plan("opnsense", {"opnsense/allowed.json": new}, {f'opnsense_unbound_dnsbl.policy["{u}"]': wants for u in policies})


def unblock(ctx, v):
    domain = v["domain"].lower()
    answer = (ctx.opnsense.call("unbound/diagnostics/test_blocklist", {"domain": domain, "src": ""}) or [{}])[0]
    if answer.get("action") not in ("Block", "Pass"):
        raise Stop("OPNsense could not test that name")
    if answer["action"] == "Pass":
        raise Stop(f"No list blocks {domain}. The site may load something from another name that is blocked")
    which = answer.get("bl") or "a list"
    old = ctx.code.read("opnsense/allowed.json")
    if domain in old and old[domain]["until"] is None:
        raise Stop(f"{domain} is already allowed")
    hour = v["how_long"] == "hour"
    until = (int(time.time()) + 3600) if hour else None
    new = {**old, domain: {"until": until}}
    tf = allow_plan(ctx, new) if domain not in old else None

    def do():
        if tf:
            tf.apply()
        # The hour starts when the change is made, not when it was previewed.
        ctx.code.write("opnsense/allowed.json", {**new, domain: {"until": int(time.time()) + 3600 if hour else None}})
    return Plan([f"{domain} is blocked by {which}",
                 "Allow it " + ("for one hour, then block it again automatically" if hour else "for good")],
                [Step("Allow it", do, tf.undo if tf else lambda: ctx.code.write("opnsense/allowed.json", old))],
                detail=tf.text if tf else "", discard=tf and tf.discard, after="If it still doesn't load, wait a minute or restart the browser. Devices remember the old answer.")


def allowed_choices(ctx):
    return [(d, d + (" (for an hour)" if a["until"] else "")) for d, a in sorted(ctx.code.read("opnsense/allowed.json").items())]


def block_again(ctx, v):
    new = {k: a for k, a in ctx.code.read("opnsense/allowed.json").items() if k != v["domain"]}
    tf = allow_plan(ctx, new)
    return Plan([f"Stop allowing {v['domain']}, so the blocklists apply to it again"], [Step("Block it again", tf.apply, tf.undo)], detail=tf.text, discard=tf.discard)


KNOWN = {"sb": "Steven Black", "oisd1": "OISD Big", "oisd0": "OISD Ads", "hgz003": "HaGeZi Pro", "hgz011": "HaGeZi Threat Intelligence",
         "hgz012": "HaGeZi Threat Intelligence, medium", "hgz009": "HaGeZi Fake", "hgz010": "HaGeZi Pop-Up Ads"}


def list_choices(ctx):
    rows = ctx.code.read("opnsense/blocklists.json").values()
    return [(x, KNOWN.get(x, x)) for x in sorted({t for p in rows for t in p["type"]} | {u for p in rows for u in p["lists"]})]


def remove_list(ctx, v):
    x, old = v["list"], ctx.code.read("opnsense/blocklists.json")
    if x in ("hgz003", "hgz011"):
        raise Stop("HaGeZi Pro and Threat Intelligence are the two lists to keep")
    new = {u: {**p, "type": [t for t in p["type"] if t != x], "lists": [l for l in p["lists"] if l != x]} for u, p in old.items()}
    tf = ctx.code.plan("opnsense", {"opnsense/blocklists.json": new},
                       {f'opnsense_unbound_dnsbl.policy["{u}"]': "update" for u in old if old[u] != new[u]})
    return Plan([f"Stop using {KNOWN.get(x, x)}", "Your own blocked and allowed names stay"], [Step("Remove the list", tf.apply, tf.undo)], detail=tf.text,
                discard=tf.discard, after="Leave it a few days before removing another, so a change is easy to trace.")


def match_code(ctx, v):
    tf = ctx.code.plan("opnsense")
    if not tf.changes:
        tf.discard()
        raise Stop("OPNsense already matches the code")
    return Plan(["Make OPNsense match what is in git:"] + [f"{a} {k}" for k, a in tf.changes.items()],
                [Step("Apply", tf.apply)], detail=tf.text, discard=tf.discard, warning="Read the full plan. If the change in OPNsense was the one you wanted, "
                "cancel and put it in the code instead. This job has no undo.")


# ---- Containers -----------------------------------------------------------------------------------------------------

def container_choices(ctx):
    own = ctx.settings["proxmox"]["own_id"]
    return [(str(g["id"]), f"{g['id']} {g['name']}") for g in (ctx.facts.get("proxmox") or {}).get("guests", [])
            if g["kind"] == "LXC" and g["running"] and g["id"] != own]


def update_container(ctx, v):
    i = v["container"]
    name = dict(container_choices(ctx))[i]
    pending = ctx.remote.run("proxmox", f"pending {i}", timeout=600).strip()
    if not pending:
        raise Stop(f"{name} has no system updates waiting")
    health = ctx.settings["health"].get(i)

    def check():
        if health:
            host, port = health.rsplit(":", 1)
            ctx.wait(f"{health} answering", lambda: socket.create_connection((host, int(port)), 5).close() is None, 3)
            return f"{health} answers"
        if "running" not in ctx.remote.run("proxmox", f"status {i}"):
            raise Stop("the container is not running")
        return "running. No health address is set for it, so check its service yourself"
    n = len(pending.splitlines())
    return Plan([f"Install {n} system update{'s' * (n > 1)} in {name}", "Take a snapshot first, and restart the container afterwards",
                 "Delete the snapshot once it answers. If it doesn't, Undo rolls it back"],
                [Step("Take a snapshot", lambda: ctx.remote.run("proxmox", f"snapshot {i}", timeout=600) and None,
                      lambda: ctx.remote.run("proxmox", f"rollback {i}", timeout=1200)),
                 Step("Install the updates", lambda: ctx.remote.run("proxmox", f"upgrade {i}", timeout=3600) and None),
                 Step("Check it works", check), Step("Delete the snapshot", lambda: ctx.remote.run("proxmox", f"keep {i}", timeout=600) and None)],
                detail=pending, warning="This updates Debian packages only, not apps installed another way (Omada, NPM and Homepage update themselves "
                "with their own steps). The container is down for a minute. Undo also loses anything it saved since the snapshot.")


def in_pool(address, pools):
    """Whether the router may hand this address to any device. A pool is 10.0.10.100-10.0.10.200 or 10.0.10.128/25."""
    for p in pools:
        first, _, last = p.partition("-")
        if ipaddress.ip_address(first.strip()) <= address <= ipaddress.ip_address(last.strip()) if last else address in ipaddress.ip_network(p, strict=False):
            return True
    return False


def container_addresses(pve, guests):
    """Fixed addresses of all containers, so a stopped one keeps its address."""
    nets = [pve.get(f"/nodes/{g['node']}/lxc/{g['vmid']}/config").get("net0", "") for g in guests if g["type"] == "lxc"]
    return sorted(ipaddress.ip_address(m[1]) for n in nets if (m := re.search(r"\bip=([\d.]+)/", n)))


def create_container(ctx, v):
    s, pve, name = ctx.settings["proxmox"], ctx.proxmox, v["name"]
    guests = pve.get("/cluster/resources?type=vm")
    if any(g.get("name") == name for g in guests):
        raise Stop(f"Proxmox already has a guest named {name}")
    nodes = pve.get("/nodes")
    node = s["node"] or (nodes[0]["node"] if len(nodes) == 1 else "")
    if not node:
        raise Stop("There is more than one Proxmox host. Set proxmox.node in config/settings.json")
    docker = v["install"] == "docker"
    memory, cores, disk = int(v["memory"]), int(v["cores"]), int(v["disk"])
    m = pve.get(f"/nodes/{node}/status")["memory"]
    after = 100 * (m["used"] + memory * 2**20) / m["total"]
    if after > s["max_memory_percent"]:
        raise Stop(f"This would take the host to about {after:.0f}% of its memory. The limit is {s['max_memory_percent']}%")
    net = ctx.fresh("opnsense")
    lan = ipaddress.ip_network(ctx.settings["npm"]["address"] + "/24", strict=False)
    if str(lan) not in net["subnets"].values():
        raise Stop(f"OPNsense has no DHCP network for {lan}, the main network")
    others = container_addresses(pve, guests)

    def taken(a):
        if a == lan[1] or a in others:
            return f"{a} belongs to something else"
        if any(r["address"] == str(a) for r in net["reservations"]) or any(h["address"] == str(a) for h in net["dns_names"]):
            return f"{a} is already reserved or has a name"
        if in_pool(a, net["pools"]):
            return f"{a} is one the router hands out to other devices"
        return f"Something already answers at {a}" if ctx.remote.run("proxmox", f"in-use {a}").strip() == "yes" else ""
    if v["address"]:
        address = ipaddress.ip_address(v["address"])
        if address not in lan:
            raise Stop(f"Use an address in {lan}, the main network")
        if why := taken(address):
            raise Stop(why)
    else:  # the first free one after the other containers
        start = max([a for a in others if a in lan], default=lan[9])
        address = next((a for a in lan.hosts() if a > start and not taken(a)), None)
        if not address:
            raise Stop(f"No free address was found after {start}. Type one")
    templates = [t["volid"] for t in pve.get(f"/nodes/{node}/storage/{s['template_storage']}/content?content=vztmpl")
                 if re.search(r"debian-13-standard.*amd64", t["volid"])]
    if not templates:
        raise Stop("Proxmox has no Debian 13 template downloaded")
    number = next(i for i in range(208, 1000) if i not in {g["vmid"] for g in guests})
    row = {"id": number, "node": node, "address": f"{address}/{lan.prefixlen}", "gateway": str(lan[1]), "cores": cores, "memory_mb": memory, "disk_gb": disk,
           "template": sorted(templates)[-1], "storage": s["disk_storage"], "bridge": s["bridge"], "pool": s["pool"], "ssh_key": v["ssh_key"], "console": "shell"}
    new = {**ctx.code.read("proxmox/containers.json"), name: row}
    tf = ctx.code.plan("proxmox", {"proxmox/containers.json": new},
                       {f'module.container["{name}"].proxmox_virtual_environment_container.this': "create"})
    return Plan([f"Create LXC {number} '{name}' on {node}", f"{cores} core, {memory} MB memory, {disk} GB disk, Debian 13, at {address}",
                 "Install Debian's updates" + (", then Docker with Compose, and check that Docker can start a container" if docker else ""),
                 f"The host goes to about {after:.0f}% of its memory"],
                [Step("Create it", tf.apply, tf.undo),
                 Step("Set it up", lambda: ctx.remote.run("proxmox", f"setup-{v['install']} {number}", timeout=1800).strip()[-200:])], detail=tf.text, discard=tf.discard,
                after=f"Open its shell from Network → Proxmox. The address is {address}. When its app is running, 'Publish a website' gives it a name and a certificate.")


def last_key(ctx):
    return next((c["ssh_key"] for c in reversed(ctx.code.read("proxmox/containers.json").values()) if c["ssh_key"]), "")


def built(ctx):
    return [(n, n) for n in sorted(ctx.code.read("proxmox/containers.json"))]


def delete_container(ctx, v):
    if v["confirm"] != v["container"]:
        raise Stop("Type the container's name exactly to confirm")
    new = {k: c for k, c in ctx.code.read("proxmox/containers.json").items() if k != v["container"]}
    tf = ctx.code.plan("proxmox", {"proxmox/containers.json": new},
                       {f'module.container["{v["container"]}"].proxmox_virtual_environment_container.this': "delete"})
    return Plan([f"Delete the container {v['container']} and everything on its disk"], [Step("Delete it", tf.apply)], detail=tf.text, discard=tf.discard,
                warning="This can't be undone. Make a Proxmox backup first if anything on it matters.")


mac = Field("mac", "MAC address", MAC, hint="six pairs, like aa:bb:cc:dd:ee:ff")
area = Field("area", "Area", NAME, hint="letters and numbers, like Basement")
device = Field("device", "Device", NAME, hint="letters and numbers, like Office Lights")

JOBS = {j.id: j for j in [
    Job("update-ha", "Update Home Assistant", "Home Assistant", "Backs up, updates, then checks HomeKit came back.", update_ha),
    Job("restore-tested", "I tested an HA restore", "Home Assistant", "Unlocks the update job.", restore_tested,
        (Field("date", "Date tested", r"20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])", hint="like 2026-12-23"),)),
    Job("fix-no-response", "Fix No Response", "Home Assistant", "Saves the evidence, restarts Home Assistant, checks HomeKit.", fix_no_response),
    Job("fix-tv", "Fix a TV with no inputs", "Home Assistant", "Rebuilds the TV's Apple Home accessory.", fix_tv, (Field("tv", "TV", kind="select", choices=tv_choices),)),
    Job("publish-dashboard", "Publish a kid dashboard", "Home Assistant", "Sends the commented master from git.", publish_dashboard,
        (Field("dashboard", "Dashboard", kind="select", choices=dashboard_choices),)),
    Job("add-device", "Add a device to IoT", "Devices", "RADIUS, address, DNS name and Omada name.", add_device, (
        mac, area, device, Field("wifi", "Joins", kind="select", choices=lambda c: [("main", c.settings["wifi"]["main"] + " (needs RADIUS)"), ("iot", c.settings["wifi"]["iot"])]),
        Field("address", "Reserved address", r"\d{1,3}(\.\d{1,3}){3}", optional=True, hint="an address in the IoT network, or leave blank"))),
    Job("add-meross", "Add a Meross device", "Devices", "Names it and saves its setup code in the vault.", add_meross,
        (mac, area, device, Field("code", "HomeKit setup code", r"\d{3}-?\d{2}-?\d{3}", kind="password", hint="8 digits from its label"))),
    Job("pin-meross", "Name and pin Meross devices", "Devices", "Run after adding one to the HomeKit Bridge.", pin_meross),
    Job("rename-device", "Rename a device", "Devices", "Home Assistant, DNS and Omada together.", rename_device, (mac, area, device)),
    Job("publish-site", "Publish a website", "Websites", "DNS name, certificate, NPM and Homepage tile.", publish_site, (
        Field("name", "Name", SITE, hint="lowercase letters, numbers and dashes, like photos"), Field("title", "Title", NAME, hint="shown on Homepage"),
        Field("scheme", "Service uses", kind="select", choices=lambda c: [("http", "http"), ("https", "https")]),
        Field("host", "Service address", HOSTNAME, hint="an IP address or name"), Field("port", "Port", r"\d{1,5}", hint="a number"))),
    Job("remove-site", "Remove a website", "Websites", "Only ones published from here.", remove_site, (Field("name", "Website", kind="select", choices=our_sites),)),
    Job("use-wildcard", "Switch a site to the wildcard", "Websites", "One site at a time, then checks it loads.", use_wildcard,
        (Field("site", "Site", kind="select", choices=old_cert_sites),)),
    Job("unblock", "Unblock a site", "DNS", "Shows which list blocks it, then allows it.", unblock, (
        Field("domain", "Site", DOMAIN, hint="a name like example.com, without https://"),
        Field("how_long", "Allow it", kind="select", choices=lambda c: [("hour", "For one hour"), ("good", "For good")]))),
    Job("block-again", "Stop allowing a site", "DNS", "Puts the blocklists back in charge of it.", block_again, (Field("domain", "Site", kind="select", choices=allowed_choices),)),
    Job("remove-list", "Remove a blocklist", "DNS", "For the lists HaGeZi already covers.", remove_list, (Field("list", "List", kind="select", choices=list_choices),)),
    Job("match-code", "Match OPNsense to the code", "DNS", "Puts back settings changed outside the code.", match_code),
    Job("describe", "Describe your network", "This page", "Its name, your provider and your modem.", describe, (
        Field("title", "Page name", NAME, default=lambda c: c.settings.get("title", ""), hint="letters and numbers, like Smith Family Homelab"),
        Field("provider", "Internet provider", NAME, optional=True, default=lambda c: c.settings.get("network", {}).get("provider", ""), hint="like Comcast"),
        Field("modem", "Modem", NAME, optional=True, default=lambda c: c.settings.get("network", {}).get("modem", ""), hint="make or model"),
        Field("modem_mode", "The modem is in", kind="select", choices=lambda c: list(netmap.MODES.items()), default=lambda c: c.settings.get("network", {}).get("modem_mode", "bridge")))),
    Job("update-container", "Update a container", "Containers", "Snapshot, update, check, clean up.", update_container, (Field("container", "Container", kind="select", choices=container_choices),)),
    Job("create-container", "Create a container", "Containers", "Picks an address, installs updates and Docker.", create_container, (
        Field("name", "Name", SITE, hint="lowercase letters, numbers and dashes"),
        Field("install", "Set it up with", kind="select", choices=lambda c: [("debian", "Debian, updated"), ("docker", "Debian and Docker")]),
        Field("address", "Address", r"((25[0-5]|2[0-4]\d|1?\d?\d)(\.(?!$)|$)){4}", optional=True, hint="blank picks the next free one on the main network"),
        Field("cores", "Cores", r"[1-4]", default="1", hint="1 to 4"), Field("memory", "Memory (MB)", r"(?!0)\d{3,5}", default="512", hint="like 512"),
        Field("disk", "Disk (GB)", r"(?!0)\d{1,3}", default="8", hint="like 8"),
        Field("ssh_key", "SSH public key", r"(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/=]+( [\w@.-]+)?", optional=True, default=last_key, hint="the .pub line, starting with ssh-. Blank means its shell only opens through Proxmox"))),
    Job("delete-container", "Delete a container", "Containers", "Only ones created from here.", delete_container, (
        Field("container", "Container", kind="select", choices=built), Field("confirm", "Type its name to confirm", SITE))),
]}
