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
#              state passphrase, looks which Proxmox hosts still work, sets
#              this one's networks and brings back what is gone with
#              rebuild/everything.sh. Needs no internet. If a host still
#              works, this one joins it in place of the one that is gone.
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
### -------- ###
### | sure | ###
### -------- ###
# Goes on only after a typed yes.
sure() {
    local word
    read -rp "$1" word
    [ "$word" = yes ] || die "Nothing was changed."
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
PORTS=()
for p in /sys/class/net/*; do
    # Only ports of this server, no Wi-Fi.
    [ -e "$p/device" ] && [ ! -e "$p/wireless" ] || continue
    PORTS+=("$(basename "$p")")
done

# What this server becomes. Found out once: after that it has that address itself.
SWITCH=""
if [ ! -e .place ]; then
    step "Which servers still work"
    for p in "${PORTS[@]}"; do ip link set "$p" up; done
    echo "Plug in the switch, switched on. No other cables: if the modem's is in, pull it out."
    cables 1
    SWITCH="$CABLES"
    rebuild/hosts.py "$SWITCH" > .hosts
    [ -s .hosts ] || die "The backup does not say which address this host had."
    grep '^gone' .hosts >/dev/null || die "Nothing is gone: $(cut -d ' ' -f 2 .hosts | xargs) still answers.
Switch a server off for good before you replace it."
    if PEER="$(grep -m 1 '^on ' .hosts)"; then
        # Any that is gone. With more than one, each needs a server of its own.
        { grep -m 1 '^gone' .hosts && echo "$PEER"; } > .place.new
    else
        # The one that OPNsense ran on: it had both networks.
        grep -m 1 '^gone .* yes ' .hosts > .place.new || die "The backup has no host with a modem on it."
        if [ "$(wc -l < .hosts)" -gt 1 ]; then
            echo "None of your servers answers: $(cut -d ' ' -f 2 .hosts | xargs)."
            echo "If one of them does work, press Ctrl+C and look at its cable and the switch."
            sure "Everything is built again on this server. Type yes: "
        fi
    fi
    mv .place.new .place
fi
# The first line is the place of this server, the second a server that still works, if any does.
{
    read -r _ NAME ADDRESS GATEWAY MODEM_HERE VOTES
    read -r _ PEER PEER_IP _ || true
} < .place
PEER_IP="${PEER_IP%/*}"

# The stick's installer sets a password that everyone can read. This is the real one.
ROOT="$(open "data/proxmox-$NAME.tgz.enc" | tar -xzO etc/shadow 2>/dev/null | sed -n 's/^root:\([^:]*\):.*/\1/p' || true)"
if [ -n "$ROOT" ]; then
    usermod -p "$ROOT" root
    echo "root has the password of your old server again, not restore-me."
fi

if [ -n "$PEER" ] && [ "$(hostname -s)" != "$NAME" ]; then
    # Its place in the cluster goes by name. This server is still empty, so that can change.
    DOMAIN="$(hostname -d)"
    sed -i "s/\b$(hostname -s)\b/$NAME/g" /etc/hosts
    hostnamectl set-hostname "$NAME"
    echo "$NAME${DOMAIN:+.$DOMAIN}" > /etc/mailname
fi

if [ -d "/sys/class/net/$LAN/bridge" ] && ip -4 -o addr show dev "$LAN" | grep -F " $ADDRESS " >/dev/null &&
    { [ "$MODEM_HERE" = no ] || [ -d "/sys/class/net/$WAN/bridge" ]; }; then
    step "The networks are there already"
else
    step "The networks"
    for p in "${PORTS[@]}"; do ip link set "$p" up; done
    if [ -z "$SWITCH" ]; then
        echo "Plug in the switch, switched on. No other cables: if the modem's is in, pull it out."
        cables 1
        SWITCH="$CABLES"
    fi
    if [ "$MODEM_HERE" = yes ]; then
        [ "${#PORTS[@]}" -ge 2 ] || die "This server needs two network ports: the switch and the modem."
        echo "The switch is on $SWITCH. Now plug in the modem too, switched on."
        cables 2
        MODEM="$(grep -vxF "$SWITCH" <<< "$CABLES")"
        echo "The modem is on $MODEM."
    fi
    [ -e "$NET.before-lab" ] || cp "$NET" "$NET.before-lab"
    cat > "$NET" <<TXT
auto lo
iface lo inet loopback

iface $SWITCH inet manual

auto $LAN
iface $LAN inet static
	address $ADDRESS
	gateway $GATEWAY
	bridge-ports $SWITCH
	bridge-stp off
	bridge-fd 0
	bridge-vlan-aware yes
	bridge-vids 2-4094

source /etc/network/interfaces.d/*
TXT
    [ "$MODEM_HERE" = no ] || cat >> "$NET" <<TXT

iface $MODEM inet manual

auto $WAN
iface $WAN inet manual
	bridge-ports $MODEM
	bridge-stp off
	bridge-fd 0
	# The host itself stays off the modem's side, or the internet could reach it.
	post-up echo 1 > /proc/sys/net/ipv6/conf/$WAN/disable_ipv6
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

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE SERVER THAT STILL WORKS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

if [ -n "$PEER" ] && ! grep "name: $PEER\$" /etc/pve/corosync.conf >/dev/null 2>&1; then
    step "Joining $PEER"
    # The backup knows its key, so nobody can pretend to be it.
    KEY="$(open "data/proxmox-$PEER.tgz.enc" | tar -xzO "etc/pve/nodes/$PEER/ssh_known_hosts" 2>/dev/null |
        sed -n "s/^$PEER /$PEER_IP /p" || true)"
    mkdir -p /root/.ssh
    if [ -n "$KEY" ]; then
        ssh-keygen -R "$PEER_IP" >/dev/null 2>&1 || true
        echo "$KEY" >> /root/.ssh/known_hosts
    fi
    [ -e /root/.ssh/id_rsa ] || ssh-keygen -q -t rsa -b 4096 -N "" -f /root/.ssh/id_rsa
    # One login for all of it.
    LINE="$(mktemp -u)"
    there() { ssh -o ControlMaster=auto -o ControlPath="$LINE" -o ControlPersist=900 "root@$PEER_IP" "$@"; }
    echo "This asks for root's own password on $PEER."
    there true || die "Can't log in on $PEER. Do the same again: restore, or /mnt/go"
    # Certificates are only good with the right time.
    date -s "@$(there date +%s)" >/dev/null
    # The number and name of each of its containers and VMs. What is moved is known here, and not in
    # the backup.
    guests() {
        # shellcheck disable=SC2016  # the other server fills these in
        there 'for f in /etc/pve/nodes/'"$1"'/lxc/*.conf /etc/pve/nodes/'"$1"'/qemu-server/*.conf; do
            [ -e "$f" ] || continue
            echo "$(basename "$f" .conf) $(sed -n "/^\[/q; s/^\(hostname\|name\): //p" "$f")"
        done'
    }
    # After an earlier try that stopped halfway, it is no longer listed there.
    [ -s .lost ] || guests "$NAME" > .lost
    echo
    echo "$NAME does not answer. It had: $(cut -d ' ' -f 2 .lost | paste -sd , | sed 's/,/, /g')"
    grep '^on ' .hosts | while read -r _ name _; do
        echo "$name still works. It has: $(guests "$name" </dev/null | cut -d ' ' -f 2 | paste -sd , | sed 's/,/, /g')"
    done
    echo
    echo "This server takes the place of $NAME. What works is left alone."
    echo "If $NAME is only switched off, press Ctrl+C and switch it on. After this it may never be on your network again."
    sure "Type yes: "
    there sh -s "$NAME" <<'TXT' || die "$PEER could not let go of $NAME."
set -e
gone="$1"
# Without the one that is gone it may not have enough votes left to change anything.
pvecm status | grep '^Quorate: *Yes' >/dev/null || pvecm expected 1
for _ in $(seq 30); do
    ! touch /etc/pve/.lab-write 2>/dev/null || break
    sleep 1
done
rm /etc/pve/.lab-write
if [ -d "/etc/pve/nodes/$gone" ]; then
    (umask 077 && tar -C /etc/pve/nodes -czf "/root/$gone-settings.tgz" "$gone")
fi
! grep "name: $gone\$" /etc/pve/corosync.conf >/dev/null || pvecm delnode "$gone"
rm -rf "/etc/pve/nodes/$gone"
TXT
    there 'cat >> /etc/pve/priv/authorized_keys' < /root/.ssh/id_rsa.pub
    pvecm add "$PEER_IP" --use_ssh 1 --votes "$VOTES" --link0 "${ADDRESS%/*}"
    ssh -o ControlPath="$LINE" -O exit "root@$PEER_IP" 2>/dev/null || true
    echo "Waiting for the cluster"
    for _ in $(seq 60); do
        ! pvecm status 2>/dev/null | grep '^Quorate: *Yes' >/dev/null || break
        sleep 2
    done
    pvecm status | grep '^Quorate: *Yes' >/dev/null || die "This server joined $PEER, but they do not agree yet."
fi

# From here on, pct also reaches containers on another host of the cluster.
mkdir -p .bin
for name in pct qm on-host; do ln -sf ../rebuild/any-host ".bin/$name"; done
chmod 755 rebuild/any-host
export PATH="$PWD/.bin:$PATH"

# The server that still works can have a newer backup than the stick.
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
if [ -n "$PEER" ] && pct status "$SYNCTHING_CTID" 2>/dev/null | grep running >/dev/null; then
    step "Looking for a newer backup on $PEER"
    # shellcheck disable=SC2016  # the container fills these in
    pct exec "$SYNCTHING_CTID" -- sh -c '
        cd "$1" 2>/dev/null || { tar -T /dev/null -cf -; exit; }
        find . -type f ! -name ".*" ! -name "*.new" ! -path "*/.st*" -newermt "@$2" -print0 |
            tar --null -T - -cf -' sh /srv/syncthing/InfraBackup \
        "$(stat -c %Y infra-backup.tgz)" </dev/null | tar --ignore-zeros --no-same-owner -xvf - | sed 's/^/  /'
    tar -xzf infra-backup.tgz
fi

# The schedule of Proxmox's own backups.
if [ ! -s /etc/pve/jobs.cfg ]; then
    JOBS="$(open "data/proxmox-$NAME.tgz.enc" | tar -xzO etc/pve/jobs.cfg 2>/dev/null || true)"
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
