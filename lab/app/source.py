# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   source.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   The Code tab: the OpenTofu files themselves, to read. Only
#              files in git are shown, and no login or state is ever in git.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import upgrade

FOLDERS = {
    "opnsense": "OPNsense: names, addresses, networks, blocklists and the firewall",
    "proxmox": "Proxmox: containers, backup jobs and storage",
    "tailscale": "Tailscale: who can reach what",
    "omada": "Omada: Wi-Fi, access points and switches",
    "homeassistant": "Home Assistant: automations, Apple Home and Meross devices",
}
ABOUT = {
    "main.tf": "What to make, and which list each part is read from",
    "versions.tf": "Which provider and version to use, and how the state is encrypted",
    "sites.json": "A name for each website published from here",
    "reservations.json": "Devices that always get the same address",
    "blocklists.json": "The DNS blocklists",
    "allowed.json": "Sites let through the blocklists",
    "rules.json": "The firewall rules",
    "lists.json": "The named lists that rules use",
    "containers.json": "The containers built from code",
    "settings.tf": "Settings that were made by hand, written down by OpenTofu",
    "adopt-settings.tf": "The same as adopt.json, for settings.tf",
    "adopt.json": "What OpenTofu is taking over right now. Empty the rest of the time",
    "adopt-lists.json": "The same, for the named lists",
    "wifi.json": "The Wi-Fi networks, without their passwords",
    "devices.json": "The access points and switches, and what each port does",
    "settings.json": "All other Omada settings, such as RADIUS and radios, without passwords",
    "automations.yaml": "The automations made in Home Assistant's editor",
    "scripts.yaml": "The scripts made there",
    "scenes.yaml": "The scenes made there",
    "bridges.yaml": "What each HomeKit bridge shows in Apple Home",
    "devices.yaml": "The room and name of each Meross device, by the end of its MAC address",
    "policy.hujson": "Tailscale's whole policy",
    ".terraform.lock.hcl": "The exact provider that was downloaded, so it can't change unnoticed",
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | files | ###
### --------- ###
# Every file that describes a system, and whether it is public code or local.
def files(root):
    keep, out = upgrade.local(root), []
    for path in upgrade.git(root, "ls-files", "-z", "--", *FOLDERS).decode().split("\0")[:-1]:
        if (root / path).is_file():
            out.append(
                {
                    "path": path,
                    "folder": path.split("/")[0],
                    "local": upgrade.matches(path, keep),
                    "about": ABOUT.get(path.rsplit("/", 1)[1], ""),
                    "text": (root / path).read_text(errors="replace"),
                }
            )
    return {
        "folders": FOLDERS,
        "files": sorted(
            out,
            key=lambda f: (
                list(FOLDERS).index(f["folder"]),
                f["path"].count("/"),
                f["local"],
                f["path"],
            ),
        ),
    }
