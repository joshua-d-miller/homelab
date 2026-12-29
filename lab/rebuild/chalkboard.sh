#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   chalkboard.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   Makes the container of Family Chalk Planner, the wall calendar,
#              from an empty Debian one, with the board's own installer. Its
#              calendar, drawings, people and paired screens come from the
#              nightly backup, between "install" and "start".
#
#   Runs as:   root, inside the new container. The page starts it.
#
#   Usage:     chalkboard.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   Known limitations
#     - Changes to the board's code that are not on GitHub do not come back.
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
APP=/opt/family-chalk-planner

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | version | ###
### ----------- ###
# Puts one version of the board in place, with what it needs.
version() {
    git -C "$APP" -c advice.detachedHead=false checkout -q "$1"
    bash "$APP/deploy/install.sh" --no-start >/root/install.log 2>&1 </dev/null || {
        tail -c 1500 /root/install.log >&2
        exit 1
    }
}

case "$1" in
install)
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git >/dev/null
    git clone -q https://github.com/joshua-d-miller/family-chalk-planner "$APP"
    version "$(git -C "$APP" tag -l 'v[0-9]*' --sort=-v:refname | head -n 1)"
    ;;
start)
    cd "$APP/data"
    [ -e chalkboard.db.copy ] || { echo "the backup has no database" >&2; exit 1; }
    systemctl stop family-chalk-planner # if the container restarted, it runs already
    # The version it ran, because an older one can't read a newer database.
    was="$(cat running-commit)"
    if [ "$was" != "$(git -C "$APP" rev-parse HEAD)" ]; then
        if git -C "$APP" cat-file -e "$was^{commit}" 2>/dev/null; then
            version "$was"
        else
            echo "The board ran a version that is not on GitHub. This is its newest release"
        fi
    fi
    rm -f ./*.db ./*.db-wal ./*.db-shm running-commit
    for file in *.db.copy; do mv "$file" "${file%.copy}"; done
    chown -R chalkplanner:chalkplanner .
    # A copy must not write in the family's calendar or send reminders, so it gets no network.
    [ "$2" = real ] || ip link set eth0 down
    systemctl start family-chalk-planner
    ;;
check)
    for _ in $(seq 60); do
        said="$(curl -s -m 5 http://127.0.0.1:3002/api/health || true)"
        [[ "$said" != *'"ok":true'* ]] || break
        sleep 2
    done
    if [[ "$said" != *'"ok":true'* ]]; then
        echo "the board does not answer: $said" >&2
        journalctl -u family-chalk-planner -n 5 --no-pager -o cat >&2
        exit 1
    fi
    node --disable-warning=ExperimentalWarning - "$APP/data/chalkboard.db" "$said" <<'JS'
const { DatabaseSync } = require('node:sqlite');
const db = new DatabaseSync(process.argv[2], { readOnly: true });
if (!db.prepare("SELECT 1 FROM kv WHERE key = 'settings'").get()) {
  console.error('the board answers, but its settings did not come back');
  process.exit(1);
}
console.log(`Version ${JSON.parse(process.argv[3]).version}, with its calendar and settings`);
JS
    ;;
*)
    echo "chalkboard.sh install | start real|test | check" >&2
    exit 1
    ;;
esac
