#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   infra-update.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Gets the newest public code and runs its installer. Only needed
#              when the page says a version changes parts that run as root:
#              this host's helper and backup, or the setup of the container.
#              Everything else updates from the page.
#
#   Runs as:   root, on the Proxmox host. install.sh puts it in
#              /usr/local/sbin/infra-update.
#
#   Usage:     infra-update
#              Options: CODE=owner/repository  BRANCH=main  CTID=106
#
#   Returns:   0 on success. Non-zero if the download or the installer fails.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail

CODE="${CODE:-joshua-d-miller/homelab}"
BRANCH="${BRANCH:-main}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MESSAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf '%s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# UPDATE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

curl -fsSL --retry 3 -o "$TMP/code.tgz" "https://codeload.github.com/$CODE/tar.gz/refs/heads/$BRANCH"
mkdir "$TMP/code"
tar -C "$TMP/code" --strip-components=1 --no-same-owner -xzf "$TMP/code.tgz"
[ -e "$TMP/code/lab/app/upgrade.py" ] || die "$CODE has no version yet that this can update to"
bash "$TMP/code/lab/bootstrap/install.sh"
