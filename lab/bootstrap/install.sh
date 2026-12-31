#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   install.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-29
#
#   Purpose:   Builds the infra container and everything in it, or updates the
#              one that is there. Your settings, lists and logins stay.
#
#   Runs as:   root, on the Proxmox host, from an unpacked copy of this repo.
#              Safe to run again.
#
#   Usage:     bootstrap/install.sh
#              RESTORE=infra-backup.tgz bootstrap/install.sh    rebuild from a backup
#              Options: CTID=106  ADDRESS=10.0.10.21/24  GATEWAY=10.0.10.1
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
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
# So it never stops without a word.
trap 'echo "Stopped at line $LINENO of $0" >&2' ERR

CTID="${CTID:-106}"
HERE="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# From here on, pct also reaches containers on another host of the cluster.
mkdir "$TMP/bin"
install -m 755 "$HERE/remote/any-host" "$TMP/bin/any-host"
for name in pct qm on-host; do ln -s any-host "$TMP/bin/$name"; done
PATH="$TMP/bin:$PATH"
# One that exists keeps its address.
[ -n "${ADDRESS:-}" ] ||
    ADDRESS="$({ pct config "$CTID" 2>/dev/null || true; } |
        sed -nE 's/^net0:.*[ ,]ip=([0-9.]+\/[0-9]+).*/\1/p')"
RESTORE="${RESTORE:-}"
# What it had when the backup was made.
had() { [ -z "$RESTORE" ] || tar -xzOf "$RESTORE" address 2>/dev/null | sed -nE "s/^$1=([0-9.\/]+)$/\1/p"; }
ADDRESS="${ADDRESS:-$(had ADDRESS || true)}"
ADDRESS="${ADDRESS:-10.0.10.21/24}"
GATEWAY="${GATEWAY:-$(had GATEWAY || true)}"
GATEWAY="${GATEWAY:-10.0.10.1}"
IP="${ADDRESS%/*}"
REPO=/opt/homelab-private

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
# BEFORE ANYTHING CHANGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

[ -e "$HERE/config/settings.json" ] || [ -n "${RESTORE:-}" ] ||
    pct exec "${CTID:-106}" -- test -e /opt/homelab-private/config/settings.json 2>/dev/null ||
    die "First copy config/settings.example.json to config/settings.json and put your own addresses in it."
command -v pct >/dev/null || die "Run this on the Proxmox host."
if [ -n "$RESTORE" ]; then
    tar -tzf "$RESTORE" | grep -x homelab-private.bundle >/dev/null ||
        die "$RESTORE is not an infra backup"
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE CONTAINER
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

if pct status "$CTID" >/dev/null 2>&1; then
    [ "$(pct config "$CTID" | awk '/^hostname:/ {print $2}')" = infra ] ||
        die "ID $CTID is another container. Pick another with CTID=..."
    [ -z "$RESTORE" ] || die "infra already exists. Delete it first to rebuild it from a backup."
    step "Using the existing infra container"
    pct status "$CTID" | grep running >/dev/null || pct start "$CTID"
else
    if qm status "$CTID" >/dev/null 2>&1; then
        die "ID $CTID is a VM. Pick another with CTID=..."
    fi
    if ping -c 2 -W 1 -w 5 "$IP" >/dev/null 2>&1; then
        die "$IP already answers. Pick another with ADDRESS=..."
    fi
    step "Creating the infra container ($CTID, $ADDRESS)"
    pveam update >/dev/null
    # Debian publishes amd64 and arm64 templates; arm64 will not start on this host.
    TEMPLATE="$(pveam available --section system |
        awk '$2 ~ /^debian-13-standard.*amd64/ {print $2}' | sort -V | tail -1)"
    [ -n "$TEMPLATE" ] || die "no Debian 13 amd64 template found"
    pveam list local | grep -F "$TEMPLATE" >/dev/null ||
        pveam download local "$TEMPLATE" >/dev/null
    pct create "$CTID" "local:vztmpl/$TEMPLATE" --hostname infra --unprivileged 1 \
        --cores 1 --memory 512 --swap 512 --rootfs local-lvm:8 --features nesting=1 --timezone host \
        --net0 "name=eth0,bridge=vmbr0,ip=$ADDRESS,gw=$GATEWAY" --onboot 1 >/dev/null
    pct start "$CTID"
fi
for _ in $(seq 30); do
    pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 && break
    sleep 2
done
pct exec "$CTID" -- getent hosts github.com >/dev/null || die "infra can't reach the internet"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE CODE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

if ! pct exec "$CTID" -- test -d "$REPO/.git"; then
    step "Copying the code in"
    if [ -n "$RESTORE" ]; then
        pct push "$CTID" "$RESTORE" /root/restore.tgz
        pct exec "$CTID" -- sh -c '
            set -e
            apt-get update -qq
            DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git >/dev/null
            cd /root
            tar -xzf restore.tgz
            git -c init.defaultBranch=main clone -q homelab-private.bundle /opt/homelab-private
            git -C /opt/homelab-private remote remove origin
            mkdir -p /var/lib/lab
            cp -r state runs /var/lib/lab/
            [ ! -e data ] || cp -rp data /var/lib/lab/
            [ ! -e status.json ] || cp status.json /var/lib/lab/
            rm -rf restore.tgz homelab-private.bundle state runs data rebuild status.json address'
    else
        tar -C "$HERE" --exclude=.git --exclude=.terraform --exclude='*.tfstate*' -cf "$TMP/repo.tar" .
        pct push "$CTID" "$TMP/repo.tar" /root/repo.tar
        pct exec "$CTID" -- sh -c "mkdir -p $REPO &&
            tar -C $REPO --no-same-owner -xf /root/repo.tar && rm /root/repo.tar"
    fi
else
    step "Updating the code (your settings, lists and logins stay)"
    if [ -e "$HERE/config/settings.json" ]; then
        # Settings that are new in this version are added. Ones you already have are never changed.
        pct push "$CTID" "$HERE/config/settings.json" /root/new-settings.json
        pct exec "$CTID" -- python3 -c '
import json
path = "/opt/homelab-private/config/settings.json"
old, new = json.load(open(path)), json.load(open("/root/new-settings.json"))
more = {k: v for k, v in new.items() if k not in old}
if set(new["health"]) - set(old["health"]):  # where to look whether a container works
    more["health"] = {**new["health"], **old["health"]}
if more:
    text = json.dumps({**old, **more}, indent=2, ensure_ascii=False) + "\n"
    open(path, "w").write(text)
    print("New settings: " + ", ".join(more))'
        pct exec "$CTID" -- rm /root/new-settings.json
    fi
    # A private copy, which has local/, may bring newer versions of what is written by hand.
    # Public code never does.
    if [ -d "$HERE/local" ]; then
        sed '/^#/,$d' "$HERE/bootstrap/local.txt"
    else
        grep '^\./' "$HERE/bootstrap/local.txt"
    fi > "$TMP/local"
    tar -C "$HERE" --exclude=.git --exclude=.terraform --exclude='*.tfstate*' \
        --exclude-from="$TMP/local" -cf "$TMP/repo.tar" .
    pct push "$CTID" "$TMP/repo.tar" /root/repo.tar
    # Lists this version adds. One you already have is never replaced.
    # shellcheck disable=SC2046
    (cd "$HERE" && tar -cf "$TMP/lists.tar" \
        $(ls -d $(grep '^\./' bootstrap/local.txt | grep -v -e settings.json -e facts) 2>/dev/null))
    pct push "$CTID" "$TMP/lists.tar" /root/lists.tar
    # The lock waits for a running job.
    pct exec "$CTID" -- flock -w 1200 /var/lib/lab/lock sh -c "
        tar -C $REPO --no-same-owner -xf /root/repo.tar &&
            tar -C $REPO --no-same-owner --skip-old-files -xf /root/lists.tar &&
            chown -R lab:lab $REPO
        { tar -tf /root/repo.tar; tar -tf /root/lists.tar; } | runuser -u lab -- python3 -B -c '
import pathlib, sys
sys.path.insert(0, \"$REPO/app\")
import upgrade
root, new = pathlib.Path(\"$REPO\"), {l.strip().removeprefix(\"./\") for l in sys.stdin}
# Parts this version no longer has.
for p in set(upgrade.here(root, upgrade.local(root))) - new:
    (root / p).unlink()' && rm /root/repo.tar /root/lists.tar"
fi

step "Installing inside infra (a few minutes)"
pct exec "$CTID" -- bash "$REPO/bootstrap/setup.sh"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE HELPER ON THIS HOST
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

step "Installing the helper on this host"
command -v python3 >/dev/null || apt-get install -y -qq python3 >/dev/null
sed "s/\"LAB_CTID\", \"106\"/\"LAB_CTID\", \"$CTID\"/" "$HERE/remote/lab-remote" > "$TMP/lab-remote"
install -m 755 "$TMP/lab-remote" /usr/local/sbin/lab-remote
install -d /usr/local/lib/lab/bin
cp -dpf "$TMP/bin/"* /usr/local/lib/lab/bin/
install -m 755 "$HERE/rebuild/opnsense.py" "$HERE/rebuild/homeassistant.py" /usr/local/lib/lab/
[ ! -d "$HERE/local" ] && [ -e /usr/local/lib/lab/opnsense.json ] ||
    install -m 600 "$HERE/rebuild/opnsense.json" /usr/local/lib/lab/opnsense.json
# One key and nothing else. The page can write that file, and a second line in it would be a login
# without the limits below.
KEY="$(pct exec "$CTID" -- cat /var/lib/lab/ssh/id_ed25519.pub |
    awk '$1 == "ssh-ed25519" && $2 ~ /^[A-Za-z0-9+\/=]+$/ && !n++ {print $1, $2}')"
[ -n "$KEY" ] || die "infra has no SSH key of its own"
KEYS=/root/.ssh/authorized_keys
mkdir -p /root/.ssh
touch "$KEYS"
grep -v 'command="/usr/local/sbin/lab-remote"' "$KEYS" > "$TMP/keys" || true
echo "command=\"/usr/local/sbin/lab-remote\",from=\"$IP\",restrict $KEY" >> "$TMP/keys"
# Written in place: on Proxmox this file is a link into /etc/pve.
cat "$TMP/keys" > "$KEYS"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE WAY HERE WITHOUT THE PROXY
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# infra goes straight to this host while Nginx Proxy Manager is gone. The certificate Proxmox makes
# for itself has the IP in it. One you added, from Let's Encrypt for example, only has names. Then
# infra's hosts file ties one of those to the IP.
read -r HOST_IP PROXY_NAME < <(pct exec "$CTID" -- python3 -Ic 'import json, urllib.parse
s = json.load(open("/opt/homelab-private/config/settings.json"))
print(s["proxmox_host"], urllib.parse.urlsplit(s["urls"]["proxmox"]).hostname)')
CERT=/etc/pve/local/pveproxy-ssl.pem
[ -s "$CERT" ] || CERT=/etc/pve/local/pve-ssl.pem
DIRECT="$HOST_IP"
if ! openssl x509 -in "$CERT" -noout -checkip "$HOST_IP" | grep "does match" >/dev/null; then
    DIRECT="$(openssl x509 -in "$CERT" -noout -ext subjectAltName |
        grep -o 'DNS:[^, ]*' | cut -d: -f2 | grep -vxF -e localhost -e "$PROXY_NAME" |
        grep -E '^[A-Za-z0-9.-]+$' | head -1 || true)"
fi
pct push "$CTID" /etc/pve/pve-root-ca.pem /etc/lab/proxmox-ca.pem --perms 644
pct exec "$CTID" -- sh -c '
    sed "/# lab: this Proxmox host$/d" /etc/hosts > /root/hosts
    [ -z "$2" ] || [ "$1" = "$2" ] || echo "$1 $2 # lab: this Proxmox host" >> /root/hosts
    cat /root/hosts > /etc/hosts
    rm /root/hosts
    echo "https://${2:-$1}:8006" > /etc/lab/proxmox-direct
    chmod 644 /etc/lab/proxmox-direct' sh "$HOST_IP" "$DIRECT"
SAYS="$(pct exec "$CTID" -- curl -s -o /dev/null -m 10 --noproxy '*' -w '%{http_code}' \
    --cacert /etc/lab/proxmox-ca.pem "https://${DIRECT:-$HOST_IP}:8006/api2/json/version" || true)"
if [ "$SAYS" = 401 ]; then
    echo "infra can reach this host without the proxy, at ${DIRECT}:8006"
else
    echo "Note: infra can't reach this host without the proxy (answer: $SAYS)." \
        "Its certificate needs the IP, or a name other than $PROXY_NAME. Everything else works."
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE PROXMOX LOGINS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

step "Creating the Proxmox logins"
pvesh get /pools/terraform >/dev/null 2>&1 ||
    pvesh create /pools --poolid terraform --comment "Containers the lab page builds"
for user in labview labbuild; do
    pveum user list --output-format json | grep "\"$user@pve\"" >/dev/null ||
        pveum user add "$user@pve" --comment "Lab page"
done
pveum acl modify / --users labview@pve,labbuild@pve --roles PVEAuditor
# To change backup jobs and storage from the code. Not passed on to the hosts and storages below:
# on a storage itself, this would also let the page delete the backups there.
PRIVS=Sys.Modify,Datastore.Allocate,Datastore.Audit
pveum role add LabConfig --privs "$PRIVS" >/dev/null 2>&1 ||
    pveum role modify LabConfig --privs "$PRIVS"
pveum acl modify / --users labbuild@pve --roles LabConfig --propagate 0
pveum acl modify /storage --users labbuild@pve --roles LabConfig --propagate 0
pveum acl modify /pool/terraform --users labbuild@pve --roles PVEVMAdmin,PVEPoolUser
pveum acl modify /storage/local-lvm --users labbuild@pve --roles PVEDatastoreUser
pveum acl modify /storage/local --users labbuild@pve --roles PVEDatastoreUser
pveum acl modify /sdn/zones/localnetwork/vmbr0 --users labbuild@pve --roles PVESDNUser
# The ones from the backup, if the passphrase is here. A new host makes its own tokens.
if [ -n "$RESTORE" ] && [ -n "${STATE_PASSPHRASE:-}" ] &&
    tar -xzOf "$RESTORE" data/logins.tgz.enc > "$TMP/logins" 2>/dev/null; then
    openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass env:STATE_PASSPHRASE -in "$TMP/logins" \
        -out "$TMP/logins.tgz"
    tar -xzOf "$TMP/logins.tgz" etc/lab/secrets.json |
        python3 -Ic 'import json, sys
print(json.dumps({k: v for k, v in json.load(sys.stdin).items() if not k.startswith("proxmox_")}))' |
        pct exec "$CTID" -- lab setup --stdin
    if tar -xzOf "$TMP/logins.tgz" var/lib/lab/people.json > "$TMP/people.json" 2>/dev/null; then
        pct exec "$CTID" -- runuser -u lab -- sh -c 'umask 077 && cat > /var/lib/lab/people.json' \
            < "$TMP/people.json"
    fi
fi
if ! pct exec "$CTID" -- grep -qs proxmox_build_token /etc/lab/secrets.json; then
    # Makes a new token for a user and prints it.
    token() {
        pveum user token remove "$1@pve" lab >/dev/null 2>&1 || true
        pveum user token add "$1@pve" lab --privsep 0 --output-format json | python3 -c '
import json, sys
t = json.load(sys.stdin)
print(t["full-tokenid"] + "=" + t["value"], end="")'
    }
    printf '{"proxmox_view_token": "%s", "proxmox_build_token": "%s"}' \
        "$(token labview)" "$(token labbuild)" | pct exec "$CTID" -- lab setup --stdin
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE BACKUP, YOUR ADDITIONS AND YOUR LOGINS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

step "Setting up the backup (every night at 1:30, before Restic)"
install -m 755 "$HERE/bootstrap/infra-backup.sh" /usr/local/sbin/infra-backup
install -m 755 "$HERE/bootstrap/infra-update.sh" /usr/local/sbin/infra-update
install -m 755 "$HERE/bootstrap/infra-stick.sh" /usr/local/lib/lab/infra-stick
install -m 755 "$HERE/rebuild/go.sh" /usr/local/lib/lab/go.sh
ln -sf /usr/local/lib/lab/infra-stick /usr/local/sbin/infra-stick
echo "30 1 * * * root CTID=$CTID /usr/local/sbin/infra-backup" > /etc/cron.d/infra-backup

if [ -e "$HERE/local/install.sh" ]; then
    step "Your own additions"
    CTID="$CTID" bash "$HERE/local/install.sh"
fi

step "Your logins"
if pct exec "$CTID" -- grep -qs state_passphrase /etc/lab/secrets.json; then
    pct exec "$CTID" -- lab setup --ready
    echo "Already saved. To add or change one: pct enter $CTID, then lab setup"
elif [ -t 0 ]; then
    pct exec "$CTID" -- lab setup
else
    echo "Skipped (no terminal). Run: pct exec $CTID -- lab setup"
fi

[ -n "$RESTORE" ] || cat <<TXT

infra is running at $IP. Next, in this window:
  pct enter $CTID
  lab check
Then follow "First run" in the README.
TXT
