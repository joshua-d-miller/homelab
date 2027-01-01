# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   jobs.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Every job the page can run. A job first makes a Plan (what will
#              happen); Apply then runs its steps in order.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, ipaddress, json, re, socket, ssl, time

import addons, adopt, boards, byhand, collect, containers, editor, firewall, house, lists
import modules, netmap, people, rebuild, tailnet, updates, upgrade, wifi
from clients import ApiError, HomeAssistant, NPM, Omada, OPNsense, Proxmox, Remote, Tailscale, tls
from code_tools import Code, reservation
from jobkit import Field, Job, Plan, Step, Stop, snapshot, together
from house import bridge_states, ha_ready, restart
from rules import RESTART

SITE = containers.SITE
HOSTNAME = r"(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
DOMAIN = r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"
MAC = r"([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}"
NAME = r"[A-Za-z0-9][A-Za-z0-9 '&()+.-]{0,38}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Context | ###
### ----------- ###
# What a job can reach. Logins are only opened when a job needs them.
class Context:

    def __init__(self, root, state, settings, secrets, facts, poll=5):
        self.root, self.state, self.settings, self.secrets, self.facts, self.poll = (
            root,
            state,
            settings,
            secrets,
            facts,
            poll,
        )
        self.code = Code(root, state, settings, secrets)
        self.remote = Remote(settings, state)

    def fresh(self, source):
        return collect.sources(self.settings, self.secrets)[source]()

    ha = property(lambda s: HomeAssistant(s.settings, s.secrets))
    npm = property(lambda s: NPM(s.settings, s.secrets))
    opnsense = property(lambda s: OPNsense(s.settings, s.secrets, "jobs"))
    omada = property(lambda s: Omada(s.settings, s.secrets, "jobs_"))
    proxmox = property(lambda s: Proxmox(s.settings, s.secrets))
    tailscale = property(lambda s: Tailscale(s.settings, s.secrets))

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

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | clean | ###
### --------- ###
# Checks what was filled in against the job's fields. Nothing else gets
# through to a job.
def clean(job, values, ctx):
    out = {}
    for f in job.fields:
        v = str(values.get(f.name) or "").strip()
        if not v and f.optional:
            out[f.name] = ""
            continue
        if f.choices:
            if v not in [c[0] for c in f.choices(ctx)]:
                raise Stop(f"{f.label}: pick one from the list")
        elif not re.fullmatch(f.pattern, v):
            raise Stop(f"{f.label}: " + (f.hint or "that doesn't look right"))
        out[f.name] = v
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# HOME ASSISTANT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------------- ###
### | check_pins | ###
### -------------- ###
# Stops when an accessory in Apple Home is not pinned, because an update
# could then make it look like a new one.
def check_pins(ctx):
    out = ctx.remote.run("homekit", "pin").strip()
    if "would pin" in out:
        raise Stop(
            "some accessories are not pinned. Run 'Name and pin Meross devices'. "
            + out.splitlines()[0][:200]
        )
    return out.splitlines()[0][:200] if out else None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | update_ha | ###
### ------------- ###
# Job: backs up Home Assistant and updates it, then checks that every bridge
# came back.
def update_ha(ctx, v):
    h = ctx.settings["home_assistant"]
    if not h["restore_tested"]:
        raise Stop(
            "No Home Assistant restore has been tested yet, so there would be no proven way "
            "back. Test one, then use 'I tested an HA restore'"
        )
    ha, entity = ctx.ha, h["update"]
    s = ha.get(f"/api/states/{entity}")
    if s["state"] != "on":
        raise Stop(
            f"Home Assistant {s['attributes'].get('installed_version')} is already up to date"
        )
    old, new = s["attributes"]["installed_version"], s["attributes"]["latest_version"]
    before = bridge_states(ha)

    def backup():
        last = lambda: ctx.ha.ws({"type": "backup/info"})[0]["last_completed_automatic_backup"]
        was = last()
        ctx.ha.service("backup/create_automatic", {}, timeout=1800)
        return "finished " + ctx.wait("The backup finishing", lambda: last() != was and last(), 30)[
            :16
        ].replace("T", " ")

    def install():
        try:
            ctx.ha.service("update/install", {"entity_id": entity, "version": new}, timeout=1800)
        except ApiError as e:
            if getattr(e, "code", None) and e.code < 500:
                raise  # a real refusal; a dropped connection is Home Assistant restarting
        ctx.wait(
            f"Home Assistant reporting version {new}",
            lambda: ctx.ha.get(f"/api/states/{entity}")["attributes"].get("installed_version")
            == new,
            40,
        )

    return Plan(
        [
            f"Update Home Assistant from {old} to {new}",
            "Make a full automatic backup first",
            f"Wait for it to restart, then check {len(before)} HomeKit entries and the accessory "
            "pins",
        ],
        [
            Step("Make a backup", backup),
            Step(f"Install {new}", install),
            Step("Check HomeKit came back", lambda: ha_ready(ctx, before)),
            Step("Check accessory pins", lambda: check_pins(ctx)),
        ],
        warning="Home Assistant and Apple Home will be down for several minutes. There is no "
        "automatic undo: going back means restoring the backup. "
        "Read the release notes for breaking changes first.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | restore_tested | ###
### ------------------ ###
# Job: notes the day a Home Assistant restore was tested. Updates wait for
# that.
def restore_tested(ctx, v):
    old = json.loads((ctx.root / "config/settings.json").read_text())
    new = json.loads(json.dumps(old))
    new["home_assistant"]["restore_tested"] = v["date"]

    def save(data):
        ctx.code.write("config/settings.json", data)

    return Plan(
        [
            f"Record that a Home Assistant restore was tested on {v['date']}",
            "This unlocks 'Update Home Assistant'",
        ],
        [Step("Save the date", lambda: save(new), lambda: save(old))],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | describe | ###
### ------------ ###
# The things no system can report: what is in front of the firewall.
def describe(ctx, v):
    old = ctx.code.read("config/settings.json")
    return save_settings(
        ctx,
        old,
        {
            **old,
            "network": {
                **old.get("network", {}),
                **{k: v[k] for k in ("provider", "modem", "modem_mode")},
            },
        },
        [
            f"Internet: {v['provider'] or 'not named'}",
            f"Modem: {v['modem'] or 'not shown'}"
            + (f", {netmap.MODES[v['modem_mode']].lower()}" if v["modem"] else ""),
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | save_settings | ###
### ----------------- ###
# The plan for a job that only changes config/settings.json.
def save_settings(ctx, old, new, lines, after="Reload the page to see it."):
    if new == old:
        raise Stop("Nothing is different")
    return Plan(
        lines,
        [
            Step(
                "Save it",
                lambda: ctx.code.write("config/settings.json", new),
                lambda: ctx.code.write("config/settings.json", old),
            )
        ],
        after=after,
    )

# What the Minecraft module works with. Only one of them can.
MINECRAFT_WITH = Field(
    "minecraft_with",
    "Works with",
    kind="select",
    choices=lambda c: [
        *((k, f"{m.name}: {m.about}") for k, m in modules.MODULES.items() if m.under),
        ("none", "Nothing: only whether the worlds run"),
    ],
    default=lambda c: next(
        (k for k, m in modules.MODULES.items() if m.under and modules.on(c.settings, k)), "none"
    ),
    under="minecraft",
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | set_up_page | ###
### --------------- ###
# What this page is called, and which modules are on.
def set_up_page(ctx, v):
    old = ctx.code.read("config/settings.json")
    want = {
        k: v["minecraft_with"] == k if m.under else v[k] == "on" for k, m in modules.MODULES.items()
    }
    new = {**old, "title": v["title"], "modules": want}
    want = {k: modules.on(new, k) for k in want}
    changed = [k for k in want if want[k] != modules.on(old, k)]
    if not changed and v["title"] == old.get("title"):
        raise Stop("Nothing is different")
    lines = [f"Call this page {v['title']}"] * (v["title"] != old.get("title")) + [
        f"Turn {'on' if want[k] else 'off'}: {modules.MODULES[k].name}" for k in changed
    ]
    more = any(want[k] and modules.MODULES[k].login != "-" for k in changed)
    return save_settings(
        ctx,
        old,
        new,
        lines,
        "Reload the page to see it."
        + (
            " For a module you turned on, run 'lab setup' in this page's container to enter its "
            "login, then press Check again on Home."
            if more
            else ""
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | phone_choices | ###
### ----------------- ###
# The phones that have the Home Assistant app.
def phone_choices(ctx):
    now = ctx.settings["home_assistant"]["notify"]
    found = {*(ctx.facts.get("home_assistant") or {}).get("phones", []), *([now] if now else [])}
    name = lambda p: p.removeprefix("mobile_app_").replace("_", " ").capitalize()
    return [("off", "Nobody"), *((p, name(p)) for p in sorted(found))]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | phone_alerts | ###
### ---------------- ###
# Job: picks the phone that gets alerts, and sends it a test first.
def phone_alerts(ctx, v):
    old, phone = ctx.code.read("config/settings.json"), v["phone"]
    who = dict(phone_choices(ctx))[phone]
    new = "" if phone == "off" else phone
    plan = save_settings(
        ctx,
        old,
        {**old, "home_assistant": {**old["home_assistant"], "notify": new}},
        [f"Send alerts to: {who}"],
        (
            "Check that the test arrived. An alert comes when something breaks, and again when "
            "it is fixed."
            if new
            else ""
        ),
    )
    if new:
        test = {"title": "Homelab", "message": "This is a test. Alerts will look like this."}
        plan.lines.insert(0, "Send it a test message")
        plan.steps.insert(
            0, Step("Send a test", lambda: ctx.ha.service(f"notify/{phone}", test) and None)
        )
    return plan

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | fix_no_response | ###
### ------------------- ###
# Job: for "No Response" in Apple Home. Saves the log, then restarts Home
# Assistant.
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
        name.write_bytes(
            json.dumps(bridge_states(ha)).encode()
            + b"\n"
            + (log or b"The log could not be read.\n")
        )
        name.chmod(0o600)
        for old in sorted(folder.glob("*.log"))[:-10]:
            old.unlink()
        return (
            f"saved to {name}" if log else "saved the bridge state, but the log could not be read"
        )

    return Plan(
        [
            f"Save the state of {len(before)} HomeKit entries and the log",
            "Restart Home Assistant (never Reload, which is what broke it on 20 December)",
            "Check HomeKit and the accessory pins came back",
        ],
        [
            Step("Save the state and log", save),
            Step("Restart Home Assistant", lambda: restart(ctx)),
            Step("Check HomeKit came back", lambda: ha_ready(ctx, before)),
            Step("Check accessory pins", lambda: check_pins(ctx)),
        ],
        warning="First check whether accessories paired straight to Apple Home fail too. If "
        "they do, restart the home hub instead. "
        "Home Assistant will be down for a few minutes.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | tv_choices | ###
### -------------- ###
# The TVs to pick from.
def tv_choices(ctx):
    return [
        (t, t.split(".", 1)[1].replace("_", " ").title())
        for t in ctx.settings["home_assistant"]["tvs"]
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | fix_tv | ###
### ---------- ###
# Job: brings back the inputs of a TV in Apple Home.
def fix_tv(ctx, v):
    s = ctx.ha.get(f"/api/states/{v['tv']}")
    if s["state"] in ("off", "standby", "unavailable", "unknown"):
        raise Stop(
            f"The TV is {s['state']}. Turn it on first, or it will come back with no inputs again"
        )
    inputs = s["attributes"].get("source_list") or []
    if not inputs:
        raise Stop(
            "Home Assistant has no inputs for this TV, so rebuilding it would not help. Check "
            "the TV's own entity"
        )
    return Plan(
        [
            f"Rebuild the Apple Home accessory for {s['attributes'].get('friendly_name', v['tv'])}",
            "Inputs it should show: " + ", ".join(inputs),
        ],
        [
            Step(
                "Rebuild the accessory",
                lambda: ctx.ha.service("homekit/reset_accessory", {"entity_id": v["tv"]}) and None,
            )
        ],
        after="Give Apple Home a minute, then check the TV's inputs.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# DEVICES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------ ###
### | norm_mac | ###
### ------------ ###
# A MAC address in lowercase, with colons.
def norm_mac(mac):
    return mac.lower().replace("-", ":")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | device_label | ###
### ---------------- ###
# The name of a device the way names.ini writes it: "Area | Device".
def device_label(v):
    return f"{v['area']} | {v['device']}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | names_step | ###
### -------------- ###
# dns: a hand-picked DNS name to keep, written after the ';' in names.ini.
def names_step(ctx, mac, label, dns=""):
    old = {}

    def do():
        old["line"] = ctx.remote.run("dns", f"name-get {mac}").strip()
        ctx.remote.run("dns", "name-set", f"{mac} = {label}" + (f" ; {dns}" if dns else "") + "\n")

    def undo():
        if "line" in old:
            ctx.remote.run(
                "dns",
                "name-set" if old["line"] else f"name-remove {mac}",
                old["line"] + "\n" if old["line"] else "",
            )

    return Step("Set its name in DNS and Omada", do, undo)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | add_device | ###
### -------------- ###
# Job: gives a device its VLAN, address and name.
def add_device(ctx, v):
    mac, label, net = norm_mac(v["mac"]), device_label(v), ctx.fresh("opnsense")
    iot = ctx.settings["vlans"]["iot"]
    lines, steps, detail, tf = [f"Add {label} ({mac}) to the IoT network"], [], "", None
    if v["wifi"] == "main":
        r = net["radius"]
        if any(u["mac"].lower() == mac for u in r["users"]):
            raise Stop("RADIUS already lists this MAC address")
        if not r["password_is_mac"]:
            raise Stop(
                "The existing RADIUS users don't all use their MAC as the password, so the "
                "right password for a new one isn't clear"
            )
        user = {
            "enabled": "1",
            "username": mac,
            "password": mac,
            "description": f"{v['area']} {v['device']}",
            "vlan": str(iot),
        }

        def find():
            rows = ctx.opnsense.call(
                "freeradius/user/searchUser", {"current": 1, "rowCount": 5000, "searchPhrase": mac}
            )["rows"]
            return [x["uuid"] for x in rows if x["username"].lower() == mac]

        def add():
            ctx.opnsense.save("freeradius/user/addUser", {"user": user})
            ctx.opnsense.call("freeradius/service/reconfigure", {})
            ctx.wait(
                "RADIUS starting again",
                lambda: ctx.opnsense.call("freeradius/service/status")["status"] == "running",
                2,
            )

        def remove():
            for uuid in find():
                ctx.opnsense.save(f"freeradius/user/delUser/{uuid}", {})
            ctx.opnsense.call("freeradius/service/reconfigure", {})

        lines.append(f"RADIUS puts it on VLAN {iot} ({ctx.settings['wifi']['main']})")
        steps.append(Step("Add it to RADIUS", add, remove))
    else:
        lines.append(
            f"It joins {ctx.settings['wifi']['iot']}, which is always VLAN {iot}, so RADIUS is "
            "not changed"
        )
    if v["address"]:
        ip = ipaddress.ip_address(v["address"])
        subnet = next(
            (
                k
                for k, s in net["subnets"].items()
                if ip in ipaddress.ip_network(s) and ip.packed[2] == iot
            ),
            None,
        )
        if not subnet:
            raise Stop(f"{ip} is not in the IoT network")
        tf = reservation(ctx, net, mac, str(ip), label.replace(" | ", " "), subnet)
        lines.append(f"Reserve {ip} for it")
        detail = tf.text
        steps.append(Step("Reserve its address", tf.apply, tf.undo))
    lines.append(f"Name it '{label}' in DNS and Omada")
    steps.append(names_step(ctx, mac, label))
    return Plan(
        lines,
        steps,
        detail=detail,
        discard=tf and tf.discard,
        after="Turn the device off and on so it joins with the new settings."
        + (
            " RADIUS restarts briefly; devices already connected stay on."
            if v["wifi"] == "main"
            else ""
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | add_meross | ###
### -------------- ###
# Job: puts a Meross device in the vault, so the provisioner can pair it.
def add_meross(ctx, v):
    mac, label = norm_mac(v["mac"]), device_label(v)
    last4 = mac.replace(":", "")[-4:]
    code = re.sub(r"\D", "", v["code"])
    return Plan(
        [
            f"Add {label} ({mac}) to DNS and Omada",
            f"Save its setup code in the vault as {last4}. The code goes only to the vault",
        ],
        [
            names_step(ctx, mac, label),
            Step(
                "Save it in the vault",
                lambda: ctx.remote.run("homekit", f"add {last4}", f"{code}\n{label}\n") and None,
            ),
            *house.keep_device(ctx, last4, label),
        ],
        after="Now factory-reset the device and wait for it to pair. Then run 'Show or "
        "hide something in Apple Home', and 'Name and pin Meross devices' last.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | pin_meross | ###
### -------------- ###
# Job: names Meross devices, links them to Meross LAN and pins them for
# Apple Home.
def pin_meross(ctx, v):
    out = ctx.remote.run("homekit", "check", timeout=600)
    return Plan(
        [
            "Name unsaved Meross devices, link them to Meross LAN and pin their Apple Home "
            "accessories"
        ],
        [
            Step(
                "Sync and pin",
                lambda: ctx.remote.run("homekit", "sync", timeout=900).strip()[-300:],
            )
        ],
        detail=out,
        warning="If something needs pinning, bridged accessories show No Response for a few "
        "seconds.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | rename_device | ###
### ----------------- ###
# Job: changes the name of a device everywhere it is used.
def rename_device(ctx, v):
    mac, label = norm_mac(v["mac"]), device_label(v)
    line = ctx.remote.run("dns", f"name-get {mac}").strip()
    if not line:
        raise Stop("That MAC address isn't in names.ini. Use 'Add a device to IoT' first")
    was, _, dns = (x.strip() for x in line.split("=", 1)[1].partition(";"))
    devices = ctx.ha.ws({"type": "config/device_registry/list"})[0]
    found = [
        d
        for d in devices
        if any(norm_mac(str(c[1])) == mac for c in d["connections"] if c[0] == "mac")
    ]
    try:
        vault = re.search(
            rf"^{mac.replace(':', '')[-4:]}:", ctx.remote.run("homekit", "check", timeout=600), re.M
        )
    except ApiError as e:
        raise Stop(f"Couldn't check whether it is a Meross device: {e}") from None
    lines, steps = [
        f"Rename '{was}' to '{label}' in Omada"
        + (f". Its DNS name stays {dns}" if dns else " and DNS")
    ], [names_step(ctx, mac, label, dns)]
    if vault:
        lines.append("Rename it in the vault and Home Assistant, then save how it looks")
        last4 = mac.replace(":", "")[-4:]
        steps.append(
            Step(
                "Rename it in Home Assistant",
                lambda: ctx.remote.run("homekit", f"name {last4}", label + "\n") and None,
                lambda: ctx.remote.run("homekit", f"name {last4}", was + "\n"),
            )
        )
        steps.append(
            Step(
                "Save how it looks now",
                lambda: ctx.remote.run("homekit", "learn", timeout=600) and None,
            )
        )
        steps += house.keep_device(ctx, last4, label)
    elif found:
        name = (
            lambda n: [
                ctx.ha.ws(
                    {
                        "type": "config/device_registry/update",
                        "device_id": d["id"],
                        "name_by_user": n(d),
                    }
                )
                for d in found
            ]
            and None
        )
        lines.append(f"Rename {len(found)} Home Assistant device" + "s" * (len(found) > 1))
        steps.append(
            Step(
                "Rename it in Home Assistant",
                lambda: name(lambda d: v["device"]),
                lambda: name(lambda d: d["name_by_user"]),
            )
        )
    else:
        lines.append(
            "Home Assistant doesn't know this MAC, so rename it there yourself if it's there"
        )
    return Plan(
        lines,
        steps,
        after=(
            ""
            if dns
            else "Its DNS name changes with it, so check anything that uses the old name. "
        )
        + "Apple Home keeps its own name.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WEBSITES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------- ###
### | load_site | ###
### ------------- ###
# Open the site through NPM the way a browser would, checking its
# certificate.
def load_site(ctx, name):
    host, port = ctx.settings["npm"]["https"].rsplit(":", 1)
    try:
        with (
            socket.create_connection((host, int(port)), 10) as raw,
            tls().wrap_socket(raw, server_hostname=name) as s,
        ):
            s.settimeout(20)
            s.sendall(
                f"GET / HTTP/1.1\r\nHost: {name}\r\nConnection: close\r\nUser-Agent: lab\r\n\r\n".encode()
            )
            code = int(s.recv(200).split()[1])
    except (OSError, IndexError, ValueError) as e:
        hint = f". {RESTART}" if isinstance(e, ssl.SSLError) else ""
        raise ApiError(f"{name} did not load: {e}{hint}") from None
    if code >= 500 or code == 403:
        raise ApiError(
            f"{name} answered {code}: "
            + (
                "NPM's access list refused it"
                if code == 403
                else "NPM can't reach the service behind it"
            )
        )
    return f"loaded with a valid certificate (answer {code})"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | tiles | ###
### --------- ###
# Writes the list of published sites into Homepage.
def tiles(ctx, sites):
    data = "".join(
        f"{json.dumps(n)}\t{json.dumps(s['title'])}\t{json.dumps(s['description'])}\n"
        for n, s in sorted(sites.items())
    )
    ctx.remote.run("homepage", f"tiles {ctx.settings['domain']}", data)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | tile_step | ###
### ------------- ###
# The step that brings Homepage up to date, if that module is on.
def tile_step(ctx, label, new, old):
    if not modules.on(ctx.settings, "homepage"):
        return []
    return [Step(label, lambda: tiles(ctx, new), lambda: tiles(ctx, old))]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | wild_id | ###
### ----------- ###
# The wildcard certificate in NPM that lasts longest.
def wild_id(ctx, npm):
    certs = [
        c
        for c in npm.call("GET", "certificates")
        if f"*.{ctx.settings['domain']}" in c["domain_names"]
    ]
    if not certs:
        raise Stop(
            f"NPM has no certificate for *.{ctx.settings['domain']} yet. Create it once in NPM "
            "(see the README)"
        )
    return max(certs, key=lambda c: str(c["expires_on"]))["id"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | publish_site | ###
### ---------------- ###
# Job: gives a service a name with HTTPS: in DNS, in NPM and on Homepage.
def publish_site(ctx, v):
    name, npm, domain = v["name"], ctx.npm, ctx.settings["domain"]
    full = f"{name}.{domain}"
    if any(full in h["domain_names"] for h in npm.call("GET", "proxy-hosts")):
        raise Stop(f"NPM already has {full}")
    if any(h["name"] == full for h in ctx.fresh("opnsense")["dns_names"]):
        raise Stop(f"OPNsense already has a DNS name for {full}")
    lists = [
        a["id"]
        for a in npm.call("GET", "access-lists")
        if a["name"] == ctx.settings["npm"]["access_list"]
    ]
    if len(lists) != 1:
        raise Stop(f"NPM has no access list named {ctx.settings['npm']['access_list']}")
    cert, scheme, host, port = wild_id(ctx, npm), v["scheme"], v["host"], int(v["port"])
    if not 0 < port < 65536:
        raise Stop("Port: use a number from 1 to 65535")
    try:
        socket.create_connection((host, port), 5).close()
        warning = ""
    except OSError:
        warning = (
            f"Nothing answers at {host}:{port} from here right now. The last step will "
            "fail unless it is running."
        )
    old = ctx.code.read("opnsense/sites.json")
    new = {**old, name: {"title": v["title"], "description": v["title"]}}
    tf = ctx.code.plan(
        "opnsense",
        {"opnsense/sites.json": new},
        {f'opnsense_unbound_host_override.site["{name}"]': "create"},
    )
    made = {}

    def add():
        made["id"] = ctx.npm.call(
            "POST",
            "proxy-hosts",
            {
                "domain_names": [full],
                "forward_scheme": scheme,
                "forward_host": host,
                "forward_port": port,
                "certificate_id": cert,
                "ssl_forced": True,
                "http2_support": True,
                "block_exploits": True,
                "allow_websocket_upgrade": True,
                "access_list_id": lists[0],
                "hsts_enabled": False,
                "hsts_subdomains": False,
                "caching_enabled": False,
                "advanced_config": "",
                "locations": [],
                "meta": {},
            },
        )["id"]

    def remove():
        ids = (
            [made["id"]]
            if "id" in made
            else [
                h["id"] for h in ctx.npm.call("GET", "proxy-hosts") if h["domain_names"] == [full]
            ]
        )
        for i in ids:
            ctx.npm.call("DELETE", f"proxy-hosts/{i}")

    return Plan(
        [
            f"Publish https://{full}, going to {scheme}://{host}:{port}",
            f"DNS: {full} → {ctx.settings['npm']['address']} (NPM)",
            f"NPM: wildcard certificate, HTTPS only, '{ctx.settings['npm']['access_list']}' "
            "access list",
            *(
                [f"Homepage: a tile named {v['title']}"]
                if modules.on(ctx.settings, "homepage")
                else []
            ),
        ],
        [
            Step("Add the DNS name", tf.apply, tf.undo),
            Step("Add the site to NPM", add, remove),
            *tile_step(ctx, "Add the Homepage tile", new, old),
            Step(
                "Load it over HTTPS",
                lambda: ctx.wait("The site loading", lambda: load_site(ctx, full), 1),
            ),
        ],
        detail=tf.text,
        warning=warning,
        discard=tf.discard,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | our_sites | ###
### ------------- ###
# Every site published from here, except this page: removing it would cut
# off the way back.
def our_sites(ctx):
    names = {
        n: f"{n}.{ctx.settings['domain']}" for n in sorted(ctx.code.read("opnsense/sites.json"))
    }
    return [(n, full) for n, full in names.items() if full != ctx.settings["page"]["host"]]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | remove_site | ###
### --------------- ###
# Job: takes a published site away again.
def remove_site(ctx, v):
    name, full = v["name"], f"{v['name']}.{ctx.settings['domain']}"
    hosts = [h for h in ctx.npm.call("GET", "proxy-hosts") if full in h["domain_names"]]
    if any(h["domain_names"] != [full] for h in hosts):
        raise Stop("NPM serves other names from the same entry. Remove it there")
    old = ctx.code.read("opnsense/sites.json")
    new = {k: s for k, s in old.items() if k != name}
    tf = ctx.code.plan(
        "opnsense",
        {"opnsense/sites.json": new},
        {f'opnsense_unbound_host_override.site["{name}"]': "delete"},
    )
    keep = (
        "domain_names",
        "forward_scheme",
        "forward_host",
        "forward_port",
        "certificate_id",
        "ssl_forced",
        "http2_support",
        "block_exploits",
        "allow_websocket_upgrade",
        "access_list_id",
        "hsts_enabled",
        "hsts_subdomains",
        "caching_enabled",
        "advanced_config",
    )
    gone = []

    def remove():
        for h in hosts:
            ctx.npm.call("DELETE", f"proxy-hosts/{h['id']}")
            gone.append(h)

    def restore():
        while gone:
            h = gone[-1]
            ctx.npm.call(
                "POST",
                "proxy-hosts",
                {**{k: h[k] for k in keep}, "locations": h.get("locations") or [], "meta": {}},
            )
            gone.pop()

    tile = "Homepage tile, " if modules.on(ctx.settings, "homepage") else ""
    return Plan(
        [
            f"Stop publishing https://{full}",
            f"Remove its {tile}NPM entry and DNS name. The service itself keeps running",
        ],
        [
            *tile_step(ctx, "Remove the Homepage tile", new, old),
            Step("Remove it from NPM", remove, restore),
            Step("Remove the DNS name", tf.apply, tf.undo),
        ],
        detail=tf.text,
        discard=tf.discard,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | old_cert_sites | ###
### ------------------ ###
# The sites that do not use the wildcard certificate yet.
def old_cert_sites(ctx):
    n = ctx.facts.get("npm") or {}
    wild = {
        int(k)
        for k, c in n.get("certificates", {}).items()
        if f"*.{ctx.settings['domain']}" in c["domains"]
    }
    return [
        (s["names"][0], s["names"][0])
        for s in n.get("sites", [])
        if s["enabled"] and s["certificate_id"] not in wild
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | use_wildcard | ###
### ---------------- ###
# Job: moves a site to the wildcard certificate.
def use_wildcard(ctx, v):
    npm = ctx.npm
    host = next((h for h in npm.call("GET", "proxy-hosts") if v["site"] in h["domain_names"]), None)
    if not host:
        raise Stop("NPM no longer has that site")
    if any(
        not re.fullmatch(SITE + re.escape("." + ctx.settings["domain"]), d)
        for d in host["domain_names"]
    ):
        raise Stop("The wildcard doesn't cover every name this site uses")
    cert, old = wild_id(ctx, npm), host["certificate_id"]
    put = lambda c: ctx.npm.call("PUT", f"proxy-hosts/{host['id']}", {"certificate_id": c}) and None
    return Plan(
        [
            f"Switch {v['site']} to the wildcard certificate, then load it",
            "Its old certificate stays in NPM, so this can be undone",
        ],
        [
            Step("Switch the certificate", lambda: put(cert), lambda: put(old)),
            Step(
                "Load it over HTTPS",
                lambda: ctx.wait("The site loading", lambda: load_site(ctx, v["site"]), 1),
            ),
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# DNS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------------- ###
### | allow_plan | ###
### -------------- ###
# The OpenTofu plan for a new list of allowed names, in every blocklist
# policy.
def allow_plan(ctx, new, wants="update"):
    policies = ctx.code.read("opnsense/blocklists.json")
    if not policies:
        raise Stop(
            "The blocklists aren't managed here yet. Run 'lab import-blocklists' once (see the "
            "README)"
        )
    return ctx.code.plan(
        "opnsense",
        {"opnsense/allowed.json": new},
        {f'opnsense_unbound_dnsbl.policy["{u}"]': wants for u in policies},
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | unblock | ###
### ----------- ###
# Job: allows a name the blocklists block, for an hour or for good.
def unblock(ctx, v):
    domain = v["domain"].lower()
    answer = (
        ctx.opnsense.call("unbound/diagnostics/test_blocklist", {"domain": domain, "src": ""})
        or [{}]
    )[0]
    if answer.get("action") not in ("Block", "Pass"):
        raise Stop("OPNsense could not test that name")
    if answer["action"] == "Pass":
        raise Stop(
            f"No list blocks {domain}. The site may load something from another name that is "
            "blocked"
        )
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
        ctx.code.write(
            "opnsense/allowed.json",
            {**new, domain: {"until": int(time.time()) + 3600 if hour else None}},
        )

    return Plan(
        [
            f"{domain} is blocked by {which}",
            "Allow it "
            + ("for one hour, then block it again automatically" if hour else "for good"),
        ],
        [
            Step(
                "Allow it",
                do,
                tf.undo if tf else lambda: ctx.code.write("opnsense/allowed.json", old),
            )
        ],
        detail=tf.text if tf else "",
        discard=tf and tf.discard,
        after="If it still doesn't load, wait a minute or restart the browser. Devices remember "
        "the old answer.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | allowed_choices | ###
### ------------------- ###
# The names that are allowed now.
def allowed_choices(ctx):
    return [
        (d, d + (" (for an hour)" if a["until"] else ""))
        for d, a in sorted(ctx.code.read("opnsense/allowed.json").items())
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | block_again | ###
### --------------- ###
# Job: stops allowing a name.
def block_again(ctx, v):
    new = {k: a for k, a in ctx.code.read("opnsense/allowed.json").items() if k != v["domain"]}
    tf = allow_plan(ctx, new)
    return Plan(
        [f"Stop allowing {v['domain']}, so the blocklists apply to it again"],
        [Step("Block it again", tf.apply, tf.undo)],
        detail=tf.text,
        discard=tf.discard,
    )

KNOWN = {
    "sb": "Steven Black",
    "oisd1": "OISD Big",
    "oisd0": "OISD Ads",
    "hgz003": "HaGeZi Pro",
    "hgz011": "HaGeZi Threat Intelligence",
    "hgz012": "HaGeZi Threat Intelligence, medium",
    "hgz009": "HaGeZi Fake",
    "hgz010": "HaGeZi Pop-Up Ads",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | list_choices | ###
### ---------------- ###
# The blocklists that are in use.
def list_choices(ctx):
    rows = ctx.code.read("opnsense/blocklists.json").values()
    return [
        (x, KNOWN.get(x, x))
        for x in sorted(
            {t for p in rows for t in p["type"]} | {u for p in rows for u in p["lists"]}
        )
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | remove_list | ###
### --------------- ###
# Job: takes one blocklist out of every policy.
def remove_list(ctx, v):
    x, old = v["list"], ctx.code.read("opnsense/blocklists.json")
    if x in ("hgz003", "hgz011"):
        raise Stop("HaGeZi Pro and Threat Intelligence are the two lists to keep")
    new = {
        u: {
            **p,
            "type": [t for t in p["type"] if t != x],
            "lists": [l for l in p["lists"] if l != x],
        }
        for u, p in old.items()
    }
    tf = ctx.code.plan(
        "opnsense",
        {"opnsense/blocklists.json": new},
        {f'opnsense_unbound_dnsbl.policy["{u}"]': "update" for u in old if old[u] != new[u]},
    )
    return Plan(
        [f"Stop using {KNOWN.get(x, x)}", "Your own blocked and allowed names stay"],
        [Step("Remove the list", tf.apply, tf.undo)],
        detail=tf.text,
        discard=tf.discard,
        after="Leave it a few days before removing another, so a change is easy to trace.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | match_code | ###
### -------------- ###
# Job: puts OPNsense back to what the code says.
def match_code(ctx, v):
    tf = ctx.code.plan("opnsense")
    if not tf.changes:
        tf.discard()
        raise Stop("OPNsense already matches the code")
    known = lists.titles(ctx)
    title = lambda k: known.get(k, k)
    return Plan(
        ["Make OPNsense match what is in git:"]
        + [f"{a.capitalize()} {title(k)}" for k, a in tf.changes.items()],
        [Step("Apply", tf.apply)],
        detail=tf.text,
        discard=tf.discard,
        warning="Read the full plan. If the change in OPNsense was the one you wanted, "
        "cancel and put it in the code instead. This job has no undo.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# CONTAINERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------------------- ###
### | container_choices | ###
### --------------------- ###
# The running containers, without the page's own.
def container_choices(ctx):
    own = ctx.settings["proxmox"]["own_id"]
    return [
        (str(g["id"]), f"{g['id']} {g['name']}")
        for g in (ctx.facts.get("proxmox") or {}).get("guests", [])
        if g["kind"] == "LXC" and g["running"] and g["id"] != own
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | update_container | ###
### -------------------- ###
# Job: updates Debian in a container, and its app if that has an update
# command. Takes a snapshot first and goes back to it when the check fails.
def update_container(ctx, v):
    i = v["container"]
    name = dict(container_choices(ctx))[i]
    guest = next(g for g in ctx.facts["proxmox"]["guests"] if str(g["id"]) == i)
    short = guest["name"]
    pending, pair = ctx.remote.run("proxmox", f"pending {i}", timeout=600).strip(), updates.app(
        ctx, i, short
    )
    app = updates.waits(pair)
    if not pending and not app:
        updates.settle(ctx.state, i)
        raise Stop(
            f"Debian's packages in {name} are up to date. The app's own version can't be read here"
            if short in updates.APPS and not pair
            else f"{name} is up to date"
        )
    can = ctx.proxmox.get(f"/nodes/{guest['node']}/lxc/{i}/feature?feature=snapshot")
    if not can.get("hasFeature"):
        raise ApiError(
            "its disk is on storage without snapshots, so there would be no way back. In Proxmox, "
            "make sure that storage may hold containers (Datacenter, Storage, Edit, Content), shut "
            "this one down, and under Resources move its root disk to "
            f"{ctx.settings['proxmox']['disk_storage']}. Then start it again"
        )
    health = ctx.settings["health"].get(i)

    def answers():
        host, port = health.rsplit(":", 1)
        return socket.create_connection((host, int(port)), 5).close() is None

    if health:
        try:
            answers()
        except OSError as e:
            raise ApiError(
                f"{health} does not answer now, so the check after the update would fail too. "
                f"Start the app, or correct its address under health in config/settings.json ({e})"
            ) from None

    def check():
        if health:
            ctx.wait(f"{health} answering", answers, 10)
        elif "running" not in ctx.remote.run("proxmox", f"status {i}"):
            raise Stop("the container is not running")
        updates.settle(ctx.state, i)
        if health:
            return f"{health} answers"
        return "running. No health address is set for it, so check its service yourself"

    def update_app():
        ctx.remote.run("proxmox", f"app-update {i}", timeout=3600)
        have = ctx.remote.run("proxmox", f"app {i} {short}").strip()
        if updates.waits((have, pair[1])):
            raise Stop(f"the app is still {have}")
        return f"now {have}"

    n, lines, steps = len(pending.splitlines()), [], []
    if app:
        lines.append(
            f"Update the app in {name} from {pair[0]} to {pair[1]}, with its own update command"
        )
        steps.append(Step("Update the app", update_app))
    if n:
        lines.append(f"Install {n} system update{'s' * (n > 1)} in {name}, then restart it")
        steps.append(
            Step(
                "Install the updates",
                lambda: ctx.remote.run("proxmox", f"upgrade {i}", timeout=3600) and None,
            )
        )
    first, last = snapshot(ctx, i)
    return Plan(
        [
            *lines,
            "Take a snapshot first",
            "Delete the snapshot once it answers. If it doesn't, Undo rolls it back",
        ],
        [first, *steps, Step("Check it works", check), last],
        detail=pending,
        warning=(
            ""
            if pair
            else "Only Debian's packages are updated here, not apps installed another way. "
        )
        + "The app is down for a few minutes. Undo also loses anything it saved since the "
        "snapshot.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | update_containers | ###
### --------------------- ###
# Job: the same for every container that has updates, one after the other. It
# stops at the first that fails, and that one is back as it was.
def update_containers(ctx, v):
    lines, steps, details, notes = [], [], [], []

    def one(name, plan):
        try:
            return together(plan.steps)
        except Exception as e:
            raise Stop(f"{name} was put back as it was: {e}") from e

    for i, name in container_choices(ctx):
        try:
            plan = update_container(ctx, {"container": i})
        except Stop:
            continue  # up to date
        except ApiError as e:
            notes.append(f"{name} is left out: {e}")
            continue
        lines += plan.lines[:-2]
        steps.append(Step(f"Update {name}", lambda name=name, plan=plan: one(name, plan)))
        details.append(f"{name}\n{plan.detail}")
    if not steps:
        raise Stop(". ".join(notes) or "Every container is up to date")
    return Plan(
        [
            *lines,
            "Before each one, take a snapshot. Delete it once the container answers",
            "If one fails, put it back as it was and stop there",
            *notes,
        ],
        steps,
        detail="\n\n".join(details),
        warning="Each app is down for a few minutes, one after the other, and players on a game "
        "server are dropped. This page can lose its connection for a moment and goes on by itself.",
    )

mac = Field("mac", "MAC address", MAC, hint="six pairs, like aa:bb:cc:dd:ee:ff")
area = Field("area", "Area", NAME, hint="letters and numbers, like Basement")
device = Field("device", "Device", NAME, hint="letters and numbers, like Office Lights")

JOBS = {
    j.id: j
    for j in [
        Job(
            "update-ha",
            "Update Home Assistant",
            "Home Assistant",
            "Backs up, updates, then checks HomeKit came back.",
            update_ha,
        ),
        Job(
            "restore-tested",
            "I tested an HA restore",
            "Home Assistant",
            "Unlocks the update job.",
            restore_tested,
            (
                Field(
                    "date",
                    "Date tested",
                    r"20\d\d-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])",
                    hint="like 2026-12-23",
                ),
            ),
        ),
        Job(
            "fix-no-response",
            "Fix No Response",
            "Home Assistant",
            "Saves the evidence, restarts Home Assistant, checks HomeKit.",
            fix_no_response,
        ),
        Job(
            "fix-tv",
            "Fix a TV with no inputs",
            "Home Assistant",
            "Rebuilds the TV's Apple Home accessory.",
            fix_tv,
            (Field("tv", "TV", kind="select", choices=tv_choices),),
        ),
        *boards.JOBS,
        Job(
            "add-device",
            "Add a device to IoT",
            "Devices",
            "RADIUS, address, DNS name and Omada name.",
            add_device,
            (
                mac,
                area,
                device,
                Field(
                    "wifi",
                    "Joins",
                    kind="select",
                    choices=lambda c: [
                        ("main", c.settings["wifi"]["main"] + " (needs RADIUS)"),
                        ("iot", c.settings["wifi"]["iot"]),
                    ],
                ),
                Field(
                    "address",
                    "Reserved address",
                    r"\d{1,3}(\.\d{1,3}){3}",
                    optional=True,
                    hint="an address in the IoT network, or leave blank",
                ),
            ),
        ),
        Job(
            "add-meross",
            "Add a Meross device",
            "Devices",
            "Names it and saves its setup code in the vault.",
            add_meross,
            (
                mac,
                area,
                device,
                Field(
                    "code",
                    "HomeKit setup code",
                    r"\d{3}-?\d{2}-?\d{3}",
                    kind="password",
                    hint="8 digits from its label",
                ),
            ),
        ),
        Job(
            "pin-meross",
            "Name and pin Meross devices",
            "Devices",
            "Run after adding one to the HomeKit Bridge.",
            pin_meross,
        ),
        Job(
            "rename-device",
            "Rename a device",
            "Devices",
            "Home Assistant, DNS and Omada together.",
            rename_device,
            (mac, area, device),
        ),
        Job(
            "publish-site",
            "Publish a website",
            "Websites",
            "DNS name, certificate and Nginx Proxy Manager.",
            publish_site,
            (
                Field(
                    "name", "Name", SITE, hint="lowercase letters, numbers and dashes, like photos"
                ),
                Field("title", "Title", NAME, hint="shown on Home"),
                Field(
                    "scheme",
                    "Service uses",
                    kind="select",
                    choices=lambda c: [("http", "http"), ("https", "https")],
                ),
                Field("host", "Service address", HOSTNAME, hint="an IP address or name"),
                Field("port", "Port", r"\d{1,5}", hint="a number"),
            ),
        ),
        Job(
            "remove-site",
            "Remove a website",
            "Websites",
            "Only ones published from here.",
            remove_site,
            (Field("name", "Website", kind="select", choices=our_sites),),
        ),
        Job(
            "use-wildcard",
            "Switch a site to the wildcard",
            "Websites",
            "One site at a time, then checks it loads.",
            use_wildcard,
            (Field("site", "Site", kind="select", choices=old_cert_sites),),
        ),
        Job(
            "unblock",
            "Unblock a site",
            "DNS",
            "Shows which list blocks it, then allows it.",
            unblock,
            (
                Field("domain", "Site", DOMAIN, hint="a name like example.com, without https://"),
                Field(
                    "how_long",
                    "Allow it",
                    kind="select",
                    choices=lambda c: [("hour", "For one hour"), ("good", "For good")],
                ),
            ),
        ),
        Job(
            "block-again",
            "Stop allowing a site",
            "DNS",
            "Puts the blocklists back in charge of it.",
            block_again,
            (Field("domain", "Site", kind="select", choices=allowed_choices),),
        ),
        Job(
            "remove-list",
            "Remove a blocklist",
            "DNS",
            "For the lists HaGeZi already covers.",
            remove_list,
            (Field("list", "List", kind="select", choices=list_choices),),
        ),
        Job(
            "match-code",
            "Match OPNsense to the code",
            "Firewall",
            "Puts back settings changed outside the code.",
            match_code,
        ),
        Job(
            "set-up-page",
            "Set up this page",
            "This page",
            "Its name, and which modules are on.",
            set_up_page,
            (
                Field(
                    "title",
                    "Page name",
                    NAME,
                    default=lambda c: c.settings.get("title", ""),
                    hint="letters and numbers, like Smith Family Dashboard",
                ),
                *(
                    field
                    for k, m in modules.MODULES.items()
                    if not m.under
                    for field in (
                        Field(
                            k,
                            f"{m.name} ({m.about})",
                            kind="switch",
                            choices=lambda c: [("on", "On"), ("off", "Off")],
                            default=lambda c, k=k: "on" if modules.on(c.settings, k) else "off",
                        ),
                        *([MINECRAFT_WITH] if k == "minecraft" else []),
                    )
                ),
            ),
        ),
        Job(
            "set-person",
            "Add someone, or change their login",
            "This page",
            "Their own name and password, and what they may see and do.",
            people.set_person,
            (
                Field("person", "Name", NAME, hint="letters and numbers, like Anna"),
                Field(
                    "kind",
                    "May see and do",
                    kind="select",
                    choices=lambda c: list(people.KINDS.items()),
                    default="family",
                ),
                Field(
                    "password",
                    "Password",
                    people.PASSWORD,
                    kind="password",
                    hint="10 characters or more. Leave it empty to keep the one they have",
                    optional=True,
                ),
            ),
        ),
        Job(
            "remove-person",
            "Remove someone's login",
            "This page",
            "Signs them out at once.",
            people.remove_person,
            (
                Field(
                    "person",
                    "Name",
                    kind="select",
                    choices=lambda c: [(n, n) for n in people.read(c.state)],
                ),
            ),
        ),
        Job(
            "phone-alerts",
            "Alerts through Home Assistant",
            "Home Assistant",
            "Sends them with its app too. For alerts from the page itself, see Alerts at the end of this page.",
            phone_alerts,
            (
                Field(
                    "phone",
                    "Send alerts to",
                    kind="select",
                    choices=phone_choices,
                    default=lambda c: c.settings["home_assistant"]["notify"] or "off",
                    hint="phones with the Home Assistant app. If yours is missing, press Check "
                    "again on Home first",
                ),
            ),
        ),
        Job(
            "describe",
            "Describe your network",
            "This page",
            "Your provider and your modem.",
            describe,
            (
                Field(
                    "provider",
                    "Internet provider",
                    NAME,
                    optional=True,
                    default=lambda c: c.settings.get("network", {}).get("provider", ""),
                    hint="like Comcast",
                ),
                Field(
                    "modem",
                    "Modem",
                    NAME,
                    optional=True,
                    default=lambda c: c.settings.get("network", {}).get("modem", ""),
                    hint="make or model",
                ),
                Field(
                    "modem_mode",
                    "The modem is in",
                    kind="select",
                    choices=lambda c: list(netmap.MODES.items()),
                    default=lambda c: c.settings.get("network", {}).get("modem_mode", "bridge"),
                ),
            ),
        ),
        Job(
            "update-container",
            "Update a container",
            "Containers",
            "Snapshot, update, check, clean up.",
            update_container,
            (Field("container", "Container", kind="select", choices=container_choices),),
        ),
        Job(
            "update-containers",
            "Update all containers",
            "Containers",
            "One after the other, each with a snapshot.",
            update_containers,
        ),
        *updates.JOBS,
        *containers.JOBS,
        *rebuild.JOBS,
        *house.JOBS,
        *adopt.JOBS,
        *byhand.JOBS,
        *editor.JOBS,
        *upgrade.JOBS,
        *addons.every("JOBS"),
        *firewall.JOBS,
        *lists.JOBS,
        *wifi.JOBS,
        *tailnet.JOBS,
    ]
}
