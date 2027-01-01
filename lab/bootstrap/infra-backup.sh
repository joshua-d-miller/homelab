#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   infra-backup.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-29
#
#   Purpose:   Copies the infra repo and its encrypted state to the folder
#              Restic backs up. It also keeps what git can't hold for the
#              containers in rebuild/: their keys, zones and lists. That part
#              is encrypted with the state passphrase before it is written
#              anywhere. The same goes for the settings of the Proxmox hosts,
#              Omada, Tailscale, Syncthing and Kellex.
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
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
# The containers don't have every language, and would complain at every step.
export LC_ALL=C.UTF-8

CTID="${CTID:-106}"
SYNCTHING_CTID="${SYNCTHING_CTID:-204}"
DEST="${DEST:-/srv/syncthing/InfraBackup}"
PATH="/usr/local/lib/lab/bin:$PATH" # pct also reaches containers on another host

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
FAILED=0
: > "$TMP/failed"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SMALL HELPERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------- ###
### | failed | ###
### ---------- ###
# Notes that a part was not backed up. The rest goes on, and the page shows
# what is in this file.
failed() {
    echo "$1" | tee -a "$TMP/failed" >&2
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
### | also | ###
### -------- ###
# Like data, for a container that not everyone has: name, container ID,
# folders. Does nothing without that container.
also() {
    pct config "$2" >/dev/null 2>&1 || return 0
    data "$@" || failed "The settings of $1 ($2) were not backed up. Yesterday's copy stays."
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | live | ###
### -------- ###
# Like also, for a database that can't be copied while it runs: takes the
# folders out of a snapshot, which has every file from the same moment.
live() {
    local name="$1" ct="$2" host
    shift 2
    pct config "$ct" >/dev/null 2>&1 || return 0
    host="$(python3 -Ic 'import json, sys
print(json.load(open("/etc/pve/.vmlist"))["ids"][sys.argv[1]]["node"])' "$ct")"
    on-host "$host" vzdump "$ct" --stdout 1 --mode snapshot --compress 0 </dev/null 2>"$TMP/vzdump" |
        python3 -Ic 'import sys, tarfile
want, n = tuple("." + p for p in sys.argv[1:]), 0
with (
    tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as whole,
    tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as part,
):
    for m in whole:
        if m.name in want or m.name.startswith(tuple(w + "/" for w in want)):
            data = whole.extractfile(m) if m.isreg() or m.issparse() else None
            if data:  # one with holes comes out filled
                m.type, m.pax_headers = tarfile.REGTYPE, {}
            part.addfile(m, data)
            n += 1
sys.exit(not n)' "$@" | keep "$name" ||
        failed "The data of $name ($ct) was not backed up. Yesterday's copy stays. $(grep -m1 -i error "$TMP/vzdump" || true)"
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

# A container that a recipe can build goes into the code by itself, so it can come back. One that
# is in there keeps what it says.
{ yes yes || true; } |
    timeout 300 pct exec "$CTID" -- lab job copy-settings system=containers >/dev/null 2>&1 || true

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

live omada 101 /opt/tplink/EAPController/data

# The wall calendar: whole copies of its databases, and which version it runs. Its caches fill
# themselves again, and it keeps two weeks of its own copies that would only make this bigger.
if pct exec 206 -- test -e /opt/family-chalk-planner/data/chalkboard.db 2>/dev/null; then
    { pct exec 206 -- sh -c 'cd /opt/family-chalk-planner/data && umask 077 && rm -f ./*.db.copy &&
        git -c safe.directory="*" -C .. rev-parse HEAD > running-commit &&
        for file in *.db; do node --disable-warning=ExperimentalWarning -e "
            const { DatabaseSync } = require(\"node:sqlite\");
            new DatabaseSync(process.argv[1], { readOnly: true })
              .exec(\"VACUUM INTO \x27\" + process.argv[1] + \".copy\x27\");" "$file" || exit 1
        done' &&
        SKIP=$'data/*-cache\ndata/*.db\ndata/*.db-*\ndata/backup/*.db' \
            data chalkboard 206 /opt/family-chalk-planner/data; } ||
        failed "The data of chalkboard (206) was not backed up. Yesterday's copy stays."
    pct exec 206 -- sh -c 'cd /opt/family-chalk-planner/data && rm -f ./*.db.copy running-commit' || true
fi

also tailscale 103 /var/lib/tailscale /etc/default/tailscaled /etc/sysctl.conf /etc/sysctl.d

# hk-provision's vault, what it learned, and your own scripts. Its code comes from GitHub. The
# marker of the shared folder comes along, or Syncthing would not fill it again.
if pct exec 105 -- test -e /etc/homekit-provisioner 2>/dev/null; then
    SKIP=$'index-v*\nroot/.cache\nusr/local/bin/hk-provision' \
        also homekit-provisioner 105 /etc/homekit-provisioner /var/lib/homekit-provisioner /root \
        /var/lib/syncthing /usr/local/bin /etc/systemd/system \
        /var/backups/homekit-provisioner/.stfolder
fi

# Syncthing with its folders' settings, Backrest and Restic, with their logins and schedule.
# Programs stay out: they are big, and encrypted they would be new to Restic every night.
# "accounts" are the people Samba lets in.
pct exec "$SYNCTHING_CTID" -- sh -c \
    "umask 077; awk -F: '\$3 >= 1000 && \$3 < 60000' /etc/passwd > /root/accounts" 2>/dev/null || true
SKIP="index-v*
$(pct exec "$SYNCTHING_CTID" -- find /usr/local -type f -size +1024k 2>/dev/null | cut -c2-)" \
    also syncthing "$SYNCTHING_CTID" /root/.config /root/.local/state/syncthing \
    /var/lib/syncthing /etc/samba /etc/exports /etc/systemd/system /etc/cron.d /etc/crontab \
    /var/spool/cron /usr/local/bin /usr/local/sbin /var/lib/samba/private /root/accounts \
    /root/restic.env

# Kellex, the Minecraft servers: its settings and accounts here, and its own newest zip of each
# world as a file in the folder. A world nobody played keeps its zip, so Restic stores it once.
worlds() {
    local zip to
    pct exec 205 -- sh -c 'for d in /data/Kellex/profiles/*/backups; do
        ls -t "$d"/*.zip 2>/dev/null | head -n 1
    done' </dev/null >"$TMP/zips"
    while IFS= read -r zip <&3; do
        to="$DEST/kellex$zip"
        ! pct exec "$SYNCTHING_CTID" -- test -e "$to" </dev/null || continue
        pct exec 205 -- cat "$zip" </dev/null | pct exec "$SYNCTHING_CTID" -- sh -c \
            'mkdir -p "${1%/*}" && cat > "$1.new"' sh "$to" || return 1
        [ "$(pct exec 205 -- stat -c %s "$zip" </dev/null)" = \
            "$(pct exec "$SYNCTHING_CTID" -- stat -c %s "$to.new" </dev/null)" ] || return 1
        pct exec "$SYNCTHING_CTID" -- sh -c \
            'mv "$1.new" "$1" && find "${1%/*}" -type f ! -name "${1##*/}" -delete' \
            sh "$to" </dev/null || return 1
    done 3<"$TMP/zips"
}
if pct exec 205 -- test -e /data/Kellex 2>/dev/null; then
    SKIP=$'data/Kellex/profiles/*/server*\ndata/Kellex/profiles/*/backups' \
        data kellex 205 /data/.config /data/Kellex /etc/cloudflared /etc/playit \
        /etc/systemd/system/cloudflared{.service,-update.service,-update.timer} && worlds ||
        failed "The data of kellex (205) was not backed up whole. Yesterday's copy stays."
fi

# The Proxmox hosts: guests, network, storage, backup jobs, schedules. The keys in /etc/pve/priv
# stay out. A new host makes its own.
for host in $(python3 -c 'import json, socket
try:
    print(*json.load(open("/etc/pve/.members"))["nodelist"])
except (OSError, KeyError):
    print(socket.gethostname().split(".")[0])'); do
    on-host "$host" bash -c '
        for p; do [ ! -e "$p" ] || echo "${p#/}"; done |
            tar -C / --exclude=etc/pve/priv --exclude=*.key \
                -X <(find /usr/local -type f -size +1024k | cut -c2-) -czf - -T - || [ $? = 1 ]' host \
        /etc/pve /etc/shadow /etc/network /etc/hosts /etc/hostname /etc/resolv.conf /etc/fstab /etc/cron.d \
        /etc/crontab /var/spool/cron /etc/apt /etc/modules /etc/modules-load.d /etc/modprobe.d \
        /etc/sysctl.conf /etc/sysctl.d /etc/udev/rules.d /etc/default/grub /etc/kernel/cmdline \
        /etc/systemd/system /usr/local/bin /usr/local/sbin /var/lib/vz/snippets |
        keep "proxmox-$host" ||
        failed "The settings of the Proxmox host $host were not backed up. Yesterday's copy stays."
done

# Home Assistant makes its own encrypted backups every night. The newest goes next to this one, so
# it is on the USB stick too. The settings of its network cards are not in there.
HOUSE="$(pct exec "$CTID" -- python3 -Ic 'import json
print(json.load(open("/opt/homelab-private/rebuild/homeassistant.json"))["id"])' 2>/dev/null || true)"
if [ -n "$HOUSE" ] && qm status "$HOUSE" 2>/dev/null | grep running >/dev/null; then
    # shellcheck disable=SC2016  # the container fills these in
    pct exec "$SYNCTHING_CTID" -- sh -c '
        new="$(find /srv/syncthing/HomeAssistant -maxdepth 1 -name "*.tar" -mtime -3 \
            -printf "%T@ %p\n" | sort -n | tail -n 1 | cut -d" " -f2-)"
        [ -n "$new" ] && umask 077 && cp -p "$new" "$1.new" && mv "$1.new" "$1"' \
        copy "$DEST/homeassistant.tar" ||
        failed "Home Assistant made no backup in the last three days, or it could not be copied."
    # Its name comes along, because without changes to the network there is nothing else. It has
    # no gzip, so this host packs it.
    qm guest exec "$HOUSE" -- sh -c \
        'tar -C / -cf - etc/hostname etc/NetworkManager/system-connections | base64' |
        python3 -Ic 'import base64, json, sys
sys.stdout.buffer.write(base64.b64decode(json.load(sys.stdin)["out-data"]))' |
        gzip | keep homeassistant ||
        failed "The network settings of Home Assistant ($HOUSE) were not backed up. Yesterday's copy stays."
fi

# Your own additions, from local/. They can use data, also and failed.
[ ! -e /usr/local/lib/lab/infra-backup-local.sh ] ||
    . /usr/local/lib/lab/infra-backup-local.sh

# The page's own logins, so a rebuilt page asks for nothing but the state passphrase.
# So do the people who may sign in to it.
pct exec "$CTID" -- sh -c 'cd / && tar -czf - etc/lab/secrets.json $(ls var/lib/lab/people.json 2>/dev/null)' |
    keep logins ||
    failed "The page's logins were not backed up. Yesterday's copy stays."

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
    cp /opt/homelab-private/remote/any-host "$d/rebuild/"
    [ ! -e /var/lib/lab/data ] || cp -rp /var/lib/lab/data "$d/"
    [ ! -e /var/lib/lab/status.json ] || cp /var/lib/lab/status.json "$d/"
    # So a rebuilt page gets the same address.
    ip -4 -o addr show dev eth0 | awk "{print \"ADDRESS=\" \$4; exit}" > "$d/address"
    ip -4 route show default | awk "{print \"GATEWAY=\" \$3; exit}" >> "$d/address"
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

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# WHOLE CONTAINERS AND VMS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### --------- ###
### | image | ###
### --------- ###
# Keeps one whole container or VM in the Syncthing one, so it comes back on
# another server just as it was: host, ID, name, tar or vma, bytes in use (0 if
# not known). Not packed, because Restic then only stores what changed since
# the week before.
image() {
    local host="$1" id="$2" name="$3" file="$DEST/images/$2-$3.$4" used="$5" room skip=()
    pct exec "$SYNCTHING_CTID" -- sh -c '
        umask 077; mkdir -p "${1%/*}"; rm -f "$1.new"
        [ -z "$(find "$1" -mtime -6 2>/dev/null)" ]' image "$file" </dev/null || return 0
    # 2 GB stay free.
    room="$(pct exec "$SYNCTHING_CTID" -- df --output=avail -B1 "$DEST/images" </dev/null | tail -n 1)"
    room=$((room - 2147483648))
    if [ "$room" -gt "$used" ]; then
        # What Syncthing holds is offsite already, and this copy is in there too.
        [ "$4" = vma ] || skip=(--exclude-path '/srv/syncthing/?*')
        if on-host "$host" vzdump "$id" --stdout 1 --mode snapshot --compress 0 "${skip[@]}" \
            </dev/null 2>"$TMP/vzdump" |
            pct exec "$SYNCTHING_CTID" -- sh -c 'umask 077; head -c "$2" > "$1.new"' image "$file" "$room" &&
            pct exec "$SYNCTHING_CTID" -- sh -c '
                case "$1" in
                *.vma) [ "$(head -c 3 "$1.new")" = VMA ] ;;
                *) tar -tf "$1.new" ./etc/vzdump/pct.conf >/dev/null ;;
                esac && mv "$1.new" "$1"' image "$file" </dev/null; then
            return 0
        fi
        used="$(pct exec "$SYNCTHING_CTID" -- stat -c %s "$file.new" </dev/null || true)"
        used="${used:-0}"
        pct exec "$SYNCTHING_CTID" -- rm -f "$file.new" </dev/null
    fi
    if [ "$used" -ge "$room" ]; then
        failed "There is no room for a whole copy of $name ($id). Give the Syncthing container a bigger disk."
    else
        failed "$name ($id) was not copied whole. $(grep -m1 -i error "$TMP/vzdump" || true)"
    fi
}

# What has a recipe is built again from it. The rest is copied once a week.
RECIPES="$(pct exec "$CTID" -- python3 -Ic 'import json, pathlib
for d in ("rebuild", "local"):
    f = pathlib.Path("/opt/homelab-private", d, "recipes.json")
    if f.exists():
        print(*(r["id"] for r in json.loads(f.read_text()).values()))
for name in ("opnsense", "homeassistant"):
    f = pathlib.Path(f"/opt/homelab-private/rebuild/{name}.json")
    if f.exists():
        print(json.loads(f.read_text())["id"])')"
pvesh get /cluster/resources --type vm --output-format json > "$TMP/guests"
# These hold keys and logins, so no other device gets them if this folder is shared.
pct exec "$SYNCTHING_CTID" -- sh -c '
    grep -qsx /images "$1/.stignore" || echo /images >> "$1/.stignore"' ignore "$DEST"
python3 -Ic 'import json, sys
skip = {int(n) for n in sys.argv[2:]}
for g in json.load(open(sys.argv[1])):
    if g["status"] == "running" and g["vmid"] not in skip:
        lxc = g["type"] == "lxc"
        print(g["node"], g["vmid"], g["name"], "tar" if lxc else "vma", int(g.get("disk", 0)) if lxc else 0)' \
    "$TMP/guests" "$CTID" $RECIPES > "$TMP/whole"
while read -r host id name kind used; do
    image "$host" "$id" "$name" "$kind" "$used"
done < "$TMP/whole"
# Whole copies from before there was a recipe would come back old, instead of what the recipe
# builds. Two weeks is time to try it.
for id in $RECIPES; do
    pct exec "$SYNCTHING_CTID" -- find "$DEST/images" -maxdepth 1 -type f -name "$id-*" -mtime +13 \
        -delete </dev/null 2>/dev/null || true
done

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE USB STICK
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

if [ -e /dev/disk/by-label/LAB ]; then
    infra-stick refresh 2>"$TMP/stick" || failed "The USB stick was not updated. $(tail -n 1 "$TMP/stick")"
fi

pct exec "$CTID" -- runuser -u lab -- tee /var/lib/lab/backup.txt < "$TMP/failed" >/dev/null
exit "$FAILED"
