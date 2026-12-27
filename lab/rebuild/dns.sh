#!/usr/bin/env bash
# How to make the dns container from an empty Debian one: BIND, and dns-sync from the public repo.
# Its keys, zones and names.ini come from the nightly backup, between "install" and "start".
# Runs as: root, inside the new container. The page starts it. Usage: dns.sh install | start real|test | check
set -euo pipefail
SYNC=/opt/homelab/dns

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
    named-checkconf -z >/dev/null || { echo "BIND does not accept its configuration" >&2; exit 1; }
    zones="$(python3 -I -c 'import configparser; c = configparser.ConfigParser(interpolation=None); c.read("/etc/dns-sync/config.ini"); print(*sorted({c[s]["zone"] for s in c.sections() if s.startswith("zone:")}))')"
    [ -n "$zones" ] || { echo "dns-sync has no zones in its config.ini" >&2; exit 1; }
    for zone in $zones; do
        for _ in $(seq 20); do soa="$(dig +short +time=1 +tries=1 SOA "$zone" @127.0.0.1 || true)"; [ -z "$soa" ] || break; sleep 1; done
        [ -n "$soa" ] && [ "${soa#;}" = "$soa" ] || { echo "BIND does not answer for $zone" >&2; exit 1; }
    done
    # Reads the leases with the restored logins and changes nothing.
    changes="$("$SYNC/dns-sync.py" --dry-run)"
    names="$(python3 -I -c 'import json, os; p = "/var/lib/dns-sync/state.json"; print(len(json.load(open(p))) if os.path.exists(p) else 0)')"
    echo "It answers for $zones and can read the leases. Device names that came back: $names. Changed since the backup: $(grep -cE '^(set|remove) ' <<<"$changes" || true)"
    ;;
esac
