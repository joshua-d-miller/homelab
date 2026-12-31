# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   modules.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   The parts of this page you can turn on and off: "modules" in
#              the settings, or the job "Set up this page".
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import dataclasses

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Module | ###
### ---------- ###
# One module, and what disappears from the page with it.
@dataclasses.dataclass
class Module:
    name: str
    about: str
    areas: tuple = ()  # of jobs
    jobs: tuple = ()  # single jobs in other areas
    checks: tuple = ()  # ids in rules.py, and the ones lab.py adds
    live: tuple = ()  # parts in live.py
    show: tuple = ()  # ids of what it fills on the page: a tab, a section or a part of Home
    login: str = "-"  # what its login names start with
    asked: bool = False  # off until you turn it on or give it settings of its own
    under: str = ""  # the module it adds to. Off when that one is, and only one at a time

MODULES = {
    "omada": Module(
        "Wi-Fi and switches",
        "TP-Link Omada",
        ("Wi-Fi",),
        (),
        ("main-wifi", "iot-wifi", "load-balancing", "wifi-code", "wifi-up"),
        ("wifi",),
        ("wifi", "load"),
        "omada_",
    ),
    "npm": Module(
        "Websites",
        "Nginx Proxy Manager",
        ("Websites",),
        (),
        ("certificates", "websites"),
        ("apps",),
        ("services", "apps"),
        "npm_",
    ),
    "home_assistant": Module(
        "House",
        "Home Assistant",
        ("Home Assistant",),
        ("add-meross", "pin-meross", "rename-device", "change-bridge"),
        ("mdns", "bridges"),
        ("house",),
        ("smarthome", "dashboards", "house", "printer"),
        "ha_",
    ),
    "devices": Module("Device names", "dns-sync on your DNS container", ("Devices",)),
    "tailscale": Module(
        "Access from away",
        "Tailscale",
        ("Tailscale",),
        (),
        ("tailscale",),
        (),
        ("tailscale",),
        "tailscale_",
    ),
    "minecraft": Module(
        "Minecraft",
        "your own servers",
        ("Minecraft",),
        (),
        ("minecraft",),
        ("minecraft",),
        ("worlds",),
    ),
    "kellex": Module(
        "Kellex",
        "who is playing, start and stop, who may join",
        (),
        ("switch-world", "stop-world", "allow-player", "refuse-player", "update-kellex"),
        login="kellex_",
        asked=True,
        under="minecraft",
    ),
    "crafty": Module("Crafty", "who is playing", login="crafty_", asked=True, under="minecraft"),
    "homepage": Module("A tile for each website", "Homepage", asked=True),
    "speed": Module("Internet speed", "a test every night", (), (), (), ("speed",), ("speed",)),
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | on | ###
### ------ ###
# Whether a module is on. One the settings don't mention is, unless it waits
# to be asked for.
def on(settings, name):
    if name in MODULES and MODULES[name].under and not on(settings, MODULES[name].under):
        return False
    waits = name in MODULES and MODULES[name].asked and settings.get(name) in (None, False, "")
    return bool(settings.get("modules", {}).get(name, not waits))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | off | ###
### ------- ###
# Everything of one kind, such as "checks", that belongs to a module that is
# off.
def off(settings, what):
    return {x for name, m in MODULES.items() if not on(settings, name) for x in getattr(m, what)}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | jobs | ###
### -------- ###
# The jobs whose modules are all on.
def jobs(settings, every):
    areas, ids = off(settings, "areas"), off(settings, "jobs")
    return {k: j for k, j in every.items() if j.area not in areas and k not in ids}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | asks | ###
### -------- ###
# Whether "lab setup" should ask for this login.
def asks(settings, login):
    return not any(
        login.startswith(m.login) for name, m in MODULES.items() if not on(settings, name)
    )
