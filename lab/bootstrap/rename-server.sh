#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   rename-server.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2027-01-01
#   Updated:   2027-01-01
#
#   Purpose:   Gives a Proxmox server another name. Proxmox keeps the settings
#              of every container and VM in a folder with the server's name, so
#              with only a new name they all seem gone. This moves them too.
#
#   Runs as:   root, on the Proxmox host. Everything keeps running meanwhile.
#
#   Usage:     bash rename-server.sh NEWNAME
#              Restart the server when it is done.
#
#   Returns:   0 on success. Non-zero with the reason if something is wrong.
#
#   Known limitations
#     - Only for a server that is not in a cluster yet.
#     - Proxmox's own graphs of the server start again.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2027-01-01 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
NEW="${1:-}"
OLD="$(hostname -s)"
DOMAIN="$(hostname -d)"
NODES=/etc/pve/nodes

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | die | ###
### ------- ###
# Stops with the reason. Only used before the first change.
die() {
    echo "Stopped, nothing was changed: $*" >&2
    exit 1
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# CHECKS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

[ "$(id -u)" = 0 ] || die "run this as root"
[[ "$NEW" =~ ^[a-z][a-z0-9-]{0,30}[a-z0-9]$ ]] || die "use: bash rename-server.sh NEWNAME"
[ "$NEW" != "$OLD" ] || die "this server is called $NEW already"
[ ! -e /etc/pve/corosync.conf ] || die "this server is in a cluster"
[ ! -e "$NODES/$NEW" ] || die "$NODES/$NEW is there already"
[ -d "$NODES/$OLD" ] || die "$NODES/$OLD is not there"
grep -w "$OLD" /etc/hosts >/dev/null || die "/etc/hosts does not have $OLD"
[ -z "$(pvesh get /cluster/tasks --output-format json | python3 -c '
import json, sys
print(*[t["type"] for t in json.load(sys.stdin) if not t.get("endtime") and t["type"] not in ("vncshell", "vncproxy", "termproxy")])')" ] ||
    die "Proxmox is still busy. Look under Tasks and try again when it is done"

BEFORE="$(cd "$NODES/$OLD" && ls lxc qemu-server | sort)"
SAVED="/root/before-rename-$(date +%Y%m%d-%H%M%S).tgz"
(umask 077 && cd / && tar -czf "$SAVED" --ignore-failed-read etc/pve etc/hostname etc/hosts etc/mailname etc/postfix/main.cf 2>/dev/null) ||
    [ $? = 1 ] || die "the old settings could not be saved"
echo "Saved the old settings in $SAVED"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE NEW NAME
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

trap '' HUP  # it goes on when its window closes
trap 'echo "STOPPED HALFWAY at line $LINENO. Do not restart. Show me this." >&2' ERR
# The name, everywhere this server says who it is.
sed -i "s/\b$OLD\b/$NEW/g" /etc/hosts
hostnamectl set-hostname "$NEW"
[ ! -e /etc/mailname ] || echo "$NEW${DOMAIN:+.$DOMAIN}" > /etc/mailname
[ ! -e /etc/postfix/main.cf ] || sed -i "/^myhostname/s/\b$OLD\b/$NEW/" /etc/postfix/main.cf

# Proxmox makes a folder for the new name, and then everything moves into it.
systemctl restart pve-cluster
for _ in $(seq 60); do [ ! -d "$NODES/$NEW/lxc" ] || break; sleep 1; done
[ -d "$NODES/$NEW/lxc" ] || { mkdir -p "$NODES/$NEW/lxc" "$NODES/$NEW/qemu-server"; }
for kind in lxc qemu-server; do
    for f in "$NODES/$OLD/$kind"/*.conf; do
        [ ! -e "$f" ] || mv "$f" "$NODES/$NEW/$kind/"
    done
done
for f in config host.fw pveproxy-ssl.pem pveproxy-ssl.key; do
    [ ! -e "$NODES/$OLD/$f" ] || mv "$NODES/$OLD/$f" "$NODES/$NEW/"
done
# Storage and backup jobs can be tied to one server.
for f in storage.cfg jobs.cfg vzdump.cron; do
    [ -e "/etc/pve/$f" ] || continue
    sed "s/^\(\s*nodes\? .*\)\b$OLD\b/\1$NEW/" "/etc/pve/$f" > "/root/.$f.new"
    cmp -s "/root/.$f.new" "/etc/pve/$f" || cat "/root/.$f.new" > "/etc/pve/$f"
    rm "/root/.$f.new"
done
pvecm updatecerts --force >/dev/null

AFTER="$(cd "$NODES/$NEW" && ls lxc qemu-server | sort)"
if [ "$BEFORE" != "$AFTER" ]; then
    echo "NOT EVERYTHING MOVED. Don't restart. Compare:"
    diff <(echo "$BEFORE") <(echo "$AFTER") || true
    exit 1
fi
if [ -z "$(find "$NODES/$OLD" -name '*.conf')" ]; then rm -r "${NODES:?}/$OLD"; fi
echo
echo "This server is now $NEW. Restart it now: reboot. All of these came along:"
pct list
qm list
LEFT="$(grep -rlw "$OLD" /etc/pve/*.cfg /etc/network /etc/cron.d /usr/local 2>/dev/null || true)"
[ -z "$LEFT" ] || printf 'These files still have the old name. Show me before you change them:\n%s\n' "$LEFT"
