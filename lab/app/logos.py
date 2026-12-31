# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   logos.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Which picture belongs to a container or VM. Its name decides.
#              Your own file in local/ can pick another one, in ICONS, by
#              number or name.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import re

import addons

# The first one that fits counts. Short words have to stand alone.
LOGOS = (
    (r"opnsense|firewall", "opnsense"),
    (r"omada", "tplink"),
    (r"nginx|proxy.?manager|\bnpm\b", "nginxproxymanager"),
    (r"proxmox|\bpve\b", "proxmox"),
    (r"home.?assistant|\bha(os|ss)?\b", "homeassistant"),
    (r"homekit|homebridge", "house-plug"),
    (r"tailscale", "tailscale"),
    (r"syncthing", "syncthing"),
    (r"docker", "docker"),
    (r"kellex", "kellex"),
    (r"minecraft|crafty", "gamepad-2"),
    (r"chalkboard|calendar", "calendar-days"),
    (r"block|adguard|pi.?hole", "shield-ban"),
    (r"\bdns\b", "signpost"),
    (r"homepage", "homepage"),
    (r"\binfra\b|\blab\b", "opentofu"),
)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | logo | ###
### -------- ###
# The picture of one container or VM.
def logo(name, number=""):
    name, own = (name or "").lower(), addons.merged("ICONS")
    return (
        own.get(str(number))
        or own.get(name)
        or next((icon for words, icon in LOGOS if re.search(words, name)), "box")
    )
