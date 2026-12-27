"""The parts of this page you can turn on and off: "modules" in the settings, or the job "Set up this page".

OPNsense and Proxmox are always on, because everything else stands on them. A module that is not in the settings is on.
One that is off is never contacted. Its checks, jobs, tabs, sections and logins are gone until you turn it on again.
"""
import dataclasses


@dataclasses.dataclass
class Module:
    name: str
    about: str
    areas: tuple = ()   # of jobs
    jobs: tuple = ()    # single jobs in other areas
    checks: tuple = ()  # ids in rules.py, and the ones lab.py adds
    live: tuple = ()    # parts in live.py
    show: tuple = ()    # ids of what it fills on the page: a tab, a section or a part of Home
    login: str = "-"    # what its login names start with


MODULES = {
    "omada": Module("Wi-Fi and switches", "TP-Link Omada", ("Wi-Fi",), (), ("main-wifi", "iot-wifi", "load-balancing", "wifi-code"), ("wifi",), ("wifi", "load"), "omada_"),
    "npm": Module("Websites", "Nginx Proxy Manager", ("Websites",), (), ("certificates",), ("apps",), ("services", "apps"), "npm_"),
    "home_assistant": Module("House", "Home Assistant", ("Home Assistant",), ("add-meross", "pin-meross", "rename-device"), ("mdns", "bridges"), ("house",), ("smarthome", "dashboards", "house", "printer"), "ha_"),
    "devices": Module("Device names", "dns-sync on your DNS container", ("Devices",)),
    "tailscale": Module("Access from away", "Tailscale", ("Tailscale",), (), ("tailscale",), (), ("tailscale",), "tailscale_"),
    "minecraft": Module("Minecraft", "your own servers", ("Minecraft",), (), ("minecraft",), ("minecraft",), ("worlds",), "crafty_"),
    "speed": Module("Internet speed", "a test every night", (), (), (), ("speed",), ("speed",)),
}


def on(settings, name):
    return bool(settings.get("modules", {}).get(name, True))


def off(settings, what):
    """Everything of one kind, such as "checks", that belongs to a module that is off."""
    return {x for name, m in MODULES.items() if not on(settings, name) for x in getattr(m, what)}


def jobs(settings, every):
    """The jobs whose modules are all on."""
    areas, ids = off(settings, "areas"), off(settings, "jobs")
    return {k: j for k, j in every.items() if j.area not in areas and k not in ids}


def asks(settings, login):
    """Whether "lab setup" should ask for this login."""
    return not any(login.startswith(m.login) for name, m in MODULES.items() if not on(settings, name))
