#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   homekit-provisioner.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-30
#   Updated:   2026-12-30
#
#   Purpose:   Builds the container that sets up Meross devices again after a
#              reset: hk-provision from ../../homekit, and Syncthing, which
#              sends its nightly bundles on. The vault, what it learned and
#              your own scripts come from the backup.
#
#   Runs as:   root, in a Debian 13 container the page made. The data goes in
#              between "install" and "start". Proxmox hands it the Wi-Fi radio
#              each time it starts (see "radio" in remote/lab-remote).
#
#   Usage:     homekit-provisioner.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero if it does not work.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-30 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
umask 022
export HOME=/root TERM=dumb DEBIAN_FRONTEND=noninteractive
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
CODE=/opt/homelab

case "$1" in
install)
    apt-get install -y -qq git iproute2 iw python3-aiohttp python3-zeroconf syncthing wpasupplicant \
        >/dev/null
    git clone -q --filter=blob:none --sparse https://github.com/joshua-d-miller/homelab "$CODE"
    git -C "$CODE" sparse-checkout set homekit
    ;;
start)
    [ -s /etc/homekit-provisioner/vault.json ] || { echo "the backup has no vault" >&2; exit 1; }
    if [ "$2" = real ]; then
        "$CODE/homekit/update.sh" --yes
        systemctl daemon-reload
        # The backup has the links that say what else starts by itself.
        for unit in /etc/systemd/system/{multi-user,timers}.target.wants/*; do
            systemctl start --no-block "$(basename "$unit")" || true
        done
    else
        # A copy must not set up your devices, and to Syncthing it is the same device. So nothing
        # starts before its network is gone.
        SYSTEMCTL=true "$CODE/homekit/update.sh" --yes
        ip link set eth0 down
    fi
    ;;
check)
    python3 -I /usr/local/bin/hk-provision selftest >/dev/null || { echo "its self-test failed" >&2; exit 1; }
    python3 -I - <<'PY'
import json, subprocess, sys, time
link = subprocess.check_output(["ip", "-j", "link", "show", "eth0"])
alone = "UP" not in json.loads(link)[0]["flags"]
with open("/etc/homekit-provisioner/vault.json") as f:
    known = f"{len(json.load(f).get('devices', {}))} devices in the vault"
if alone:
    print(f"{known}. The copy does not run it")
    sys.exit()
time.sleep(15)  # long enough to see one that gives up
said = subprocess.check_output(
    ["systemctl", "show", "-p", "ActiveState,NRestarts", "--value", "homekit-provisioner"], text=True
).split()
if sorted(said) != ["0", "active"]:
    sys.exit("it does not keep running. See: journalctl -u homekit-provisioner")
# Without a radio all else works, and building it again would not help. So it stays.
radio = "Interface" in subprocess.run(["iw", "dev"], capture_output=True, text=True).stdout
print(known + ("" if radio else ". But it has NO WI-FI RADIO, so it can't set up a device"))
PY
    ;;
*)
    echo "homekit-provisioner.sh install | start real|test | check" >&2
    exit 1
    ;;
esac
