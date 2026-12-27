#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   dns.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Makes the dns container from an empty Debian one: BIND, and
#              dns-sync from the public repo. Its keys, zones and names.ini
#              come from the nightly backup, between "install" and "start".
#
#   Runs as:   root, inside the new container. The page starts it.
#
#   Usage:     dns.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
SYNC=/opt/homelab/dns

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MESSAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf '%s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE STEPS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

case "$1" in
install)
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq bind9 bind9-dnsutils git python3 >/dev/null
    git clone -q --filter=blob:none --no-checkout https://github.com/joshua-d-miller/homelab /opt/homelab
    git -C /opt/homelab sparse-checkout set dns
    git -C /opt/homelab checkout -q main
    python3 -I "$SYNC/dns-sync.py" --selftest >/dev/null
    systemctl stop named
    ;;
start)
    systemctl restart named
    # A test copy never gets the timers, so it can't write to Omada.
    if [ "$2" = real ]; then
        "$SYNC/update.sh" --yes
        "$SYNC/dns-sync.py" --full >/dev/null
    fi
    ;;
check)
    named-checkconf -z >/dev/null || die "BIND does not accept its configuration"
    zones="$(python3 -I -c '
import configparser
c = configparser.ConfigParser(interpolation=None)
c.read("/etc/dns-sync/config.ini")
print(*sorted({c[s]["zone"] for s in c.sections() if s.startswith("zone:")}))')"
    [ -n "$zones" ] || die "dns-sync has no zones in its config.ini"
    for zone in $zones; do
        for _ in $(seq 20); do
            soa="$(dig +short +time=1 +tries=1 SOA "$zone" @127.0.0.1 || true)"
            [ -z "$soa" ] || break
            sleep 1
        done
        [ -n "$soa" ] && [ "${soa#;}" = "$soa" ] || die "BIND does not answer for $zone"
    done
    # Reads the leases with the restored logins and changes nothing.
    changes="$("$SYNC/dns-sync.py" --dry-run)"
    names="$(python3 -I -c '
import json, os
p = "/var/lib/dns-sync/state.json"
print(len(json.load(open(p))) if os.path.exists(p) else 0)')"
    changed="$(grep -cE '^(set|remove) ' <<<"$changes" || true)"
    echo "It answers for $zones and can read the leases." \
        "Device names that came back: $names. Changed since the backup: $changed"
    ;;
esac
