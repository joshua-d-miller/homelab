#!/usr/bin/env bash
# Get the newest public code and run its installer. Only needed when the page says a version changes parts that run as root:
# this host's helper and backup, or the setup of the container. Everything else updates from the page.
# Runs as: root, on the Proxmox host. Options: CODE=owner/repository BRANCH=main CTID=106
set -euo pipefail
CODE="${CODE:-joshua-d-miller/homelab}" BRANCH="${BRANCH:-main}"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
curl -fsSL --retry 3 -o "$TMP/code.tgz" "https://codeload.github.com/$CODE/tar.gz/refs/heads/$BRANCH"
mkdir "$TMP/code"
tar -C "$TMP/code" --strip-components=1 --no-same-owner -xzf "$TMP/code.tgz"
[ -e "$TMP/code/lab/app/upgrade.py" ] || { echo "$CODE has no version yet that this can update to" >&2; exit 1; }
bash "$TMP/code/lab/bootstrap/install.sh"
