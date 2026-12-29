#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   syncthing.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   Makes the Syncthing container from an empty Debian one: Syncthing,
#              Backrest, Restic, rclone and Samba. Their settings, logins and
#              schedules come from the nightly backup, between "install" and
#              "start". The folders themselves do not: they are too big, and
#              come from the offsite backup afterwards.
#
#   Runs as:   root, inside the new container. The page starts it.
#
#   Usage:     syncthing.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   Known limitations
#     - Takes the newest versions. Each brings older settings up to date.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-29 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
umask 022
export HOME=/root TERM=dumb DEBIAN_FRONTEND=noninteractive
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin

case "$1" in
install)
    curl -fsSL --retry 3 https://syncthing.net/release-key.gpg -o /usr/share/keyrings/syncthing.gpg
    echo "deb [signed-by=/usr/share/keyrings/syncthing.gpg] https://apt.syncthing.net/ syncthing stable-v2" \
        > /etc/apt/sources.list.d/syncthing.list
    apt-get update -qq
    apt-get install -y -qq cron fuse3 jq rclone restic samba sudo syncthing >/dev/null
    curl -fsSL --retry 3 -o /tmp/backrest.tgz \
        https://github.com/garethgeorge/backrest/releases/latest/download/backrest_Linux_x86_64.tar.gz
    tar -C /usr/local/bin --no-same-owner -xzf /tmp/backrest.tgz backrest
    rm /tmp/backrest.tgz
    # Backrest wants a newer Restic than Debian has, and fetches it when it first starts. Here that
    # happens with settings that are thrown away, because later a copy has no network.
    empty="$(mktemp -d)"
    HOME="$empty" timeout 300 backrest >"$empty/log" 2>&1 &
    for _ in $(seq 60); do
        [ ! -x "$empty/.local/share/backrest/restic" ] || break
        sleep 2
    done
    kill $! 2>/dev/null || true
    wait || true
    mv "$empty/.local/share/backrest/restic" /usr/local/bin/ || { cat "$empty/log" >&2; exit 1; }
    rm -rf "$empty"
    # Nothing runs before its settings are back.
    systemctl stop smbd nmbd cron
    ;;
start)
    # The people Samba lets in, with their old numbers, so their files stay theirs.
    while IFS=: read -r name _ id _; do
        id "$name" >/dev/null 2>&1 ||
            useradd --uid "$id" --no-create-home --shell /usr/sbin/nologin "$name"
    done < /root/accounts
    rm /root/accounts
    mkdir -p /srv/syncthing/InfraBackup
    if [ "$2" = real ]; then
        # Asks for the folders. See "sync refill" on the host.
        : > /srv/syncthing/InfraBackup/.refill
    else
        # A copy is the same device to the others, so it gets no network.
        ip link set eth0 down
    fi
    systemctl daemon-reload
    systemctl start smbd
    systemctl start --no-block nmbd # waits for a network, which a copy doesn't have
    [ "$2" != real ] || systemctl start cron # its jobs make backups
    # The backup has the links that say which of these start by themselves.
    for unit in /etc/systemd/system/multi-user.target.wants/{backrest,syncthing@*}.service; do
        [ ! -L "$unit" ] || systemctl start "$(basename "$unit")"
    done
    ;;
check)
    python3 -I - <<'PY'
import json, pathlib, ssl, subprocess, sys, time, urllib.request
import xml.etree.ElementTree as ET
file = next(
    (
        f
        for home in ("root/.local/state", "root/.config", "var/lib")
        for f in pathlib.Path("/", home, "syncthing").rglob("config.xml")
    ),
    None,
)
if not file:
    sys.exit("the backup has no settings of Syncthing")
root = ET.parse(file).getroot()
gui = root.find("gui")
port = gui.findtext("address").rpartition(":")[2]
kind = "https" if gui.get("tls") == "true" else "http"
own = ssl._create_unverified_context()  # its own certificate, on this computer
for _ in range(60):
    try:
        with urllib.request.urlopen(
            f"{kind}://127.0.0.1:{port}/rest/noauth/health", context=own, timeout=5
        ) as r:
            if json.load(r)["status"] == "OK":
                break
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(2)
else:
    sys.exit("Syncthing does not answer")
time.sleep(5)  # long enough to see one that gives up
off = [
    u
    for u in ("backrest", "smbd")
    if subprocess.run(["systemctl", "is-active", "-q", u]).returncode
]
if off:
    sys.exit(f"not running: {', '.join(off)}")
places = []
conf = pathlib.Path("/root/.config/backrest/config.json")
if conf.exists():
    places = [r["id"] for r in json.loads(conf.read_text()).get("repos", [])]
print(
    f"{len(root.findall('folder'))} folders and {len(root.findall('device')) - 1} other devices, "
    f"with backups to {', '.join(places) or 'nowhere'}"
)
PY
    ;;
*)
    echo "syncthing.sh install | start real|test | check" >&2
    exit 1
    ;;
esac
