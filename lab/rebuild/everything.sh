#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   everything.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Brings the whole network back on a new, empty Proxmox host:
#              OPNsense, what was copied whole, the page, everything the page
#              can build and check itself, and Syncthing's folders.
#
#   Runs as:   root, on the new Proxmox host, in the InfraBackup folder that
#              came out of the offsite backup.
#
#   Usage:     tar -xzf infra-backup.tgz && rebuild/everything.sh
#              CTID=106 SYNCTHING_CTID=204 STORAGE=local-lvm can be changed.
#
#   Returns:   0 on success. Non-zero with the reason if a part fails. Run it
#              again after you fixed that: what is there already is left alone.
#
#   Known limitations
#     - What was copied whole is as old as the copy, a week at most.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
# So it never stops without a word.
trap 'echo "Stopped at line $LINENO of $0" >&2' ERR
# Ctrl+C reaches the program that is running, and this would go on with the next part.
trap 'exit 130' INT

CTID="${CTID:-106}"
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
STORAGE="${STORAGE:-local-lvm}"
DEST=/srv/syncthing/InfraBackup
cd "$(dirname "$(readlink -f "$0")")/.."
LEFT=()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MESSAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf '%s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | step | ###
### -------- ###
# Prints the title of the next step.
step() { printf '\n== %s\n' "$1"; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE FIREWALL
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

command -v pct >/dev/null || die "Run this on the Proxmox host."
[ -e homelab-private.bundle ] || die "First unpack infra-backup.tgz here: tar -xzf infra-backup.tgz"
read -r FIREWALL LAN WAN < <(python3 -Ic 'import json
v = json.load(open("rebuild/opnsense.json"))
print(v["id"], v["lan_bridge"], v["wan_bridge"])')
NEED=("$LAN")
qm status "$FIREWALL" >/dev/null 2>&1 || NEED+=("$WAN")
for bridge in "${NEED[@]}"; do
    [ -d "/sys/class/net/$bridge/bridge" ] ||
        die "This host has no network $bridge yet. Make it under Network, press Apply Configuration, and run this again."
done
[ "$(cat "/sys/class/net/$LAN/bridge/vlan_filtering")" = 1 ] ||
    die "$LAN is not VLAN aware yet. Tick that under Network, press Apply Configuration, and run this again."
if qm status "$FIREWALL" >/dev/null 2>&1; then
    step "OPNsense is there already"
else
    step "OPNsense"
    rebuild/opnsense.py rebuild real
fi
step "Waiting for the internet"
for _ in $(seq 60); do
    getent hosts github.com >/dev/null && break
    sleep 5
done
getent hosts github.com >/dev/null ||
    die "There is no internet yet. Restart the modem, then run this again."
# A new server's clock can be hours off, and then no signature or certificate is good.
if command -v chronyc >/dev/null; then
    step "Setting the clock"
    chronyc refresh >/dev/null || true
    if chronyc waitsync 24 1 0 5 >/dev/null; then
        date
    else
        echo "No time server answers. It is now $(date). If that is wrong, stop this with Ctrl+C,"
        echo "set it with: date -s 'YYYY-MM-DD HH:MM', and run this again."
    fi
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHAT WAS COPIED WHOLE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

for file in images/*.tar images/*.vma; do
    [ -e "$file" ] || continue
    name="$(basename "${file%.*}")"
    id="${name%%-*}"
    tool=pct
    [ "${file##*.}" = tar ] || tool=qm
    if "$tool" status "$id" >/dev/null 2>&1; then
        echo "$name is there already"
        continue
    fi
    step "$name"
    # Proxmox only takes a VM from a file with a name of its own kind, but from stdin always.
    if [ "$tool" = pct ]; then
        pct restore "$id" "$PWD/$file" --storage "$STORAGE" >/dev/null
    else
        qmrestore - "$id" --storage "$STORAGE" < "$file" >/dev/null
    fi || { LEFT+=("$name was not restored"); continue; }
    # A radio or USB stick can have another name on a new server.
    "$tool" start "$id" || LEFT+=("$name is back but does not start. See: $tool start $id")
    # Its folders were left out of the copy. This asks for them further on.
    [ "$id" != "$SYNCTHING_CTID" ] ||
        pct exec "$id" -- sh -c 'mkdir -p "$1" && : > "$1/.refill"' note "$DEST" ||
        LEFT+=("Syncthing's folders are not back")
done

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE PAGE, AND WHAT IT BUILDS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# One that an earlier try left half done is made again.
if [ -e .infra-unfinished ] && pct status "$CTID" >/dev/null 2>&1; then
    step "Removing the half-made page"
    pct stop "$CTID" 2>/dev/null || true
    pct destroy "$CTID" --purge 1
fi
if pct status "$CTID" >/dev/null 2>&1; then
    step "The page is there already"
    # The page builds its containers from this. A new one gets it by itself.
    if ! pveam list local | grep 'debian-13-standard.*amd64' >/dev/null; then
        pveam update >/dev/null
        pveam download local "$(pveam available --section system |
            awk '$2 ~ /^debian-13-standard.*amd64/ {print $2}' | sort -V | tail -n 1)" >/dev/null
    fi
    # It still works on another host, and this is the one it does its work through.
    MAIN="$(pct exec "$CTID" -- python3 -Ic 'import json
print(json.load(open("/opt/homelab-private/config/settings.json"))["proxmox_host"])')"
    if [ ! -e /usr/local/sbin/lab-remote ] && ip -4 -o addr show | grep -F " $MAIN/" >/dev/null; then
        step "This host's part of the page"
        rm -rf page-code
        mkdir page-code
        pct exec "$CTID" -- tar -C /opt/homelab-private -cf - . | tar -C page-code -xf -
        CTID="$CTID" page-code/bootstrap/install.sh
        rm -rf page-code
    fi
else
    step "The page"
    : > .infra-unfinished
    command -v git >/dev/null || { apt-get update -qq && apt-get install -y -qq git >/dev/null; }
    rm -rf homelab-private
    git -c init.defaultBranch=main clone -q homelab-private.bundle homelab-private
    CTID="$CTID" RESTORE="$PWD/infra-backup.tgz" homelab-private/bootstrap/install.sh
    rm .infra-unfinished
fi

### ---------- ###
### | unhalf | ###
### ---------- ###
# Removes what an earlier try left half built, because the power went or it could not be cleaned
# up. That job then waits for an answer. Everything is compared with the code further on, so the
# job itself can go.
unhalf() {
    while read -r id name; do
        [ -n "$id" ] || continue
        [ "$(pct config "$id" 2>/dev/null | sed -n 's/^hostname: //p')" = "$name" ] || continue
        step "Removing the half-built $name"
        pct destroy "$id" --purge 1 --force 1 </dev/null
    done < <(pct exec "$CTID" -- lab half-built </dev/null)
    pct exec "$CTID" -- lab half-built clear >/dev/null || true
}
unhalf

# What was on the lost host comes back on this one, also if it was moved there just before.
if [ -s .lost ]; then
    # shellcheck disable=SC2046  # numbers
    pct exec "$CTID" -- lab belongs "$(hostname -s)" $(cut -d ' ' -f 1 .lost) </dev/null
fi

# Syncthing first: the page reads what is too big for its own backup from there, and so does the
# next backup.
if [ -e data/syncthing.tgz.enc ] && grep -q '"syncthing"' rebuild/recipes.json &&
    ! pct status "$SYNCTHING_CTID" >/dev/null 2>&1; then
    step "Syncthing"
    { yes yes || true; } |
        pct exec "$CTID" -- env PYTHONUNBUFFERED=1 lab job rebuild-container container=syncthing ||
        LEFT+=("Syncthing is not back. Run this again")
fi
if pct status "$SYNCTHING_CTID" 2>/dev/null | grep running >/dev/null; then
    step "Putting this backup back in $SYNCTHING_CTID"
    pct exec "$SYNCTHING_CTID" -- mkdir -p "$DEST"
    # The cat takes the padding at the end, or the first tar can fail on a closed pipe.
    tar -cf - --exclude=./homelab-private . |
        pct exec "$SYNCTHING_CTID" -- sh -c \
            'tar -C "$1" --no-same-owner --skip-old-files -xf - && cat > /dev/null' sh "$DEST"
fi

step "Everything else, from the code"
# Twice: the first brings the containers back, the proxy too. Only then can the page reach the rest.
# With the passphrase from the USB stick's script, nobody has to answer.
MATCH=(pct exec "$CTID" -- env PYTHONUNBUFFERED=1 lab job match-all)
SAID="$(mktemp)"
for _ in 1 2; do
    unhalf
    OK=1
    if [ -n "${STATE_PASSPHRASE:-}" ]; then
        { yes yes || true; } | "${MATCH[@]}" 2>&1 | tee "$SAID" || OK=
    else
        "${MATCH[@]}" 2>&1 | tee "$SAID" || OK=
    fi
done
if [ -z "$OK" ] && ! grep -x "Everything matches the code" "$SAID" >/dev/null; then
    LEFT+=("The page could not put everything back: see above. Run this again")
fi
rm "$SAID"

if pct status "$SYNCTHING_CTID" 2>/dev/null | grep running >/dev/null; then
    step "Syncthing's folders, from the offsite backup. This can take long"
    # The page's helper is only on the main host.
    HELPER=()
    if [ ! -e /usr/local/sbin/lab-remote ]; then
        for host in $(python3 -Ic 'import json
print(*json.load(open("/etc/pve/.members"))["nodelist"])'); do
            ! on-host "$host" test -e /usr/local/sbin/lab-remote </dev/null || HELPER=(on-host "$host")
        done
    fi
    "${HELPER[@]}" env SSH_ORIGINAL_COMMAND="sync refill" /usr/local/sbin/lab-remote ||
        LEFT+=("Syncthing's folders are not back. Run this again")
fi
# What was on the lost host and is in no backup.
while read -r id name; do
    pct status "$id" >/dev/null 2>&1 || qm status "$id" >/dev/null 2>&1 ||
        echo "Note: $name ($id) is not back, because the backup has neither a recipe nor a copy of it."
done < <(cat .lost 2>/dev/null)
if [ "${#LEFT[@]}" -gt 0 ]; then
    step "Not everything is back"
    printf '%s\n' "${LEFT[@]}"
    exit 1
fi
step "Everything is back. A last look"
pct exec "$CTID" -- lab check ||
    echo "Everything is back, but look at the FAIL and ???? lines above. A new server has no backups yet."
