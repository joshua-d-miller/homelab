#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   tailscale.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-29
#   Updated:   2026-12-29
#
#   Purpose:   Makes the Tailscale container from an empty Debian one, with the
#              same packages as the script from community-scripts.org. Its
#              identity comes from the nightly backup, between "install" and
#              "start", so nobody has to sign in or approve its routes again.
#
#   Runs as:   root, inside the new container. The page starts it.
#
#   Usage:     tailscale.sh install | start real|test | check
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   Known limitations
#     - If its key ran out since the backup, it has to sign in after all:
#       "tailscale up" in the container.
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
    from=https://pkgs.tailscale.com/stable/debian/trixie
    curl -fsSL --retry 3 "$from.noarmor.gpg" -o /usr/share/keyrings/tailscale-archive-keyring.gpg
    curl -fsSL --retry 3 "$from.tailscale-keyring.list" -o /etc/apt/sources.list.d/tailscale.list
    apt-get update -qq
    apt-get install -y -qq tailscale >/dev/null
    # The new, empty identity must not get in the way.
    systemctl disable -q --now tailscaled
    rm -rf /var/lib/tailscale
    ;;
start)
    [ -s /var/lib/tailscale/tailscaled.state ] || { echo "the backup has no identity" >&2; exit 1; }
    [ -e /dev/net/tun ] || { echo "the container has no /dev/net/tun" >&2; exit 1; }
    # A copy is the same device to Tailscale. There must never be two, so it gets no network.
    if [ "$2" = real ]; then systemctl enable -q tailscaled; else ip link set eth0 down; fi
    sysctl -q --system 2>/dev/null || true # passes traffic on, for the routes it offers
    systemctl start tailscaled
    ;;
check)
    python3 -I - <<'PY'
import json, subprocess, sys, time
link = subprocess.check_output(["ip", "-j", "link", "show", "eth0"])
alone = "UP" not in json.loads(link)[0]["flags"]
state = "no answer"
for _ in range(30):
    r = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True)
    said = json.loads(r.stdout) if r.stdout.startswith("{") else {}
    state = said.get("BackendState", state)
    # A copy has no network, so it can't connect. That it has its key is all there is to see.
    if state == "Running" or (alone and said.get("HaveNodeKey")):
        break
    time.sleep(2)
else:
    if alone or state != "NeedsLogin":
        sys.exit(f"Tailscale does not connect ({state})")
    # Only its owner can do this, and building it again would not help. So it stays.
    print("It is back, but its key ran out. Run 'tailscale up' in the container to sign in again")
    sys.exit()
print(f"Version {said['Version'].partition('-')[0]}, the same device as before")
PY
    ;;
*)
    echo "tailscale.sh install | start real|test | check" >&2
    exit 1
    ;;
esac
