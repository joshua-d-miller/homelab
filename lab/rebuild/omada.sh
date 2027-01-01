#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   omada.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   Builds the Omada controller in an empty Debian container and
#              starts it with its saved data, so it is the same controller as
#              before: the switches and access points already belong to it, and
#              keep the settings they have.
#
#   Runs as:   root, inside a new, empty Debian container. The page does that
#              with the job "Rebuild from git".
#
#   Usage:     omada.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   Known limitations
#     - Installs the newest version of Omada. It brings an older database up
#       to date when it starts, but can't open one of a newer version.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-29 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail
umask 022
export HOME=/root TERM=dumb
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
SCRIPTS=https://raw.githubusercontent.com/community-scripts
DATA=/opt/tplink/EAPController/data

case "$1" in
install)
    # The tools their own builder puts in first.
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq sudo curl mc gnupg2 jq cron \
        logrotate wget xz-utils bzip2 file less nano whiptail python3 perl lsof cpio procps iproute2 >/dev/null
    # What their own builder hands to this part. "app" names the update command, which the page uses later.
    export app=omada APPLICATION="Omada" tz=host
    export DIAGNOSTICS=no VERBOSE=no SSH_ROOT=no PASSWORD=""
    FUNCTIONS_FILE_PATH="$(curl -fsSL --retry 3 "$SCRIPTS/core/main/lxc/install.func")"
    export FUNCTIONS_FILE_PATH
    installer="$(curl -fsSL --retry 3 "$SCRIPTS/ProxmoxVE/main/install/omada-install.sh")"
    bash -c "$installer" >/root/install.log 2>&1 </dev/null || {
        tail -c 1500 /root/install.log >&2
        exit 1
    }
    # An empty controller must not meet the switches.
    # On a slow computer it can still be starting, and then hang. Its data goes anyway.
    timeout 120 tpeap stop >/dev/null || pkill -KILL -u omada || true
    rm -rf "${DATA:?}/db"
    ;;
start)
    [ -d "$DATA/db" ] || { echo "the backup has no database" >&2; exit 1; }
    chown -R omada:omada "$DATA"
    # A copy is the same controller to the switches. They must never see two, so it gets no network.
    [ "$2" = real ] || ip link set eth0 down
    # It waits up to 40 minutes for itself on a slow computer, so it does that alone. check waits here.
    setsid tpeap start >/root/start.log 2>&1 </dev/null &
    ;;
check)
    python3 -I - <<'PY'
import json, ssl, sys, time, urllib.request
own = ssl._create_unverified_context()  # its own certificate, on this computer
end = time.time() + 50 * 60  # starting alone took 17 minutes on a slow computer
while time.time() < end:
    try:
        with urllib.request.urlopen("https://127.0.0.1:8043/api/info", context=own, timeout=60) as r:
            info = json.load(r)["result"]
        break
    except (OSError, ValueError, KeyError):
        time.sleep(3)
else:
    try:  # the container goes after a failure, and its log with it
        with open("/opt/tplink/EAPController/logs/server.log", errors="replace") as f:
            print("Its log ends with:", f.read()[-1000:], file=sys.stderr)
    except OSError as e:
        print("It has no log:", e, file=sys.stderr)
    sys.exit("Omada does not answer")
if not info.get("configured"):
    sys.exit("Omada answers, but it is empty: its settings did not come back")
print(f"Version {info['controllerVer']}, the same controller as before ({info['omadacId'][:6]}…)")
PY
    ;;
*)
    echo "omada.sh install | start real|test | check" >&2
    exit 1
    ;;
esac
