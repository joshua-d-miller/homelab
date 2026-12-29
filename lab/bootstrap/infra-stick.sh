#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   infra-stick.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   Makes a USB stick that brings everything back on an empty
#              server without a network: Proxmox's own installer, and next to
#              it the InfraBackup folder, encrypted with the state passphrase.
#
#   Runs as:   root, on a Proxmox host, as infra-stick. infra-backup runs the
#              refresh every night when the stick is plugged in.
#
#   Usage:     infra-stick make /dev/sdX   Erases the stick and fills it.
#              infra-stick refresh         Copies what is new onto it.
#
#   Returns:   0 on success, or when no stick is plugged in for a refresh.
#
#   Known limitations
#     - The server must start from its own disk first. Set that in its
#       firmware before the stick stays in it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-29 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail

CTID="${CTID:-106}"
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
SOURCE=/srv/syncthing/InfraBackup
ISOS="${ISOS:-https://enterprise.proxmox.com/iso}"
HERE="$(dirname "$(readlink -f "$0")")"
PATH="/usr/local/lib/lab/bin:$PATH" # pct also reaches containers on another host

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SMALL HELPERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf '%s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | pass | ###
### -------- ###
# The state passphrase, from the page's logins.
pass() {
    pct exec "$CTID" -- python3 -Ic 'import json
print(json.load(open("/etc/lab/secrets.json"))["state_passphrase"])' </dev/null
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# REFRESH
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ----------- ###
### | refresh | ###
### ----------- ###
# Makes the stick hold what the InfraBackup folder holds. A file that did not
# change since the last time is left alone.
refresh() {
    local at name when size word new=0
    [ -e /dev/disk/by-label/LAB ] || return 0
    word="$(pass)"
    [ -n "$word" ] || die "The page has no state passphrase"
    at="$(mktemp -d)"
    # shellcheck disable=SC2064
    trap "umount '$at' 2>/dev/null; rmdir '$at'" EXIT
    mount -o noatime /dev/disk/by-label/LAB "$at"
    install -m 755 "$HERE/go.sh" "$at/go"
    mkdir -p "$at/InfraBackup"
    find "$at/InfraBackup" -name '*.new' -delete
    pct exec "$SYNCTHING_CTID" -- find "$SOURCE" -type f ! -name '.*' ! -name '*.new' ! -path '*/.st*' \
        -printf '%Ts %s %P\n' </dev/null > "$at/list"
    grep -q ' infra-backup.tgz$' "$at/list" || die "There is no backup yet. Run infra-backup first"
    # What is gone there goes here too, before anything needs the room.
    (cd "$at/InfraBackup" && find . -type f -name '*.enc' -printf '%P\n') | while read -r name; do
        cut -d ' ' -f 3- "$at/list" | grep -xF "${name%.enc}" >/dev/null || rm "$at/InfraBackup/$name"
    done
    while read -r when size name; do
        [ "$(stat -c %Y "$at/InfraBackup/$name.enc" 2>/dev/null)" != "$when" ] || continue
        [ "$(df --output=avail -B1 "$at" | tail -n 1)" -gt $((size + 1048576)) ] ||
            die "The USB stick is too small for $name ($((size / 1048576)) MB). Use a bigger one"
        mkdir -p "$(dirname "$at/InfraBackup/$name")"
        pct exec "$SYNCTHING_CTID" -- cat "$SOURCE/$name" </dev/null |
            openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:"<(printf %s "$word") \
                -out "$at/InfraBackup/$name.enc.new"
        touch -d "@$when" "$at/InfraBackup/$name.enc.new"
        mv "$at/InfraBackup/$name.enc.new" "$at/InfraBackup/$name.enc"
        new=$((new + 1))
    done < "$at/list"
    rm "$at/list"
    sync -f "$at"
    # Read back from the stick itself, not from memory.
    echo 3 > /proc/sys/vm/drop_caches
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "file:"<(printf %s "$word") \
        -in "$at/InfraBackup/infra-backup.tgz.enc" | tar -tz >/dev/null ||
        die "The backup on the USB stick can't be read back. The stick may be broken"
    echo "The USB stick is up to date ($new files are new)"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MAKE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | make | ###
### -------- ###
# Erases a USB stick and puts the installer and the backup on it.
make() {
    local disk part line sum iso got answer
    disk="$(readlink -f "${1:-}")"
    [ "$(lsblk -dno TYPE,TRAN "$disk" 2>/dev/null | xargs)" = "disk usb" ] ||
        die "Name a whole USB stick, such as /dev/sdb. These are plugged in:
$(lsblk -dno PATH,SIZE,MODEL,TRAN | grep 'usb$' || echo "  none")"
    ! lsblk -no MOUNTPOINT "$disk" | grep . >/dev/null || die "$disk is in use"
    lsblk -o PATH,SIZE,MODEL,FSTYPE,LABEL "$disk"
    read -rp "Everything on this stick is erased. Type yes: " answer
    [ "$answer" = yes ] || die "Nothing was changed."

    line="$(curl -fsS "$ISOS/SHA256SUMS" | grep -E ' proxmox-ve_[0-9.]+-[0-9]+\.iso$' | sort -V -k 2 | tail -n 1)"
    read -r sum iso <<< "$line"
    [ -n "$iso" ] || die "Proxmox's list of installers can't be read"
    echo "Writing $iso (almost 2 GB)"
    wipefs -aq "$disk"
    got="$(curl -fS# "$ISOS/$iso" | tee "$disk" | sha256sum | cut -d ' ' -f 1)"
    if [ "$got" != "$sum" ]; then
        wipefs -aqf "$disk"
        die "The download was damaged. Run this again."
    fi
    sync "$disk"
    # The installer keeps its own partitions. The rest of the stick becomes one for the backup.
    sgdisk -e "$disk" >/dev/null
    sgdisk -n 0:0:0 -t 0:8300 -c 0:LAB "$disk" >/dev/null
    blockdev --rereadpt "$disk"
    udevadm settle
    part="$(lsblk -no PATH,PARTLABEL "$disk" | awk '$2 == "LAB" {print $1}')"
    [ -b "$part" ] || die "The partition for the backup was not made"
    mkfs.ext4 -qF -L LAB "$part"
    udevadm trigger --settle "$part"
    refresh
    echo "Done. Start a new server from it, install Proxmox, log in and type:
  mount LABEL=LAB /mnt
  /mnt/go"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

command -v pct >/dev/null || die "Run this on the Proxmox host."
case "${1:-}" in
make) make "${2:-}" ;;
refresh) refresh ;;
*) die "Usage: infra-stick make /dev/sdX, or infra-stick refresh" ;;
esac
