#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   infra-backup.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Copies the infra repo and its encrypted state to the folder
#              Restic backs up. It also keeps what git can't hold for the
#              containers in rebuild/: their keys, zones and lists. That part
#              is encrypted with the state passphrase before it is written
#              anywhere.
#
#   Runs as:   root, on the Proxmox host, nightly before Restic's 2:00 AM job.
#              install.sh puts it in /usr/local/sbin/infra-backup.
#
#   Usage:     infra-backup
#              Options: CTID=106  SYNCTHING_CTID=204  DEST=/srv/syncthing/InfraBackup
#
#   Returns:   0 on success. 1 when a part was not backed up; the rest still
#              is.
#
#   Known limitations
#     - The logins in /etc/lab are left out on purpose; they live in your
#       password manager.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail

CTID="${CTID:-106}"
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
DEST="${DEST:-/srv/syncthing/InfraBackup}"
PATH="/usr/local/lib/lab/bin:$PATH" # pct also reaches containers on another host

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAILED=0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SMALL HELPERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | failed | ###
### ---------- ###
# Notes that a part was not backed up. The rest goes on.
failed() {
    echo "$1" >&2
    FAILED=1
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | data | ###
### -------- ###
# Backs up folders of a container: name, container ID, folders. SKIP holds
# more to leave out, one pattern on each line.
data() {
    local name="$1" ct="$2"
    shift 2
    # tar answers 1 when a file changed while it was read. The next night catches that one.
    pct exec "$ct" -- env SKIP="${SKIP:-}" bash -c '
        for p; do [ ! -e "$p" ] || echo "${p#/}"; done |
            tar -C / --exclude=data/logs --exclude=data/database.sqlite* \
                -X <(printf %s "${SKIP:-}") -czf - -T - || [ $? = 1 ]' data "$@" |
        keep "$name"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | keep | ###
### -------- ###
# Encrypts what comes in and keeps it under a name. The old copy is only
# replaced once the new one opens.
keep() {
    pct exec "$CTID" -- runuser -u lab -- bash -c '
        set -euo pipefail
        umask 077
        mkdir -p /var/lib/lab/data
        cd /var/lib/lab/data
        pass() {
            python3 -Ic "import json
print(json.load(open(\"/etc/lab/secrets.json\"))[\"state_passphrase\"])"
        }
        how="-aes-256-cbc -pbkdf2 -iter 600000"
        openssl enc $how -pass file:<(pass) -out "$1.new"
        openssl enc -d $how -pass file:<(pass) -in "$1.new" | tar -tz | grep -v "/$" >/dev/null
        mv "$1.new" "$1.tgz.enc"' data "$1"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE DATA OF THE CONTAINERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# rndc sync writes changes BIND still holds in memory to the zone files.
pct exec 104 -- rndc sync -clean >/dev/null 2>&1 || true
data dns 104 /etc/bind /etc/default/named /etc/dns-sync /var/lib/bind /var/cache/bind \
    /var/lib/dns-sync ||
    failed "The data of dns (104) was not backed up. Yesterday's copy stays."

# A whole copy of its database, because the live one can change while it is read. The logs stay
# out: they are hundreds of megabytes.
{ pct exec 201 -- python3 -Ic 'import os, sqlite3
os.umask(0o077)
new = sqlite3.connect("/data/database.copy")
sqlite3.connect("file:/data/database.sqlite?mode=ro", uri=True).backup(new)
new.close()' &&
    data nginxproxymanager 201 /data /etc/letsencrypt; } ||
    failed "The data of nginxproxymanager (201) was not backed up. Yesterday's copy stays."
pct exec 201 -- rm -f /data/database.copy || true

# Your own additions, from local/. They can use data and set FAILED.
[ ! -e /usr/local/lib/lab/infra-backup-local.sh ] ||
    . /usr/local/lib/lab/infra-backup-local.sh

pct exec "$CTID" -- runuser -u lab -- lab firewall-copy | keep opnsense ||
    failed "OPNsense's settings were not backed up. Yesterday's copy stays."

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE REPO
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# The lock waits for a running job, so the copy is never half of a change.
pct exec "$CTID" -- flock -w 1200 /var/lib/lab/lock bash -c '
    set -e
    d=$(mktemp -d)
    trap "rm -rf $d" EXIT
    runuser -u lab -- git -C /opt/homelab-private bundle create - --all \
        > "$d/homelab-private.bundle" 2>/dev/null
    cp -r /var/lib/lab/state /var/lib/lab/runs /opt/homelab-private/rebuild "$d/"
    [ ! -e /var/lib/lab/data ] || cp -rp /var/lib/lab/data "$d/"
    [ ! -e /var/lib/lab/status.json ] || cp /var/lib/lab/status.json "$d/"
    tar -C "$d" -czf /root/infra-backup.tgz $(ls "$d")'
pct pull "$CTID" /root/infra-backup.tgz "$TMP/infra-backup.tgz"
pct exec "$CTID" -- rm /root/infra-backup.tgz
tar -tzf "$TMP/infra-backup.tgz" | grep -x homelab-private.bundle >/dev/null

pct exec "$SYNCTHING_CTID" -- mkdir -p "$DEST"
pct push "$SYNCTHING_CTID" "$TMP/infra-backup.tgz" "$DEST/infra-backup.tgz.new"
pct exec "$SYNCTHING_CTID" -- mv "$DEST/infra-backup.tgz.new" "$DEST/infra-backup.tgz"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# OPNSENSE'S IMAGE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# OPNsense's image goes next to it, because a new host has no internet before OPNsense runs.
if IMAGE="$(CTID="$CTID" /usr/local/lib/lab/opnsense.py image)"; then
    NAME="$(basename "$IMAGE")"
    if ! pct exec "$SYNCTHING_CTID" -- test -e "$DEST/$NAME.sha256"; then
        pct push "$SYNCTHING_CTID" "$IMAGE" "$DEST/$NAME"
        pct push "$SYNCTHING_CTID" "$IMAGE.sha256" "$DEST/$NAME.sha256"
        pct exec "$SYNCTHING_CTID" -- find "$DEST" -maxdepth 1 \
            -name 'OPNsense-*-nano-amd64.img.bz2*' ! -name "$NAME*" -delete
    fi
else
    failed "OPNsense's image was not added to the backup."
fi
exit "$FAILED"
