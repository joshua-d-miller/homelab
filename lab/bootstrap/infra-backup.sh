#!/usr/bin/env bash
# Copy the infra repo and its encrypted state to the folder Restic backs up.
# Runs as: root, on the Proxmox host, nightly before Restic's 2:00 AM job.
# The logins in /etc/lab are left out on purpose; they live in your password manager.
set -euo pipefail

CTID="${CTID:-106}"
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
DEST="${DEST:-/srv/syncthing/InfraBackup}"

TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
# The lock waits for a running job, so the copy is never half of a change.
pct exec "$CTID" -- flock -w 1200 /var/lib/lab/lock bash -c '
    set -e
    d=$(mktemp -d); trap "rm -rf $d" EXIT
    runuser -u lab -- git -C /opt/homelab-private bundle create - --all > "$d/homelab-private.bundle" 2>/dev/null
    cp -r /var/lib/lab/state /var/lib/lab/runs "$d/"
    [ ! -e /var/lib/lab/status.json ] || cp /var/lib/lab/status.json "$d/"
    tar -C "$d" -czf /root/infra-backup.tgz $(ls "$d")'
pct pull "$CTID" /root/infra-backup.tgz "$TMP/infra-backup.tgz"
pct exec "$CTID" -- rm /root/infra-backup.tgz
tar -tzf "$TMP/infra-backup.tgz" | grep -x homelab-private.bundle >/dev/null

pct exec "$SYNCTHING_CTID" -- mkdir -p "$DEST"
pct push "$SYNCTHING_CTID" "$TMP/infra-backup.tgz" "$DEST/infra-backup.tgz.new"
pct exec "$SYNCTHING_CTID" -- mv "$DEST/infra-backup.tgz.new" "$DEST/infra-backup.tgz"
