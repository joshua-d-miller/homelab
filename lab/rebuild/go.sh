#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   go.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   The one command after a fresh Proxmox install. Asks for the
#              state passphrase, sets the host's networks and brings back
#              everything with rebuild/everything.sh. Needs no network.
#
#   Runs as:   root, on the new Proxmox host, from the USB stick that
#              infra-stick made.
#
#   Usage:     restore
#              Or, on a Proxmox that was not installed by the stick:
#              mount LABEL=LAB /mnt && /mnt/go
#
#   Returns:   0 on success. Non-zero with the reason if a part fails. Run it
#              again after you fixed that: what is there already is left alone.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-29 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
# So it never stops without a word.
trap 'printf "\nStopped at line %s of %s. The reason is above.\n%s\n" "$LINENO" "$0" \
    "Nothing is lost. To go on from here, do the same again: restore, or /mnt/go" >&2' ERR
umask 077
# A new container has no other languages, and would complain at every step.
export LC_ALL=C.UTF-8

STICK="$(dirname "$(readlink -f "$0")")/InfraBackup"
HOME_DIR="${HOME_DIR:-/root/InfraBackup}"
NET=/etc/network/interfaces

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SMALL HELPERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf '\n%s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | step | ###
### -------- ###
# Prints the title of the next step.
step() { printf '\n== %s\n' "$1"; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | open | ###
### -------- ###
# Decrypts a file.
open() {
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:STATE_PASSPHRASE -in "$1" 2>/dev/null
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | cables | ###
### ---------- ###
# Waits until that many network ports have a cable in for five seconds, and
# puts their names in CABLES, one on each line.
cables() {
    local p now steady=0
    CABLES=""
    while [ "$steady" -lt 5 ]; do
        sleep 1
        now=""
        for p in "${PORTS[@]}"; do
            [ "$(cat "/sys/class/net/$p/carrier" 2>/dev/null)" != 1 ] || now+="$p"$'\n'
        done
        now="${now%$'\n'}"
        if [ "$(grep -c . <<< "$now")" = "$1" ] && [ "$now" = "$CABLES" ]; then
            steady=$((steady + 1))
        else
            steady=0
        fi
        CABLES="$now"
    done
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE PASSPHRASE AND THE FILES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

command -v pct >/dev/null || die "Run this on the Proxmox host."
[ -e "$STICK/infra-backup.tgz.enc" ] || die "There is no backup on this stick."
export STATE_PASSPHRASE
# Not shown while it is checked either, for someone who types on.
stty -echo
trap 'stty echo' EXIT
for try in 1 2 3; do
    read -rsp "State passphrase (from your password manager): " STATE_PASSPHRASE
    printf '\nChecking it\n'
    ! open "$STICK/infra-backup.tgz.enc" | tar -tz >/dev/null 2>&1 || break
    [ "$try" -lt 3 ] || die "None of these opens the backup."
    echo "That does not open the backup. Try again."
done
stty echo
echo "This is the backup of $(date -r "$STICK/infra-backup.tgz.enc" '+%A %-d %B %Y, %H:%M')."

step "Copying the backup to this server"
mkdir -p "$HOME_DIR"
[ "$(df --output=avail -B1 "$HOME_DIR" | tail -n 1)" -gt "$(du -sB1 "$STICK" | cut -f 1)" ] ||
    die "This server's disk is too small for the backup."
(cd "$STICK" && find . -type f -name '*.enc' -printf '%P\n') | while read -r name; do
    to="$HOME_DIR/${name%.enc}"
    [ ! "$to" -nt "$STICK/$name" ] || continue
    echo "  ${name%.enc}"
    mkdir -p "$(dirname "$to")"
    open "$STICK/$name" > "$to.new" || die "$name on the stick is damaged."
    mv "$to.new" "$to"
done
cd "$HOME_DIR"
tar -xzf infra-backup.tgz

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE NETWORKS OF THIS HOST
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

read -r LAN WAN < <(python3 -Ic 'import json
v = json.load(open("rebuild/opnsense.json"))
print(v["lan_bridge"], v["wan_bridge"])')
# The address of the host that OPNsense ran on: the one that had both networks.
ADDRESS=""
for file in data/proxmox-*.tgz.enc; do
    read -r ADDRESS GATEWAY < <(open "$file" | tar -xzO etc/network/interfaces |
        LAN="$LAN" WAN="$WAN" python3 -Ic 'import os, re, sys
parts = dict(re.findall(r"(?ms)^iface (\S+) inet \w+\n(.*?)(?=^\S|\Z)", sys.stdin.read()))
lan = parts.get(os.environ["LAN"], "")
if os.environ["WAN"] in parts:
    print(*(re.search(rf"(?m)^\s+{k} ([\d./]+)", lan)[1] for k in ("address", "gateway")))') || true
    [ -n "$ADDRESS" ] || continue
    # The stick's installer sets a password that everyone can read. This is the real one.
    ROOT="$(open "$file" | tar -xzO etc/shadow 2>/dev/null | sed -n 's/^root:\([^:]*\):.*/\1/p' || true)"
    if [ -n "$ROOT" ]; then
        usermod -p "$ROOT" root
        echo "root has the password of your old server again, not restore-me."
    fi
    break
done
[ -n "$ADDRESS" ] || die "The backup does not say which address this host had."

if [ -d "/sys/class/net/$WAN/bridge" ] && ip -4 -o addr show dev "$LAN" | grep -F " $ADDRESS " >/dev/null; then
    step "The networks are there already"
else
    step "The networks"
    PORTS=()
    for p in /sys/class/net/*; do
        # Only ports of this server, no Wi-Fi.
        [ -e "$p/device" ] && [ ! -e "$p/wireless" ] || continue
        PORTS+=("$(basename "$p")")
        ip link set "$(basename "$p")" up
    done
    [ "${#PORTS[@]}" -ge 2 ] || die "This server needs two network ports: the switch and the modem."
    echo "Plug in the switch and the modem, both switched on. No other cables."
    cables 2
    both="$CABLES"
    echo "Now pull the MODEM's cable out of this server."
    cables 1
    SWITCH="$CABLES"
    MODEM="$(grep -vxF "$SWITCH" <<< "$both")"
    echo "The switch is on $SWITCH, the modem on $MODEM."
    echo "Put the modem's cable back in the same port."
    cables 2
    [ -e "$NET.before-lab" ] || cp "$NET" "$NET.before-lab"
    cat > "$NET" <<TXT
auto lo
iface lo inet loopback

iface $SWITCH inet manual

iface $MODEM inet manual

auto $LAN
iface $LAN inet static
	address $ADDRESS
	gateway $GATEWAY
	bridge-ports $SWITCH
	bridge-stp off
	bridge-fd 0
	bridge-vlan-aware yes
	bridge-vids 2-4094

auto $WAN
iface $WAN inet manual
	bridge-ports $MODEM
	bridge-stp off
	bridge-fd 0
	# The host itself stays off the modem's side, or the internet could reach it.
	post-up echo 1 > /proc/sys/net/ipv6/conf/$WAN/disable_ipv6

source /etc/network/interfaces.d/*
TXT
    chmod 644 "$NET"
    ifreload -a
    # Proxmox looks up its own address by name, and its certificate has the address in it.
    { echo "${ADDRESS%/*} $(hostname -f) $(hostname -s)" &&
        grep -vwF "$(hostname -s)" /etc/hosts; } > /etc/hosts.new
    cat /etc/hosts.new > /etc/hosts
    rm /etc/hosts.new
    echo "nameserver $GATEWAY" > /etc/resolv.conf
    systemctl restart pve-cluster
    pvecm updatecerts --force >/dev/null
    systemctl restart pvedaemon pveproxy
fi

# The schedule of Proxmox's own backups.
if [ ! -s /etc/pve/jobs.cfg ]; then
    JOBS="$(open "$file" | tar -xzO etc/pve/jobs.cfg 2>/dev/null || true)"
    [ -z "$JOBS" ] || printf '%s\n\n' "$JOBS" > /etc/pve/jobs.cfg
fi

# Without a subscription, Proxmox's updates come from here.
for file in /etc/apt/sources.list.d/*.sources; do
    grep -q enterprise.proxmox.com "$file" 2>/dev/null || continue
    sed -i '/^Enabled:/d; /^Types:/i Enabled: false' "$file"
done
cat > /etc/apt/sources.list.d/proxmox.sources <<TXT
Types: deb
URIs: http://download.proxmox.com/debian/pve
Suites: $(. /etc/os-release && echo "$VERSION_CODENAME")
Components: pve-no-subscription
Signed-By: /usr/share/keyrings/proxmox-archive-keyring.gpg
TXT
chmod 644 /etc/apt/sources.list.d/proxmox.sources

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# EVERYTHING ELSE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# A container's own root must be able to open the folders Proxmox makes for it.
umask 022
rebuild/everything.sh
