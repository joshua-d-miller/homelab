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
#              server without a network: Proxmox's own installer, which needs
#              one key press, and next to it the InfraBackup folder, encrypted
#              with the state passphrase.
#
#   Runs as:   root, on a Proxmox host, as infra-stick. infra-backup runs the
#              refresh every night when the stick is plugged in.
#
#   Usage:     infra-stick make /dev/sdX   Erases the stick and fills it.
#              With yes behind it, it does not ask.
#              infra-stick refresh         Copies what is new onto it.
#
#   Returns:   0 on success, or when no stick is plugged in for a refresh.
#
#   Known limitations
#     - The server must start from its own disk first. Set that in its
#       firmware before the stick stays in it. If it does start from the
#       stick, it waits in the menu and erases nothing.
#     - It installs on an NVMe or SATA disk. For another one, pick the
#       graphical installer in the menu.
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
# change since the last time is left alone. After make it is told which stick,
# as there can be two.
refresh() {
    local at name when size word new=0 part="${1:-/dev/disk/by-label/LAB}"
    [ -e "$part" ] || return 0
    word="$(pass)"
    [ -n "$word" ] || die "The page has no state passphrase"
    at="$(mktemp -d)"
    # shellcheck disable=SC2064
    trap "umount '$at' 2>/dev/null; rmdir '$at'" EXIT
    mount -o noatime "$part" "$at"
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

### ---------- ###
### | answer | ###
### ---------- ###
# What the installer would ask: this host's name, address and time zone. The
# password is only for the first login. The restore puts the real one back.
answer() {
    local name zone country keys address gateway
    name="$(hostname -f)"
    [[ "$name" = *.* ]] || name="$(hostname -s).home.arpa"
    zone="$(timedatectl show -p Timezone --value)"
    country="$(awk -v z="$zone" '$3 == z {print tolower($1); exit}' /usr/share/zoneinfo/zone.tab)"
    keys="$(sed -n 's/^XKBLAYOUT="\?\([a-z]*\).*/\1/p' /etc/default/keyboard)"
    case "$keys" in
    us) keys=en-us ;;
    gb) keys=en-gb ;;
    de | dk | es | fi | fr | hu | is | it | jp | lt | mk | nl | no | pl | pt | se | si | tr) ;;
    *) keys=en-us ;;
    esac
    address="$(ip -4 -o addr show dev vmbr0 | awk '{print $4; exit}')"
    gateway="$(ip -4 route show default | awk '{print $3; exit}')"
    cat <<TXT
[global]
keyboard = "$keys"
country = "${country:-us}"
fqdn = "$name"
mailto = "root@$name"
timezone = "$zone"
root-password = "restore-me"

[network]
source = "from-answer"
cidr = "$address"
gateway = "$gateway"
dns = "$gateway"
filter.ID_NET_NAME = "*"

[disk-setup]
filesystem = "ext4"
filter-match = "any"
filter.DEVNAME = "/dev/nvme*"
filter.ID_BUS = "ata"

[first-boot]
source = "from-iso"
ordering = "before-network"
TXT
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | installer | ###
### ------------- ###
# Prints the name of a file with Proxmox's newest installer, set to install by
# itself after one key press.
installer() {
    local line sum iso
    { command -v proxmox-auto-install-assistant && command -v xorriso; } >/dev/null ||
        { apt-get update -qq && DEBIAN_FRONTEND=noninteractive \
            apt-get install -y -qq proxmox-auto-install-assistant xorriso; } >/dev/null ||
        die "Proxmox's install assistant can't be added. See the message above."
    line="$(curl -fsS "$ISOS/SHA256SUMS" | grep -E ' proxmox-ve_[0-9.]+-[0-9]+\.iso$' | sort -V -k 2 | tail -n 1)"
    read -r sum iso <<< "$line"
    [ -n "$iso" ] || die "Proxmox's list of installers can't be read"
    [ "$(df --output=avail -B1 "$WORK" | tail -n 1)" -gt 5000000000 ] ||
        die "This host needs 5 GB free in $WORK for a moment"
    echo "Downloading $iso (almost 2 GB)" >&2
    curl -fsS -o "$WORK/$iso" "$ISOS/$iso"
    echo "$sum  $WORK/$iso" | sha256sum -c --quiet >&2 || die "The download was damaged. Run this again."
    answer > "$WORK/answer.toml"
    cat > "$WORK/first-boot" <<'TXT'
#!/bin/sh
cat > /usr/local/sbin/restore <<'GO'
#!/bin/sh
mountpoint -q /mnt || mount LABEL=LAB /mnt || { echo "Plug in the USB stick first."; exit 1; }
exec /mnt/go
GO
chmod 755 /usr/local/sbin/restore
# It was installed with your main server's address, and that one may still be on.
cat > /etc/network/interfaces <<'NET'
auto lo
iface lo inet loopback
NET
printf '\nTo bring everything back, plug in the USB stick and type: restore\n\n' > /etc/motd
TXT
    proxmox-auto-install-assistant prepare-iso "$WORK/$iso" --fetch-from iso \
        --answer-file "$WORK/answer.toml" --on-first-boot "$WORK/first-boot" \
        --tmp "$WORK" --output "$WORK/ready.iso" >&2
    rm "$WORK/$iso"
    # Two changes in Proxmox's menu, each as long as what was there. It would start the installer
    # after 10 seconds, and that erases the disk: this one waits. And it would only offer that if it
    # sees a file that, on a USB stick in a UEFI machine, it can't see.
    python3 -Ic 'import mmap, sys
with open(sys.argv[1], "r+b") as f, mmap.mmap(f.fileno(), 0) as m:
    for old, new in (
        (b"    set timeout=10\n", b"    set timeout=-1\n"),
        (b"if [ -f auto-installer-mode.toml ]", b"if [ -f auto-installer-capable ]  "),
    ):
        at = m.find(old)
        if at < 0 or m.find(old, at + 1) >= 0 or len(old) != len(new):
            sys.exit("The installer has another menu than expected, so the stick was not made")
        m[at : at + len(old)] = new' "$WORK/ready.iso"
    echo "$WORK/ready.iso"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | make | ###
### -------- ###
# Erases a USB stick and puts the installer and the backup on it.
make() {
    local disk part iso start at yes="${2:-}"
    disk="$(readlink -f "${1:-}")"
    [ "$(lsblk -dno TYPE,TRAN "$disk" 2>/dev/null | xargs)" = "disk usb" ] ||
        die "Name a whole USB stick, such as /dev/sdb. These are plugged in:
$(lsblk -dno PATH,SIZE,MODEL,TRAN | grep 'usb$' || echo "  none")"
    ! lsblk -no MOUNTPOINT "$disk" | grep . >/dev/null || die "$disk is in use"
    lsblk -o PATH,SIZE,MODEL,FSTYPE,LABEL "$disk"
    [ -n "$yes" ] || read -rp "Everything on this stick is erased. Type yes: " yes
    [ "$yes" = yes ] || die "Nothing was changed."

    WORK="$(mktemp -d /var/tmp/infra-stick.XXXXXX)"
    trap 'rm -rf "$WORK"' EXIT
    iso="$(installer)"
    echo "Writing the stick"
    wipefs -aqf "$disk"
    dd if="$iso" of="$disk" bs=4M conv=fsync status=none
    # The rest of the stick becomes one partition for the backup. The installer is longer than its
    # own partitions say, so its size counts.
    start=$(($(stat -c %s "$iso") / 1048576 + 1))
    rm -rf "$WORK"
    sgdisk -e "$disk" >/dev/null
    sgdisk -n "0:${start}M:0" -t 0:8300 -c 0:LAB "$disk" >/dev/null
    # The system looks at a changed disk by itself, and until it is done nobody else may read it again.
    for _ in $(seq 10); do
        udevadm settle
        blockdev --rereadpt "$disk" 2>/dev/null && break
        sleep 1
    done
    udevadm settle
    part="$(lsblk -no PATH,PARTLABEL "$disk" | awk '$2 == "LAB" {print $1}')"
    [ -b "$part" ] || die "The partition for the backup was not made"
    mkfs.ext4 -qF -L LAB "$part"
    udevadm trigger --settle "$part"
    # The installer is still whole, seen as it sees itself.
    at="$(mktemp -d)"
    mount -t iso9660 -o ro "$disk" "$at" 2>/dev/null || die "The installer on the stick is damaged"
    umount "$at"
    rmdir "$at"
    refresh "$part"
    echo "The stick is ready. Start a new server from it, press Enter, and wait until it restarts.
Then log in as root with the password restore-me and type: restore"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

command -v pct >/dev/null || die "Run this on the Proxmox host."
case "${1:-}" in
make) make "${2:-}" "${3:-}" ;;
refresh) refresh ;;
*) die "Usage: infra-stick make /dev/sdX, or infra-stick refresh" ;;
esac
