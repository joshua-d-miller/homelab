# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   wifi.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Wi-Fi networks, access points and switches, and the jobs that
#              change them in Omada.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import ipaddress, re

import collect, lists, rules
from clients import ApiError
from code_tools import reservation
from jobkit import Field, Job, Plan, Step, Stop

FILE, GEAR = "omada/wifi.json", "omada/devices.json"
REST = "omada/settings.json"  # what is only compared, see rest()
BANDS = {"2.4": 1, "5": 2, "6": 4}
# name, Omada's version, protected frames
SECURITY = {"wpa2": ("WPA2 only (older smart devices)", 2, 3), "wpa23": ("WPA2 and WPA3", 4, 2)}
GUARDED = ("main-wifi", "iot-wifi")
# What Omada takes when the main settings of a network change. The rest has calls of its
# own and is left alone.
BASIC = (
    "autoWanAccess band broadcast condBroadcastCtrl enable11r enhancedIotConnectivity "
    "entSetting greEnable guestNetEnable hidePwd mloEnable name oweEnable "
    "pmfMode ppskSetting prohibitWifiShare pskSetting security sharingNetwork showOnScreen "
    "vlanEnable vlanId vlanSetting"
).split()
EXTRA = {
    "macFilter": "MAC filter",
    "wlanSchedule": "schedule",
    "ssidRateLimit": "speed limit",
    "clientRateLimit": "speed limit per device",
    "rateControl": "rate control",
}
READY = (14, 15)  # connected, by cable or wirelessly

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | mac_of | ###
### ---------- ###
# A MAC address in lowercase, with colons.
def mac_of(text):
    return text.lower().replace("-", ":")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT A NETWORK IS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | row | ###
### ------- ###
# One network as the code keeps it: what collect.py keeps, by name.
def row(detail):
    return {k: v for k, v in collect.network(detail, "").items() if k not in ("name", "group")}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | security | ###
### ------------ ###
# Which of the choices on the form a network's security is.
def security(r):
    return next(
        (k for k, (_, wpa, _) in SECURITY.items() if r["security"] == 3 and r["wpa"] == wpa), "keep"
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | words | ###
### --------- ###
# A network in words.
def words(r, facts):
    name = next(
        (
            i["name"]
            for i in ((facts.get("opnsense") or {}).get("interfaces") or {}).values()
            if r["vlan"] and i["vlan"] == r["vlan"]
        ),
        "",
    )
    where = (
        "the main network"
        if r["vlan"] is None
        else f"{name} (VLAN {r['vlan']})" if name else f"VLAN {r['vlan']}"
    )
    lock = (
        "no password"
        if r["security"] == 0
        else (
            SECURITY[security(r)][0].split(" (")[0]
            if security(r) != "keep"
            else "its own kind of security"
        )
    )
    return ", ".join(
        [
            " and ".join(x for x in (", ".join(r["bands"][:-1]), *r["bands"][-1:]) if x) + " GHz",
            where,
            lock,
        ]
        + ["devices can't see each other"] * r["guest"]
        + ["hidden name"] * r["hidden"]
        + ["off"] * (not r["enabled"])
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | form | ###
### -------- ###
# A network as the values of the form that changes it.
def form(name, r):
    return {
        "network": name,
        "name": name,
        "bands": "+".join(r["bands"]),
        "vlan": str(r["vlan"] or 0),
        "security": security(r),
        "guest": "yes" if r["guest"] else "no",
        "hidden": "yes" if r["hidden"] else "no",
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | body | ###
### -------- ###
# The settings to send for this network to become r. Everything the page
# doesn't manage goes back as it was.
def body(detail, r, name, password=""):
    out = {k: detail[k] for k in BASIC if detail.get(k) is not None}
    out.update(
        name=name,
        band=sum(BANDS[b] for b in r["bands"]),
        broadcast=not r["hidden"],
        guestNetEnable=r["guest"],
        enable11r=bool(r["roaming_11r"]),
        security=r["security"],
        pmfMode=r["pmf"],
        mloEnable=bool(detail.get("mloEnable")),
        vlanEnable=r["vlan"] is not None,
    )
    # Controller 6.4.0.53 differs from its own definition: a VLAN needs vlanId, also
    # next to vlanSetting. Without a VLAN it takes neither.
    out.pop("vlanId", None)
    if r["vlan"] is None or not detail or r["vlan"] != row(detail)["vlan"]:
        out.pop("vlanSetting", None)
    if r["vlan"] is not None:
        out["vlanId"] = r["vlan"]
    if r["security"] == 3:
        psk = {
            "encryptionPsk": 3,
            "gikRekeyPskEnable": False,
            **(detail.get("pskSetting") or {}),
            "versionPsk": r["wpa"],
        }
        psk["securityKey"] = password or psk.get("securityKey") or ""
        if len(psk["securityKey"]) < 8 or not psk["securityKey"].strip("*•"):
            raise Stop(
                "Omada doesn't show this network's password to the page, so it would be lost. "
                "Type the password as well"
            )
        out["pskSetting"] = psk
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | view | ###
### -------- ###
# The Wi-Fi for the page, and whether Omada still matches the code.
def view(facts, code, ready):
    o = facts["omada"] or {"networks": [], "devices": []}
    now = {
        n["name"]: {k: v for k, v in n.items() if k not in ("name", "group")} for n in o["networks"]
    }
    aps = [d["mac"] for d in o["devices"] if d["type"] == "ap"]
    return {
        "ready": ready,
        "taken_over": bool(code),
        "gone": sorted(code.keys() - now.keys()),
        "pending": o.get("pending"),
        "networks": [
            {
                "name": n,
                "text": words(r, facts),
                "enabled": r["enabled"],
                "managed": n in code,
                "differs": n in code and code[n] != r,
                "form": form(n, r),
            }
            for n, r in now.items()
        ],
        "devices": [
            {
                "name": d["name"] or d["mac"],
                "mac": d["mac"],
                "type": d["type"],
                "model": d["model"] or "",
                "address": d["address"] or "",
                "firmware": d["firmware"] or "",
                "uplink": d["uplink"],
                "balancing": bool(d.get("load_balancing")),
                "last": aps == [d["mac"]],
                "ports_error": d.get("ports_error", ""),
                "ports": [
                    {
                        **p,
                        "form": {
                            "port": f"{d['mac']} {p['port']}",
                            "name": p["name"],
                            "profile": p["profile"],
                            "on": "yes" if p["on"] else "no",
                        },
                    }
                    for p in d.get("ports", [])
                ],
            }
            for d in o["devices"]
        ],
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# READING OMADA WHILE A JOB IS PLANNED
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | Air | ###
### ------- ###
# Every network with all its settings, passwords included. Lives only as
# long as the plan.
class Air:

    def __init__(self, ctx):
        self.api, self.found, self.group = ctx.omada, {}, {}
        for group in self.api.get(self.api.site + "/wireless-network/wlans"):
            base = f"{self.api.site}/wireless-network/wlans/{group['wlanId']}/ssids"
            for r in self.api.pages(base):
                d = self.api.get(f"{base}/{r['ssidId']}")
                if d["name"] in self.found:
                    raise Stop(
                        f"Omada has two networks named {d['name']}. Change them in Omada itself"
                    )
                self.found[d["name"]], self.group[d["name"]] = {**d, "id": r["ssidId"]}, group[
                    "wlanId"
                ]
        self.default = next(iter(self.group.values()), "")

    def path(self, name, more=""):
        return f"{self.api.site}/wireless-network/ssids/{self.found[name]['id']}{more}"

    def rows(self):
        return {n: row(d) for n, d in self.found.items()}

    def clients(self, name):
        return sum(c.get("ssid") == name for c in self.api.pages(self.api.site + "/clients"))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | managed | ###
### ----------- ###
# The networks in the code. Stops when they were not copied there yet.
def managed(ctx):
    code = ctx.code.read(FILE)
    if not code:
        raise Stop(
            "The Wi-Fi is not in the code yet. Run 'Copy Omada into the code' first. It "
            "changes nothing in Omada"
        )
    return code

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | current | ###
### ----------- ###
# The code and Omada, once they agree on this network.
def current(ctx, name):
    code, air = managed(ctx), Air(ctx)
    if name not in air.found:
        raise Stop(f"Omada no longer has {name}. Run 'Copy Omada into the code'")
    if code.get(name) != air.rows()[name]:
        raise Stop(
            f"{name} was changed outside this page. First choose which side is right: 'Copy "
            "Omada into the code' or 'Match Omada to the code'"
        )
    return code, air

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | guard | ###
### --------- ###
# Refuse a change that breaks a house rule.
def guard(ctx, now, new):
    check = lambda nets: {
        r["id"]: r
        for r in rules.run(
            {"omada": {"networks": [{**r, "name": n} for n, r in nets.items()]}},
            ctx.settings,
            only=GUARDED,
        )
    }
    before, after = check(now), check(new)
    broken = [
        r for k, r in after.items() if r["outcome"] != "pass" and before[k]["outcome"] == "pass"
    ]
    if broken:
        raise Stop(
            "This would break a house rule. "
            + " ".join(f"{r['name']}: {r['detail']}." for r in broken)
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | send | ###
### -------- ###
# The step that changes one network, and puts it back exactly as it was.
def send(air, name, was, new, new_name, password=""):
    there = back = None
    # on and off alone never touches the password
    if password or new_name != name or {**was, "enabled": 0} != {**new, "enabled": 0}:
        there, back = body(air.found[name], new, new_name, password), body(
            air.found[name], was, name
        )

    def put(settings, r):
        if settings:
            air.api.call("PATCH", air.path(name, "/basic-config"), settings)
        if was["enabled"] != new["enabled"]:
            air.api.call("PATCH", air.path(name, "/enable"), {"ssidEnable": r["enabled"]})

    return Step(f"Change {name} in Omada", lambda: put(there, new), lambda: put(back, was))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | took | ###
### -------- ###
# Read it back: Omada can answer 'success' and still leave a setting out.
def took(ctx, want):
    def check():
        rows = Air(ctx).rows()
        wrong = [n for n, r in want.items() if rows.get(n) != r]
        if wrong:
            n = wrong[0]
            what = (
                ", ".join(k for k in want[n] if want[n][k] != rows[n].get(k))
                if n in rows
                else "it is missing"
            )
            raise Stop(f"Omada did not take the change to {n} ({what})")
        return "Omada shows the new settings"

    return Step("Check Omada took it", check)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | keep | ###
### -------- ###
# The step that saves the networks in the code.
def keep(ctx, old, new, parts=("Wi-Fi details", "networks that ask RADIUS")):
    was = ctx.code.maybe(REST)

    # What else Omada now says about it goes along, or a check would find it different.
    def save():
        ctx.code.write(FILE, new)
        if was is not None and parts:
            ctx.code.write(REST, {**was, **rest(ctx, ctx.fresh("omada"), parts)[0]})

    def back():
        ctx.code.write(FILE, old)
        if was is not None:
            ctx.code.write(REST, was)

    return Step("Save it in the code", save, back)

STILL = (
    "Is your phone back on the Wi-Fi, and does a website open? If you lose this page, wait "
    "two minutes and the change goes back."
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WI-FI JOBS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | wanted | ###
### ---------- ###
# A network the way the form asks for it.
def wanted(v, r):
    r = {
        **r,
        "bands": v["bands"].split("+"),
        "vlan": int(v["vlan"]) or None,
        "guest": v["guest"] == "yes",
        "hidden": v["hidden"] == "yes",
    }
    if v["security"] != security(r):
        if v["security"] == "keep":
            raise Stop("Security: pick WPA2, or WPA2 and WPA3")
        _, r["wpa"], r["pmf"] = SECURITY[v["security"]]
        r["security"] = 3
    if "6" in r["bands"] and security(r) == "wpa2":
        raise Stop("6 GHz needs WPA3. Pick 'WPA2 and WPA3', or leave out 6 GHz")
    return r

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | add_wifi | ###
### ------------ ###
# Job: adds a network.
def add_wifi(ctx, v):
    old, air, name = managed(ctx), Air(ctx), v["name"]
    if name in air.found:
        raise Stop(f"Omada already has a network named {name}")
    new = wanted(v, {"enabled": True, "roaming_11r": False, "security": 3, "wpa": 0, "pmf": 0})
    settings = {
        **body({}, new, name, v["password"]),
        "deviceType": 1,
        "hidePwd": False,
        "ssidEnable": True,
        "apGroupIds": [air.default],
    }
    where = f"{air.api.site}/wireless-network/wlans/{air.default}/ssids"

    def remove():
        now = Air(ctx)
        if name in now.found:
            now.api.call("DELETE", now.path(name))

    return Plan(
        [f"Add the Wi-Fi network {name}", words(new, ctx.facts)],
        [
            Step(
                f"Add {name} to Omada",
                lambda: air.api.call("POST", where, settings) and None,
                remove,
            ),
            took(ctx, {name: new}),
            keep(ctx, old, {**old, name: new}),
        ],
        warning="Access points can drop everyone for a few seconds while they start the new "
        "network.",
        after="If devices join but get no address, the switch port of that access point doesn't "
        "carry this VLAN.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | edit_wifi | ###
### ------------- ###
# Job: changes a network.
def edit_wifi(ctx, v):
    name, new_name = v["network"], v["name"]
    old, air = current(ctx, name)
    was = old[name]
    new = wanted(v, was)
    if new == was and new_name == name and not v["password"]:
        raise Stop("Nothing is different")
    if new_name != name and new_name in air.found:
        raise Stop(f"Omada already has a network named {new_name}")
    if v["password"] and new["security"] != 3:
        raise Stop("This network doesn't have one shared password. Change it in Omada itself")
    now = air.rows()
    guard(ctx, now, {new_name if n == name else n: new if n == name else r for n, r in now.items()})
    joined, lines = air.clients(name), [f"Change {name}"]
    if words(was, ctx.facts) != words(new, ctx.facts):
        lines += ["Before: " + words(was, ctx.facts), "After: " + words(new, ctx.facts)]
    if new_name != name:
        lines.append(f"Rename it to {new_name}")
    if v["password"]:
        lines.append("Set a new password")
    again = new_name != name or bool(v["password"])
    code = {n: r for n, r in old.items() if n != name} | {new_name: new}
    return Plan(
        lines,
        [
            send(air, name, was, new, new_name, v["password"]),
            took(ctx, {new_name: new}),
            keep(ctx, old, code),
        ],
        confirm=STILL,
        warning=f"{joined} device{'s are' if joined != 1 else ' is'} on {name} now. "
        + (
            "Every one must join again by hand, smart devices too."
            if again
            else "They drop off and come back by themselves."
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | switch_wifi | ###
### --------------- ###
# Job: turns a network on or off. Never one the house needs.
def switch_wifi(ctx, v):
    name = v["network"]
    old, air = current(ctx, name)
    new = {**old[name], "enabled": not old[name]["enabled"]}
    if not new["enabled"] and name in ctx.settings["wifi"].values():
        raise Stop(f"{name} runs the house, so this page doesn't turn it off")
    joined = air.clients(name)
    return Plan(
        [f"Turn {name} {'on' if new['enabled'] else 'off'}"],
        [
            send(air, name, old[name], new, name),
            took(ctx, {name: new}),
            keep(ctx, old, {**old, name: new}),
        ],
        confirm="" if new["enabled"] else STILL,
        warning=(
            ""
            if new["enabled"]
            else f"{joined} device{'s are' if joined != 1 else ' is'} on it now and will lose "
            "Wi-Fi."
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | remove_wifi | ###
### --------------- ###
# Job: deletes a network.
def remove_wifi(ctx, v):
    name = v["network"]
    old, air = current(ctx, name)
    now = air.rows()
    guard(ctx, now, {n: r for n, r in now.items() if n != name})
    detail, joined = air.found[name], air.clients(name)
    again = {
        **body(detail, old[name], name),
        "deviceType": detail.get("deviceType", 1),
        "hidePwd": bool(detail.get("hidePwd")),
        "ssidEnable": old[name]["enabled"],
        "apGroupIds": [air.group[name]],
    }
    again.pop("sharingNetwork", None)
    lost = [
        what
        for k, what in EXTRA.items()
        if any(
            on is True for f, on in (detail.get(k) or {}).items() if f.lower().endswith("enable")
        )
    ]
    return Plan(
        [f"Delete the Wi-Fi network {name}", "It is: " + words(old[name], ctx.facts)],
        [
            Step(
                f"Delete {name} from Omada",
                lambda: air.api.call("DELETE", air.path(name)),
                lambda: name in Air(ctx).found
                or air.api.call(
                    "POST", f"{air.api.site}/wireless-network/wlans/{air.group[name]}/ssids", again
                ),
            ),
            keep(ctx, old, {n: r for n, r in old.items() if n != name}),
        ],
        confirm=STILL,
        warning=f"{joined} device{'s are' if joined != 1 else ' is'} on it now and will lose Wi-Fi."
        + (
            f" Undo brings the network and its password back, but not its {', '.join(lost)}."
            if lost
            else ""
        ),
        after="If you only wanted a break from it, 'Turn off' keeps the network and its password.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | gear | ###
### -------- ###
# The access points and switches as the code keeps them: name, light, and
# what each port does. Profiles go by name, because another controller gives
# them other IDs.
def gear(ctx, facts):
    api, out = ctx.omada, {}
    full = devices(api)
    for d in facts["devices"]:
        if d["type"] not in ("ap", "switch") or d["mac"] not in full:
            continue
        light = api.get(general(api, full[d["mac"]])).get("ledSetting")
        out[d["mac"]] = {
            "name": d["name"],
            **({} if light is None else {"light": light}),
            **(
                {
                    "ports": {
                        str(p["port"]): {
                            "name": p["name"],
                            "on": p["on"],
                            "profile": p["profile_name"],
                        }
                        for p in d["ports"]
                    }
                }
                if "ports" in d
                else {}
            ),
        }
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | rest | ###
### -------- ###
# Everything else Omada is set to, which a job here can't change but the code
# should know. RADIUS answers hold the shared secret, so its fields are picked
# by name. The rest goes through plain(). Also returns {part: why Omada
# didn't show it}. only: just these parts.
def rest(ctx, facts, only=()):
    api, out, unread = ctx.omada, {}, {}

    def radius():
        return {
            r["name"]: {
                "servers": [
                    {"address": x.get("radiusServerIp"), "port": x.get("radiusPort")}
                    for x in r.get("authServer") or []
                ],
                "accounting": bool(r.get("radiusAccountingEnable")),
                "sets_vlan": bool(r.get("wirelessVlanAssignment")),
            }
            for r in api.get(api.site + "/profiles/radius")
        }

    def asks():
        r = api.get(api.site + "/mac-auth")
        if not r.get("enable"):
            return {"networks that ask RADIUS": {"on": False}}
        name = {x["radiusProfileId"]: x["name"] for x in api.get(api.site + "/profiles/radius")}
        return {
            "networks that ask RADIUS": {
                "on": True,
                "networks": sorted(x["ssidName"] for x in r.get("ssids") or []),
                "profile": name.get(r.get("radiusProfileId"), ""),
                "mac_format": r.get("macFormat"),
                "empty_password": bool(r.get("emptyPwdEnable")),
            }
        }

    def port_profiles():
        nets = {
            n["id"]: f"{n['name']} (VLAN {n.get('vlan')})"
            for n in api.pages(api.site + "/lan-networks")
        }
        named = lambda ids: sorted(nets.get(i, "?") for i in ids or [])
        return {
            r["name"]: {
                "untagged": nets.get(r.get("nativeNetworkId"), ""),
                "tagged": named(r.get("tagNetworkIds")),
                "also_untagged": named(r.get("untagNetworkIds")),
            }
            for r in api.pages(api.site + "/lan-profiles")
        }

    def radios():
        return {
            f"{d['name']}, {band} GHz": radio(r)
            for d in facts["devices"]
            if d["type"] == "ap"
            for found in [api.get(f"{api.site}/aps/{d['mac']}/radio-config")]
            for key, band in RADIOS.items()
            if (r := found.get(key))
        }

    def other(path, label):
        end = api.site + "/" + path.removesuffix("*")
        got = api.pages(end) if path.endswith("*") else api.get(end)
        if not isinstance(got, list):
            return {label: plain(got)}
        return {
            f"{r.get('name') or r.get('description') or n}": plain(r) for n, r in enumerate(got, 1)
        }

    def per_ap(path):
        return {
            d["name"]: plain(api.get(f"{api.site}/aps/{d['mac']}/{path}"))
            for d in facts["devices"]
            if d["type"] == "ap"
        }

    for part, read in (
        ("RADIUS profiles", radius),
        ("networks that ask RADIUS", asks),
        ("port profiles", port_profiles),
        ("radios", radios),
        ("Wi-Fi details", lambda: {n: plain(d) for n, d in Air(ctx).found.items()}),
        *(
            (label, lambda path=path, label=label: other(path, label))
            for path, label in OF_SITE.items()
        ),
        *((label, lambda path=path: per_ap(path)) for path, label in OF_AP.items()),
    ):
        if only and part not in only:
            continue
        try:
            out[part] = read()
        except ApiError as e:
            unread[part] = str(e)
        except (AttributeError, KeyError, TypeError):
            unread[part] = "Omada answered in a way this page doesn't know"
    return out, unread

RADIOS = {
    "radioSetting2g": "2.4",
    "radioSetting5g": "5",
    "radioSetting5g1": "5 (first)",
    "radioSetting5g2": "5 (second)",
    "radioSetting6g": "6",
}
WIDTHS = {
    "2": "20 MHz",
    "3": "40 MHz",
    "4": "automatic, up to 40 MHz",
    "5": "80 MHz",
    "6": "automatic, up to 80 MHz",
    "7": "160 MHz",
    "8": "automatic, up to 160 MHz",
    "9": "240 MHz",
    "10": "320 MHz",
}
# Settings of the whole site. A * is a list that comes in pages. Left out on
# purpose: the login for the devices, SNMP, mail and RADIUS users.
OF_SITE = {
    "lan-networks*": "networks",
    "profiles/groups": "address groups",
    "acls/eap-acls*": "access point rules",
    "acls/osw-acls*": "switch rules",
    "mac-filter": "MAC filter",
    "mac-filters/allow*": "MAC filter, allowed",
    "mac-filters/deny*": "MAC filter, blocked",
    "dot1x": "802.1X on switches",
    "dot1x/eap": "802.1X on access points",
    "roaming": "fast roaming",
    "band-steering": "band steering",
    "beacon-control": "beacons and airtime",
    "multicast-rate-limit": "multicast limit",
    "channel-limit": "outdoor channel limit",
    "rfPlanning": "Wi-Fi optimization",
    "rrm/config": "automatic radio management",
    "mesh": "mesh",
    "network-security/wireless-ids": "Wi-Fi attack detection",
    "network-security/wireless-ips": "Wi-Fi attack prevention",
    "rate-limit-profiles": "speed limits",
    "time-range-profiles": "time ranges",
    "reboot-schedules": "restart schedules",
    "poe-schedules*": "PoE schedules",
    "port-schedules*": "port schedules",
    "ap-groups*": "access point groups",
    "ap-oui-rules*": "VLAN by brand, access points",
    "switch-oui-rules*": "VLAN by brand, switches",
    "url-filters/eap*": "website filters",
    "setting/service/mdns*": "mDNS rules",
    "switch-qos/qos-rule*": "switch priorities",
    "led": "lights",
    "lldp": "LLDP",
    "jumbo": "jumbo frames",
    "lag-hash-alg": "link groups",
    "remember-device": "remembered devices",
    "ssh": "SSH",
}
OF_AP = {
    "ip-setting": "address of access points",
    "load-balance": "load balancing",
    "ofdma": "OFDMA",
    "qos": "priorities on access points",
    "trunk-setting": "trunk",
    "power-saving": "power saving",
    "lldp": "LLDP on access points",
}
SECRET = re.compile(r"(?i)pass|pwd|psk|secret|key|token|community|private|account")
MOVES = {"nextExecute", "remainingBinding", "interTimeStamp", "apNum"}  # change by themselves

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | plain | ###
### --------- ###
# An answer from Omada without anything that could be a login, and without
# what changes by itself. Switches and numbers with such a name may stay.
def plain(x, hide=False):
    if isinstance(x, dict):
        return {
            k: plain(v, hide or bool(SECRET.search(k)))
            for k, v in sorted(x.items())
            if v is not None and k not in MOVES
        }
    if isinstance(x, list):
        return [plain(v, hide) for v in x]
    return "(left out)" if hide and isinstance(x, str) and x else x

POWER = {0: "low", 1: "medium", 2: "high", 4: "automatic"}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | radio | ###
### --------- ###
# One radio in words. Its power in dBm only counts when it was set by hand.
def radio(r):
    if not r.get("radioEnable"):
        return {"on": False}
    channel, width, level = (
        str(r.get("channel") or 0),
        str(r.get("channelWidth")),
        r.get("txPowerLevel"),
    )
    return {
        "on": True,
        "channel": "automatic" if channel == "0" else channel,
        "width": WIDTHS.get(width, width),
        "power": POWER.get(level, f"{r.get('txPower')} dBm"),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | refused | ###
### ----------- ###
# One note for the parts Omada didn't show, by reason. An older controller or
# a small switch doesn't have all of them.
def refused(what, unread):
    return [
        f"{what}: {', '.join(p for p, w in unread.items() if w == why)}. {why}"
        for why in dict.fromkeys(unread.values())
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | differs | ###
### ----------- ###
# One line for each thing in rest() that is not the same any more. A part
# that couldn't be read is left out.
def differs(was, now):
    out = []
    for part, rows in now.items():
        old = was.get(part, {})
        for name in sorted(old.keys() | rows.keys()):
            if old.get(name) != rows.get(name):
                verb = "New" if name not in old else "Gone" if name not in rows else "Changed"
                out.append((verb, name if name == part else f"{name} ({part})"))
    return out

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | keep_gear | ###
### ------------- ###
# The step that saves a change to one device in the code, or to one of its
# ports. None takes the device out. No step when it was never copied.
def keep_gear(ctx, mac, new, port=None):
    old = ctx.code.maybe(GEAR) or {}
    if mac not in old:
        return []
    d = old[mac]
    if new is None:
        rows = {m: x for m, x in old.items() if m != mac}
    elif port:
        ports = d.get("ports", {})
        rows = {
            **old,
            mac: {**d, "ports": {**ports, port: {**ports.get(port, {}), **new}}},
        }
    else:
        rows = {**old, mac: {**d, **new}}
    was = ctx.code.maybe(REST)

    # Radios and the like are kept by the name of the access point.
    def save():
        ctx.code.write(GEAR, rows)
        if was is not None and not port:
            now = rest(ctx, ctx.fresh("omada"), ("radios", *OF_AP.values()))[0]
            ctx.code.write(REST, {**was, **now})

    def back():
        ctx.code.write(GEAR, old)
        if was is not None:
            ctx.code.write(REST, was)

    return [Step("Save it in the code", save, back)]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | match_gear | ###
### -------------- ###
# The plans that put the devices back to what the code says, and notes about
# what they can't do. Each goes through the job for one device or port, so
# its rules count here too.
def match_gear(ctx):
    code = ctx.code.maybe(GEAR)
    if not code:
        return [], []
    facts = ctx.fresh("omada")
    ctx.facts = {**ctx.facts, "omada": facts}  # change_port looks up the profiles there
    now, ids = gear(ctx, facts), {p["name"]: p["id"] for p in facts["profiles"]}
    plans, notes = [], []

    def go(name, job, v):
        try:
            plans.append(job(ctx, v))
        except Stop as e:
            notes.append(f"{name}: {e}")

    for mac, want in code.items():
        name, have = want["name"], now.get(mac)
        if not have:
            notes.append(f"{name} is gone from Omada. Add it again first")
            continue
        if (want["name"], want.get("light")) != (have["name"], have.get("light")):
            light = want.get("light")
            v = {"device": mac, "name": name, "light": "keep" if light is None else str(light)}
            go(name, change_device, v)
        live = {
            str(p["port"]): p
            for d in facts["devices"]
            if d["mac"] == mac
            for p in d.get("ports", [])
        }
        for n, p in want.get("ports", {}).items():
            if n not in live or p == have["ports"][n]:
                continue
            same = p["profile"] == live[n]["profile_name"]
            profile = live[n]["profile"] if same else ids.get(p["profile"])
            if not profile:
                notes.append(f"{name}, port {n}: Omada has no profile called {p['profile']}")
                continue
            v = {
                "port": f"{mac} {n}",
                "name": p["name"],
                "profile": profile,
                "on": "yes" if p["on"] else "no",
            }
            go(f"{name}, port {n}", change_port, v)
    return plans, notes

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | copy_wifi | ###
### ------------- ###
# Job: takes the Wi-Fi, access points and switches into the code. Changes
# nothing in Omada.
def copy_wifi(ctx, v):
    old, facts, had = ctx.code.read(FILE), ctx.fresh("omada"), ctx.code.maybe(GEAR) or {}
    new = {
        n["name"]: {k: x for k, x in n.items() if k not in ("name", "group")}
        for n in facts["networks"]
    }
    unread = [d["name"] for d in facts["devices"] if d.get("ports_error")]
    if unread:
        raise Stop(f"Omada did not show the ports of {', '.join(unread)}, so nothing was copied")
    has = gear(ctx, facts)
    if not new:
        raise Stop("Omada has no Wi-Fi networks")
    was = ctx.code.maybe(REST)
    more, unread = rest(ctx, facts)
    more = {**(was or {}), **more}  # what can't be read stays as it is in the code
    notes = refused("Not copied", unread)
    if new == old and has == had and more == (was or {}):
        raise Stop(". ".join(["The code already has everything as it is in Omada", *notes]))
    changes = (
        [f"New: {n}" for n in new if n not in old]
        + [f"Gone: {n}" for n in old if n not in new]
        + [
            f"Changed: {n}, now {words(new[n], ctx.facts)}"
            for n in new
            if n in old and new[n] != old[n]
        ]
        + [f"New: {d['name']}" for m, d in has.items() if m not in had]
        + [f"Gone: {d['name']}" for m, d in had.items() if m not in has]
        + [f"Changed: {d['name']}" for m, d in has.items() if had.get(m, d) != d]
        + (
            [f"New: all other settings, such as {', '.join([*more][:4])}"]
            if was is None and more
            else [f"{verb}: {what}" for verb, what in differs(was or {}, more)]
        )
        + notes
    )
    return Plan(
        [
            f"Copy {len(new)} Wi-Fi networks and {len(has)} devices from Omada into the code. "
            "Nothing in Omada changes. Passwords and the RADIUS secret are left out",
            *changes,
        ],
        [
            keep(ctx, old, new, ()),
            Step(
                "Save the devices in the code",
                lambda: ctx.code.write(GEAR, has),
                lambda: ctx.code.write(GEAR, had),
            ),
            Step(
                "Save all other settings in the code",
                lambda: ctx.code.write(REST, more),
                lambda: ctx.code.write(REST, was),
            ),
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | match_wifi | ###
### -------------- ###
# Job: puts Omada back to what the code says.
def match_wifi(ctx, v):
    code, air = managed(ctx), Air(ctx)
    now = air.rows()
    wrong = [n for n in code if n in now and code[n] != now[n]]
    missing, extra = [n for n in code if n not in now], [n for n in now if n not in code]
    notes = [
        f"{n} is gone from Omada. The code doesn't hold passwords, so add it again by hand"
        for n in missing
    ] + [f"{n} is new in Omada. This job leaves it alone" for n in extra]
    plans, more = match_gear(ctx)
    notes += more
    if (was := ctx.code.maybe(REST)) is not None:
        have, unread = rest(ctx, ctx.fresh("omada"))
        if other := differs(was, have):
            notes.append(
                f"Different in Omada: {', '.join(what for _, what in other)}. This job can't change "
                "those. Change them in Omada, or copy Omada into the code if they are right"
            )
        notes += refused("Not checked", {p: why for p, why in unread.items() if p in was})
    if not wrong and not plans:
        raise Stop(". ".join(notes) or "Omada already matches the code")
    new = {**now, **{n: code[n] for n in wrong}}
    if wrong:
        guard(ctx, now, new)
    lines = [
        x
        for n in wrong
        for x in (
            f"Put {n} back",
            "Now: " + words(now[n], ctx.facts),
            "Code: " + words(code[n], ctx.facts),
        )
    ]
    return Plan(
        lines + [x for p in plans for x in p.lines] + notes,
        [
            *(send(air, n, now[n], code[n], n) for n in wrong),
            *[took(ctx, {n: code[n] for n in wrong})] * bool(wrong),
            *(s for p in plans for s in p.steps),
        ],
        confirm=STILL if wrong or any(p.confirm for p in plans) else "",
        warning="Devices on these networks and ports drop off for a moment.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# ACCESS POINTS AND SWITCHES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------- ###
### | devices | ###
### ----------- ###
# new: also the ones that wait to be added, which Omada keeps in a list of
# their own.
def devices(api, new=False):
    return {
        d["mac"]: d
        for d in [
            *(api.pages(api.site + "/grid/devices/pending") if new else []),
            *api.pages(api.site + "/devices"),
        ]
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | up | ###
### ------ ###
# Whether a device is connected and ready.
def up(d):
    return bool(d) and d.get("status") == 1 and d.get("detailStatus", 14) in READY

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | known | ###
### --------- ###
# A device Omada has, with a fresh look at all of them.
def known(ctx, mac):
    api = ctx.omada
    now = devices(api)
    if mac not in now or now[mac].get("status") == 2:
        raise Stop("Omada no longer has that device. Run the checks again")
    return api, now, now[mac]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | covers | ###
### ---------- ###
# Whether a list entry includes an address.
def covers(entry, ip):
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(entry, strict=False)
    except ValueError:
        return False

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | exactly | ###
### ----------- ###
# Whether a list entry is this one address.
def exactly(entry, ip):
    return entry in (ip, f"{ip}/32")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | radius_clients | ###
### ------------------ ###
# The access points and switches that may ask RADIUS.
def radius_clients(ctx):
    rows = ctx.opnsense.call(
        "freeradius/client/searchClient", {"current": 1, "rowCount": 500, "searchPhrase": ""}
    )["rows"]
    return [r for r in rows if r["enabled"] == "1"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | ap_lists | ###
### ------------ ###
# Firewall lists that name the access points one by one, such as the one
# that lets them ask RADIUS.
def ap_lists(net, addresses):
    return [
        n
        for n, a in net["aliases"].items()
        if a["type"] in ("host", "network")
        and addresses
        and all(any(exactly(c, ip) for c in a["content"]) for ip in addresses)
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | list_step | ###
### ------------- ###
# The step that adds an address to a firewall list, or takes it off.
def list_step(ctx, name, ip, add=True):
    def tell(what):
        if lists.put(ctx, name, ip, what == "add"):
            return
        r = ctx.opnsense.call(f"firewall/alias_util/{what}/{name}", {"address": ip})
        if (r or {}).get("status") != "done":
            raise ApiError(f"OPNsense did not change the list {name}")

    there, back = ("add", "delete") if add else ("delete", "add")
    return Step(
        f"{'Add it to' if add else 'Take it off'} the firewall list {name}",
        lambda: tell(there),
        lambda: tell(back),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | radius_step | ###
### --------------- ###
# The new access point may ask RADIUS with the same shared secret as the
# others. The secret stays in memory.
def radius_step(ctx, model, ip, name):
    client = {
        **ctx.opnsense.call(f"freeradius/client/getClient/{model['uuid']}")["client"],
        "name": re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") or "access-point",
        "ip": ip,
        "enabled": "1",
    }

    def restart():
        ctx.opnsense.call("freeradius/service/reconfigure", {})
        ctx.wait(
            "RADIUS starting again",
            lambda: ctx.opnsense.call("freeradius/service/status")["status"] == "running",
            2,
        )

    def add():
        ctx.opnsense.save("freeradius/client/addClient", {"client": client})
        restart()

    def remove():
        for r in radius_clients(ctx):
            if exactly(r["ip"], ip):
                ctx.opnsense.save(f"freeradius/client/delClient/{r['uuid']}", {})
        restart()

    return Step("Let it ask RADIUS", add, remove)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | general | ###
### ----------- ###
# Where a device's general settings are in the API.
def general(api, d):
    kind = "aps" if d["type"] == "ap" else "switches/es" if d.get("subtype") == "es" else "switches"
    return f"{api.site}/{kind}/{d['mac']}/general-config"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | configure | ###
### ------------- ###
# Changes a device's general settings.
def configure(api, d, settings):
    api.call("PATCH", general(api, d), settings)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | add_device | ###
### -------------- ###
# Job: adds an access point or switch, with its fixed address and its place
# in RADIUS and the firewall lists.
def add_device(ctx, v):
    api, mac = ctx.omada, v["device"]
    now = devices(api, new=True)
    if now.get(mac, {}).get("status") != 2:
        raise Stop(
            "It is no longer waiting to be added. Is it plugged in? Run the checks again to "
            "look for it"
        )
    d, net, ip = now[mac], ctx.fresh("opnsense"), v["address"]
    kind = "access point" if d["type"] == "ap" else "switch"
    lines, steps, tf = (
        [f"Add the {d.get('modelName') or d.get('model')} {kind} as {v['name']}"],
        [],
        None,
    )
    if ip:
        near = next((k for k, s in net["subnets"].items() if covers(s, d.get("ip") or "")), None)
        if not near or not covers(net["subnets"][near], ip):
            raise Stop(
                f"{ip} is not in the network it is plugged into"
                + (f", {net['subnets'][near]}" if near else "")
            )
        used = next(
            (
                c.get("name") or c.get("mac")
                for c in [*now.values(), *api.pages(api.site + "/clients")]
                if c.get("ip") == ip and c.get("mac") != mac
            ),
            None,
        )
        if used:
            raise Stop(f"{ip} is in use by {used}")
        if not any((r["mac"], r["address"]) == (mac_of(mac), ip) for r in net["reservations"]):
            tf = reservation(ctx, net, mac_of(mac), ip, v["name"], near)
            lines.append(f"Always give it the address {ip}")
            steps.append(Step("Reserve its address", tf.apply, tf.undo))
    try:
        if d["type"] == "ap":
            others = [
                x["ip"]
                for x in now.values()
                if x.get("type") == "ap" and x.get("status") != 2 and x.get("ip")
            ]
            asks = radius_clients(ctx)
            model = next((r for r in asks if any(exactly(r["ip"], o) for o in others)), None)
            lists = ap_lists(net, others)
            if (model or lists) and not ip:
                raise Stop(
                    "Give it a fixed address. RADIUS and the firewall know your access points "
                    "by address, and without that devices can't join through this one"
                )
            if model and not any(covers(r["ip"], ip) for r in asks):
                lines.append(
                    "Let it ask RADIUS which network a device belongs on, like the other access "
                    "points"
                )
                steps.append(radius_step(ctx, model, ip, v["name"]))
            for name in lists:
                if not any(covers(c, ip) for c in net["aliases"][name]["content"]):
                    lines.append(f"Add it to the firewall list {name}")
                    steps.append(list_step(ctx, name, ip))
        login = {k: v[k] for k in ("username", "password") if v[k]}
        if len(login) == 1:
            raise Stop("Fill in both the user name and the password, or neither")
    except BaseException:
        if tf:
            tf.discard()
        raise

    def joined():
        x = devices(ctx.omada, new=True).get(mac)
        if x and x.get("detailStatus") in (24, 25):
            why = ctx.omada.get(f"{api.site}/devices/{mac}/adopt-result").get("adoptErrorCode")
            raise Stop(
                {
                    -39003: "It wants the user name and password from its earlier setup. Fill "
                    "those in, or reset it with a pin",
                    -39329: "It could not reach the access point it links to",
                }.get(why, f"Omada could not add it (code {why})")
            )
        return up(x)

    def adopt():
        ctx.omada.call("POST", f"{api.site}/devices/{mac}/start-adopt", login)
        ctx.wait("Omada adding it", joined, 10)

    def restart():
        ctx.omada.call("POST", f"{api.site}/devices/{mac}/reboot")
        ctx.wait(
            f"It coming back at {ip}",
            lambda: up(x := devices(ctx.omada).get(mac)) and x.get("ip") == ip,
            10,
        )

    steps += [
        Step(
            "Add it to Omada",
            adopt,
            lambda: devices(ctx.omada, new=True).get(mac, {}).get("status", 2) == 2
            or ctx.omada.call("POST", f"{api.site}/devices/{mac}/forget", {"reset": True}),
        ),
        Step("Name it", lambda: configure(ctx.omada, d, {"name": v["name"]})),
    ]
    lines.append(
        "Every Wi-Fi network goes on it by itself"
        if d["type"] == "ap"
        else "Its ports start with Omada's default profile"
    )
    if ip and ip != d.get("ip"):
        lines.append("Restart it, so it picks up its address")
        steps.append(Step("Restart it", restart))
    return Plan(
        lines,
        steps,
        detail=tf.text if tf else "",
        discard=tf and tf.discard,
        warning="This can take ten minutes. Leave it plugged in.",
        after="Check for new firmware in Omada."
        + (
            " Its switch port must carry the VLANs of your Wi-Fi networks."
            if d["type"] == "ap"
            else ""
        ),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | change_device | ###
### ----------------- ###
# Job: changes the name or the light of a device.
def change_device(ctx, v):
    api, _, d = known(ctx, v["device"])
    was = api.get(general(api, d))
    old = {k: was[k] for k in ("name", "ledSetting") if was.get(k) is not None}
    new = {"name": v["name"], **({"ledSetting": int(v["light"])} if v["light"] != "keep" else {})}
    if {**old, **new} == old:
        raise Stop("Nothing is different")
    return Plan(
        [f"Rename {d['name']} to {v['name']}"] * (d["name"] != v["name"])
        + [f"Light: {dict(LIGHTS)[v['light']].lower()}"]
        * ("ledSetting" in new and new["ledSetting"] != old.get("ledSetting")),
        [
            Step(
                "Change it in Omada",
                lambda: configure(ctx.omada, d, new),
                lambda: configure(ctx.omada, d, old),
            ),
            *keep_gear(
                ctx,
                d["mac"],
                {k: new[s] for k, s in (("name", "name"), ("light", "ledSetting")) if s in new},
            ),
        ],
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | restart_device | ###
### ------------------ ###
# Job: restarts a device and waits until it is back.
def restart_device(ctx, v):
    api, now, d = known(ctx, v["device"])
    on = sum(
        d["mac"] in (c.get("apMac"), c.get("switchMac")) for c in api.pages(api.site + "/clients")
    )

    def restart():
        api.call("POST", f"{api.site}/devices/{d['mac']}/reboot")
        ctx.wait("It going down", lambda: not up(devices(ctx.omada).get(d["mac"])), 4)
        ctx.wait("It coming back", lambda: up(devices(ctx.omada).get(d["mac"])), 10)

    return Plan(
        [f"Restart {d['name']}"],
        [Step("Restart it", restart)],
        warning=f"{on} device{'s are' if on != 1 else ' is'} connected through it now, and "
        f"lose{'s' * (on == 1)} the network for a few minutes."
        + (" This page may stop answering too." if d["type"] == "switch" else ""),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | remove_device | ###
### ----------------- ###
# Job: takes a device out, and everything that was added for it.
def remove_device(ctx, v):
    api, now, d = known(ctx, v["device"])
    behind = [x["name"] for x in now.values() if x.get("uplinkDeviceMac") == d["mac"]]
    if behind:
        raise Stop(
            f"{', '.join(behind)} connect{'s' * (len(behind) == 1)} through it. Move that first"
        )
    if d["type"] == "ap" and not any(
        up(x) for m, x in now.items() if x["type"] == "ap" and m != d["mac"]
    ):
        raise Stop("It is the only access point that works, so the house would have no Wi-Fi")
    steps = [
        Step(
            "Remove it from Omada and reset it",
            lambda: api.call("POST", f"{api.site}/devices/{d['mac']}/forget", {"reset": True}),
        ),
        *keep_gear(ctx, d["mac"], None),
    ]
    lines, ip, tf = (
        [f"Remove {d['name']} from Omada and reset it to factory settings"],
        d.get("ip") or "",
        None,
    )
    if ip and d["type"] == "ap":
        net = ctx.fresh("opnsense")
        for name in ap_lists(
            net,
            [
                x["ip"]
                for x in now.values()
                if x.get("type") == "ap" and x.get("ip") and x.get("status") != 2
            ],
        ):
            lines.append(f"Take it off the firewall list {name}")
            steps.append(list_step(ctx, name, ip, add=False))
        mine = [r for r in radius_clients(ctx) if exactly(r["ip"], ip)]
        if mine:
            lines.append("It can no longer ask RADIUS")

            def forget():
                for r in mine:
                    ctx.opnsense.save(f"freeradius/client/delClient/{r['uuid']}", {})
                ctx.opnsense.call("freeradius/service/reconfigure", {})

            steps.append(Step("Take it out of RADIUS", forget))
    rows = ctx.code.read("opnsense/reservations.json")
    if mac_of(d["mac"]) in rows:
        tf = ctx.code.plan(
            "opnsense",
            {
                "opnsense/reservations.json": {
                    m: r for m, r in rows.items() if m != mac_of(d["mac"])
                }
            },
            {f'opnsense_kea_dhcpv4_reservation.device["{mac_of(d["mac"])}"]': "delete"},
        )
        lines.append(f"Free its address {rows[mac_of(d['mac'])]['address']}")
        steps.append(Step("Free its address", tf.apply, tf.undo))
    return Plan(
        lines,
        steps,
        detail=tf.text if tf else "",
        discard=tf and tf.discard,
        warning="This has no undo. To use it again, add it as a new one.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | change_port | ###
### --------------- ###
# Job: changes the settings of one switch port.
def change_port(ctx, v):
    mac, number = v["port"].split(" ")
    api, _, d = known(ctx, mac)
    base = f"{api.site}/switches/{mac}/ports/{number}"
    p = next((p for p in collect.ports(api, d) if p["port"] == int(number)), None)
    if not p:
        raise Stop("The switch no longer lists that port")
    names = dict(profiles(ctx))
    lines, steps = [], []

    def put(label, path, new, old):
        steps.append(
            Step(
                label,
                lambda: ctx.omada.call("PUT", f"{base}/{path}", new),
                lambda: ctx.omada.call("PUT", f"{base}/{path}", old),
            )
        )

    if v["name"] != p["name"]:
        lines.append(f"Name port {number} '{v['name']}' instead of '{p['name']}'")
        put("Name it", "name", {"name": v["name"]}, {"name": p["name"]})
    moves = v["profile"] != p["profile"] or (v["on"] == "yes") != p["on"]
    if moves:
        # Cutting off the server cuts off Omada and this page, so nothing could put it back.
        host = {
            c.get("port")
            for c in api.pages(api.site + "/clients")
            if c.get("ip") == ctx.settings["proxmox_host"] and c.get("switchMac") == mac
        }
        if not host:
            raise Stop(
                "Omada doesn't show the server on this switch, so this page can't tell which "
                "port is safe to change. You can still rename ports here"
            )
        if int(number) in host:
            raise Stop(
                f"Port {number} is the server's. Changing it could cut off the whole network, "
                "and this page with it"
            )
    if v["profile"] != p["profile"]:
        if p["custom"]:
            raise Stop(
                "This port has settings of its own in Omada, which a profile would replace. "
                "Change it in Omada itself"
            )
        lines.append(
            f"Port {number} uses {names[v['profile']]} instead of "
            f"{names.get(p['profile'], 'its old profile')}"
        )
        put("Set its profile", "profiles", {"profileId": v["profile"]}, {"profileId": p["profile"]})
    if (v["on"] == "yes") != p["on"]:
        lines.append(f"Turn port {number} {'on' if v['on'] == 'yes' else 'off'}")
        put(
            "Turn it on" if v["on"] == "yes" else "Turn it off",
            "status",
            {"status": int(v["on"] == "yes")},
            {"status": int(p["on"])},
        )
    if not lines:
        raise Stop("Nothing is different")

    def check():
        got = next((x for x in collect.ports(ctx.omada, d) if x["port"] == int(number)), {})
        if (got.get("name"), got.get("profile"), got.get("on")) != (
            v["name"],
            v["profile"],
            v["on"] == "yes",
        ):
            raise Stop("Omada did not take the change")

    return Plan(
        lines,
        [
            *steps,
            Step("Check Omada took it", check),
            *keep_gear(
                ctx,
                mac,
                {
                    "name": v["name"],
                    "on": v["on"] == "yes",
                    "profile": names.get(v["profile"], p["profile_name"]),
                },
                number,
            ),
        ],
        confirm="Does the device on this port still work?" if moves else "",
        warning="Whatever is on this port loses its connection for a moment." if moves else "",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE FORMS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------- ###
### | omada | ###
### --------- ###
# The last facts about Omada, or empty ones before the first check.
def omada(ctx):
    return ctx.facts.get("omada") or {"networks": [], "devices": []}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | vlans | ###
### --------- ###
# The networks a Wi-Fi can be on.
def vlans(ctx):
    nets = ((ctx.facts.get("opnsense") or {}).get("interfaces") or {}).items()
    return [("0", "The main network")] + sorted(
        (
            (str(n["vlan"]), f"{n['name']} (VLAN {n['vlan']})")
            for k, n in nets
            if n["vlan"] and k not in ("wan", "lan")
        ),
        key=lambda x: int(x[0]),
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | waiting | ###
### ----------- ###
# The devices waiting to be added.
def waiting(ctx):
    return [
        (d["mac"], f"{d['model']} {'access point' if d['type'] == 'ap' else d['type']}, {d['mac']}")
        for d in omada(ctx).get("pending") or []
        if d["type"] in ("ap", "switch")
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | profiles | ###
### ------------ ###
# The profiles a switch port can use.
def profiles(ctx):
    return [(p["id"], p["name"]) for p in omada(ctx).get("profiles") or []]

YES = lambda c: [("no", "No"), ("yes", "Yes")]
LIGHTS = [
    ("keep", "Leave as it is"),
    ("0", "Off"),
    ("1", "On"),
    ("2", "Same as the rest of the house"),
]
WIFI_NAME, PASSWORD, LABEL = (
    r"[^\x00-\x1f\"\\<>]{1,32}",
    r"[\x20-\x7e]{8,63}",
    r"[^\x00-\x1f?\"<>+@=-][^\x00-\x1f?\"<>]{0,63}",
)
the_wifi = Field(
    "network",
    "Network",
    kind="select",
    choices=lambda c: [(n["name"], n["name"]) for n in omada(c)["networks"]],
)
the_device = Field(
    "device",
    "Device",
    kind="select",
    choices=lambda c: [
        (d["mac"], d["name"] or d["mac"])
        for d in omada(c)["devices"]
        if d["type"] in ("ap", "switch")
    ],
)
SHAPE = (
    Field(
        "name",
        "Name",
        WIFI_NAME,
        hint="what people see in the list of networks, up to 32 characters",
    ),
    Field(
        "bands",
        "Bands",
        kind="select",
        choices=lambda c: [
            ("2.4+5", "2.4 and 5 GHz"),
            ("2.4+5+6", "2.4, 5 and 6 GHz"),
            ("2.4", "2.4 GHz only (smart devices)"),
            ("5", "5 GHz only"),
            ("5+6", "5 and 6 GHz"),
            ("6", "6 GHz only"),
        ],
    ),
    Field("vlan", "Puts devices on", kind="select", choices=vlans),
)
MORE = (
    Field("guest", "Keep devices from seeing each other", kind="select", choices=YES),
    Field("hidden", "Hide the name", kind="select", choices=YES),
)
JOBS = [
    Job(
        "add-wifi",
        "Add a Wi-Fi network",
        "Wi-Fi",
        "Name, password and which network it leads to.",
        add_wifi,
        (
            *SHAPE,
            Field(
                "security",
                "Security",
                kind="select",
                choices=lambda c: [("wpa23", SECURITY["wpa23"][0]), ("wpa2", SECURITY["wpa2"][0])],
            ),
            Field(
                "password",
                "Password",
                PASSWORD,
                "password",
                hint="8 to 63 characters. It goes to Omada and is not saved here",
            ),
            *MORE,
        ),
    ),
    Job(
        "add-omada-device",
        "Add an access point or switch",
        "Wi-Fi",
        "Adopts it, names it and lets it use RADIUS.",
        add_device,
        (
            Field("device", "Device", kind="select", choices=waiting),
            Field("name", "Name", LABEL, hint="like Upstairs hall"),
            Field(
                "address",
                "Fixed address",
                r"(\d{1,3}\.){3}\d{1,3}",
                optional=True,
                hint="a free one outside the DHCP range. An access point needs one here",
            ),
            Field(
                "username",
                "Its old user name",
                r"[^\x00-\x1f]{1,64}",
                optional=True,
                hint="only if it was set up before and not reset",
            ),
            Field("password", "Its old password", r"[^\x00-\x1f]{1,64}", "password", optional=True),
        ),
    ),
    Job(
        "copy-wifi",
        "Copy Omada into the code",
        "Wi-Fi",
        "Run once to start, or after a change in Omada.",
        copy_wifi,
    ),
    Job(
        "match-wifi",
        "Match Omada to the code",
        "Wi-Fi",
        "Puts back Wi-Fi, port and device settings changed outside the code.",
        match_wifi,
    ),
    Job(
        "edit-wifi",
        "Change a Wi-Fi network",
        "Wi-Fi",
        "Checked against the house rules before anything changes.",
        edit_wifi,
        (
            the_wifi,
            *SHAPE,
            Field(
                "security",
                "Security",
                kind="select",
                choices=lambda c: [
                    *((k, x[0]) for k, x in SECURITY.items()),
                    ("keep", "Leave as it is"),
                ],
            ),
            Field(
                "password",
                "New password",
                PASSWORD,
                "password",
                optional=True,
                hint="leave blank to keep the one it has",
            ),
            *MORE,
        ),
        hidden=True,
    ),
    Job(
        "switch-wifi",
        "Turn a Wi-Fi network on or off",
        "Wi-Fi",
        "Keeps it and its password.",
        switch_wifi,
        (the_wifi,),
        hidden=True,
    ),
    Job(
        "remove-wifi",
        "Delete a Wi-Fi network",
        "Wi-Fi",
        "Removes it from Omada and the code.",
        remove_wifi,
        (the_wifi,),
        hidden=True,
    ),
    Job(
        "change-omada-device",
        "Change an access point or switch",
        "Wi-Fi",
        "Its name and its light.",
        change_device,
        (
            the_device,
            Field("name", "Name", LABEL, hint="up to 64 characters, without quotes"),
            Field("light", "Light", kind="select", choices=lambda c: LIGHTS),
        ),
        hidden=True,
    ),
    Job(
        "restart-omada-device",
        "Restart an access point or switch",
        "Wi-Fi",
        "Waits until it is back.",
        restart_device,
        (the_device,),
        hidden=True,
    ),
    Job(
        "remove-omada-device",
        "Remove an access point or switch",
        "Wi-Fi",
        "Resets it, and cleans up RADIUS and the firewall.",
        remove_device,
        (the_device,),
        hidden=True,
    ),
    Job(
        "change-port",
        "Change a switch port",
        "Wi-Fi",
        "Its name, its profile, and on or off.",
        change_port,
        (
            Field(
                "port",
                "Port",
                kind="select",
                choices=lambda c: [
                    (f"{d['mac']} {p['port']}", f"{d['name']}, port {p['port']}")
                    for d in omada(c)["devices"]
                    for p in d.get("ports", [])
                ],
            ),
            Field("name", "Name", LABEL, hint="like Garage AP"),
            Field(
                "profile",
                "Profile",
                kind="select",
                choices=profiles,
                hint="which networks it carries",
            ),
            Field("on", "On", kind="select", choices=YES),
        ),
        hidden=True,
    ),
]
