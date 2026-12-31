#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   kellex.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-31
#   Updated:   2026-12-31
#
#   Purpose:   Makes the Minecraft container from an empty Debian one: Kellex
#              Server Manager with its own installer, Java, and the two
#              programs friends join through (cloudflared and PlayIT). Its
#              settings, accounts and the newest backup of each world come
#              from the nightly backup, between "install" and "start".
#
#   Runs as:   root, inside the new container. The page starts it.
#
#   Usage:     kellex.sh install | start real|test | check | update | version
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   Known limitations
#     - A world comes back as it was in Kellex's own newest backup of it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
umask 022
export HOME=/root TERM=dumb DEBIAN_FRONTEND=noninteractive
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
CONFIG=/data/.config/kellex-server-manager
SOURCE=/opt/kellex-source

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | build | ###
### --------- ###
# Installs the newest Kellex. What runs now is only replaced at the end.
build() {
    apt-get install -y -qq git >/dev/null &&
        rm -rf "$SOURCE.new" &&
        git clone -q --depth 1 https://github.com/Kellex01/kellex-minecraft-manager "$SOURCE.new" ||
        return 1
    JAVA=1 bash "$SOURCE.new/deploy/install.sh" >/root/install.log 2>&1 </dev/null || {
        tail -c 1500 /root/install.log >&2
        return 1
    }
    rm -rf "$SOURCE" && mv "$SOURCE.new" "$SOURCE"
}

case "$1" in
update)
    # Kellex saves the worlds, restarts, and starts the ones that were on.
    rm -rf /opt/kellex.old
    build || {
        if [ -d /opt/kellex.old ]; then
            systemctl stop kellex || true
            rm -rf /opt/kellex
            mv /opt/kellex.old /opt/kellex
            systemctl start kellex
        fi
        echo "The update failed. The old version is still there" >&2
        exit 1
    }
    echo "Kellex is now at $(git -C "$SOURCE" log -1 --format='%h, %cs')"
    ;;
version)
    git -C "$SOURCE" rev-parse HEAD
    ;;
install)
    build
    systemctl stop kellex
    rm -rf "$CONFIG" # the setup code it just made
    cd /root
    for from in cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb \
        playit-cloud/playit-agent/releases/latest/download/playit_amd64.deb; do
        curl -fsSL --retry 3 -O "https://github.com/$from"
    done
    apt-get install -y -qq ./cloudflared-linux-amd64.deb ./playit_amd64.deb >/dev/null
    rm cloudflared-linux-amd64.deb playit_amd64.deb
    systemctl disable -q --now playit # until it has its key
    ;;
start)
    chown -R kellex:kellex /data
    # The backup holds each world as Kellex's own zip. Unpack the newest where there is no server.
    runuser -u kellex -- /opt/kellex/venv/bin/python -I - <<'PY'
import pathlib, zipfile
for profile in pathlib.Path("/data/Kellex/profiles").glob("*/profile.json"):
    zips = sorted((profile.parent / "backups").glob("*.zip"), key=lambda z: z.stat().st_mtime)
    if zips and not (profile.parent / "server").exists():
        zipfile.ZipFile(zips[-1]).extractall(profile.parent / "server")
PY
    if [ "$2" = real ]; then
        for unit in cloudflared.service cloudflared-update.timer; do
            [ ! -e "/etc/systemd/system/$unit" ] || systemctl enable -q --now "$unit"
        done
        if [ -s /etc/playit/playit.toml ]; then
            chown -R playit:playit /etc/playit
            systemctl enable -q --now playit
        fi
    else
        # A copy must not start a world, or take players away from the real one.
        rm -f "$CONFIG/running_servers.json"
    fi
    systemctl start kellex
    ;;
check)
    for _ in $(seq 60); do
        curl -fsS -m 5 -o /dev/null http://127.0.0.1:8765/login 2>/dev/null && up=1 && break
        sleep 1
    done
    [ "${up:-}" ] || {
        echo "Kellex does not answer" >&2
        journalctl -u kellex -n 5 --no-pager -o cat >&2
        exit 1
    }
    python3 -I - <<'PY'
import json, pathlib, sys
good, bad = [], []
for p in sorted(pathlib.Path("/data/Kellex/profiles").glob("*/profile.json")):
    server = p.parent / "server"
    ok = (server / "server.properties").exists() and any(server.rglob("level.dat"))
    (good if ok else bad).append(json.loads(p.read_text())["name"])
if bad:
    sys.exit("these servers came back without a world: " + ", ".join(bad))
print("Kellex answers. " + ("With a world: " + ", ".join(good) if good else "It has no servers yet"))
PY
    ;;
*)
    echo "Usage: $0 install | start real|test | check | update | version" >&2
    exit 1
    ;;
esac
