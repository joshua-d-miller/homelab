#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   setup.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Sets up the page inside the infra container: packages,
#              OpenTofu, the lab user, git and the services.
#
#   Runs as:   root, inside the infra container. install.sh runs it, and it is
#              safe to run again.
#
#   Usage:     bootstrap/setup.sh
#
#   Returns:   0 on success. Non-zero if a step fails.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail

TOFU_VERSION=1.13.13
TOFU_SHA256=fd5382d25a14f19fd03c6190407bd1e940492b81cbf72c00a6d0743a0eba7068
REPO=/opt/homelab-private
STATE=/var/lib/lab

umask 022
cd /
# "pct exec" leaves out /usr/local.
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export DEBIAN_FRONTEND=noninteractive

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# PACKAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

apt-get update -qq
apt-get install -y -qq ca-certificates curl git openssh-client openssl python3 python3-yaml \
    unzip >/dev/null

if ! tofu version 2>/dev/null | grep -F "v$TOFU_VERSION" >/dev/null; then
    TMP="$(mktemp -d)"
    curl -fsSL -o "$TMP/tofu.zip" \
        "https://github.com/opentofu/opentofu/releases/download/v$TOFU_VERSION/tofu_${TOFU_VERSION}_linux_amd64.zip"
    echo "$TOFU_SHA256  $TMP/tofu.zip" | sha256sum -c --quiet
    unzip -qo "$TMP/tofu.zip" tofu -d "$TMP"
    install -m 755 "$TMP/tofu" /usr/local/bin/tofu
    rm -r "$TMP"
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE LAB USER
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

id lab >/dev/null 2>&1 || useradd --system --user-group --home-dir "$STATE" --shell /usr/sbin/nologin lab
install -d -m 750 -o root -g lab /etc/lab
install -d -m 700 -o lab -g lab "$STATE" "$STATE/state" "$STATE/runs" "$STATE/ssh"
chown -R lab:lab "$REPO" "$STATE"

### ---------- ###
### | as_lab | ###
### ---------- ###
# Runs a command as the lab user.
as_lab() { runuser -u lab -- "$@"; }

[ -e "$STATE/ssh/id_ed25519" ] ||
    as_lab ssh-keygen -q -t ed25519 -N '' -C lab -f "$STATE/ssh/id_ed25519"
if [ ! -d "$REPO/.git" ]; then
    as_lab git -C "$REPO" init -q -b main
    as_lab git -C "$REPO" add -A
    as_lab git -C "$REPO" -c user.name=lab -c user.email=lab@infra.invalid commit -qm "Start the lab"
elif [ -n "$(as_lab git -C "$REPO" status --porcelain)" ]; then
    as_lab git -C "$REPO" add -A
    as_lab git -C "$REPO" -c user.name=lab -c user.email=lab@infra.invalid commit -qm "Update the code"
fi

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SERVICES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

ln -sfn "$REPO/bin/lab" /usr/bin/lab
install -m 644 "$REPO"/bootstrap/systemd/* /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q lab.service lab-nightly.timer
systemctl restart lab.service lab-nightly.timer
