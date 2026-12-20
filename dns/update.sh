#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   update.sh
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-20
#   Updated:   2026-12-20
#
#   Purpose:   Install or update dns-sync from the clone it is run from.
#              Shows what is coming before it applies anything, checks the new
#              code with the self-test, and puts the old version back if the
#              test fails. The first run also sets everything up: the
#              /usr/local/bin link, the systemd units and the timers.
#
#   Runs as:   root, on the host that runs BIND, from a clone of this repo
#              (a sparse clone with only dns/ is fine).
#
#   Usage:     dns/update.sh [--check] [--yes]
#                --check   show what would change, change nothing
#                --yes     don't ask before pulling
#              (--installed is used by the script itself, see main.)
#
#   Returns:   0 on success (including "already up to date"). Non-zero if the
#              pull can't fast-forward, the self-test fails, or something it
#              needs is missing.
#
#   Known limitations
#     - Only pulls the branch the clone is tracking, and only fast-forwards.
#     - Never edits /etc/dns-sync/config.ini or names.ini once they exist.
#     - Needs git, python3 and systemd.
#     - After a pull the script starts itself again, so the install steps are
#       always the new version's. The very first update from a copy without
#       that step still runs its old install steps once.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-20 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
set -euo pipefail

REPO="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
SRC="$REPO/dns"
BIN="${BIN:-/usr/local/bin/dns-sync.py}"
UNIT_DIR="${UNIT_DIR:-/etc/systemd/system}"
CONF_DIR="${CONF_DIR:-/etc/dns-sync}"
SYSTEMCTL="${SYSTEMCTL:-systemctl}"
UNITS=(dns-sync.service dns-sync.timer omada-names.service omada-names.timer)
CHECK_ONLY=0
ASSUME_YES=0
PULLED=0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MESSAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | say | ###
### ------- ###
# Prints a progress line.
say() { printf '%s\n' "$*"; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | die | ###
### ------- ###
# Prints an error and stops.
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# PULL
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------------- ###
### | show_pending | ###
### ---------------- ###
# Fetches, then lists the new commits and files that touch dns/. Returns 1 when
# there is nothing new.
show_pending() {
    git -C "$REPO" fetch -q origin
    if [ -z "$(git -C "$REPO" log --oneline 'HEAD..@{u}' -- dns)" ]; then
        return 1
    fi
    git -C "$REPO" log --oneline 'HEAD..@{u}' -- dns
    git -C "$REPO" diff --stat HEAD '@{u}' -- dns
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | pull_and_test | ###
### ----------------- ###
# Fast-forwards to the new commits, then runs the self-test on the new code. If
# the test fails, the clone is put back exactly as it was.
pull_and_test() {
    local old
    old="$(git -C "$REPO" rev-parse HEAD)"
    git -C "$REPO" merge --ff-only -q '@{u}'
    if ! python3 -I "$SRC/dns-sync.py" --selftest >/dev/null 2>&1; then
        git -C "$REPO" reset --hard -q "$old"
        die "the new version failed its self-test, so the old one was put back"
    fi
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# INSTALL
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------------- ###
### | first_run_files | ###
### ------------------- ###
# Makes the config folder and, if there is no config yet, copies the examples in
# and stops so they can be filled in. Timers that run against placeholder
# values would only fail.
first_run_files() {
    install -d -m 700 "$CONF_DIR"
    if [ ! -e "$CONF_DIR/config.ini" ]; then
        install -m 600 "$SRC/config.ini.example" "$CONF_DIR/config.ini"
        [ -e "$CONF_DIR/names.ini" ] || install -m 600 "$SRC/names.ini.example" "$CONF_DIR/names.ini"
        say "Created $CONF_DIR/config.ini and names.ini from the examples."
        say "Edit them, then run this again."
        exit 0
    fi
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | link_script | ###
### --------------- ###
# Points /usr/local/bin at the script in the clone, so a pull is all an update
# needs. Will not overwrite a real file that was put there by hand.
link_script() {
    chmod 755 "$SRC/dns-sync.py"  # systemd can't start it otherwise, whatever the clone's file-mode settings
    if [ -L "$BIN" ] && [ "$(readlink -f "$BIN")" = "$(readlink -f "$SRC/dns-sync.py")" ]; then
        return
    fi
    [ ! -e "$BIN" ] && [ ! -L "$BIN" ] || die "$BIN already exists and is not the link to this clone; move it aside first"
    ln -s "$SRC/dns-sync.py" "$BIN"
    say "Linked $BIN"
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | copy_units | ###
### -------------- ###
# Copies any unit file that is new or different, then reloads systemd once.
copy_units() {
    local u changed=0
    for u in "${UNITS[@]}"; do
        if ! cmp -s "$SRC/systemd/$u" "$UNIT_DIR/$u"; then
            install -m 644 "$SRC/systemd/$u" "$UNIT_DIR/$u"
            say "Installed $u"
            changed=1
        fi
    done
    if [ "$changed" = 1 ]; then "$SYSTEMCTL" daemon-reload; fi
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | enable_timers | ###
### ----------------- ###
# Turns the timers on. The Omada one only once config.ini has an [omada] section
# whose client_id is no longer the placeholder from the example.
enable_timers() {
    "$SYSTEMCTL" enable --now dns-sync.timer
    if grep -q '^\[omada\]' "$CONF_DIR/config.ini" && ! grep -q '^client_id *= *YOUR_' "$CONF_DIR/config.ini"; then
        "$SYSTEMCTL" enable --now omada-names.timer
    else
        say "Omada is not set up in config.ini, so omada-names.timer was left off."
    fi
}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MAIN
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### -------- ###
### | main | ###
### -------- ###
# Shows what is new, asks, pulls and tests it, then makes sure everything is
# installed. After a pull it runs itself again with --installed, because this
# copy of the script may have just been replaced and bash would carry on with
# the old text.
main() {
    local a
    for a in "$@"; do
        case "$a" in
            --check)     CHECK_ONLY=1 ;;
            --yes)       ASSUME_YES=1 ;;
            --installed) PULLED=1 ;;
            *)           die "unknown option $a (use --check or --yes)" ;;
        esac
    done
    [ "$(id -u)" -eq 0 ] || die "run this as root"

    if [ "$PULLED" = 1 ]; then
        :  # already pulled and tested by the run that started this one
    elif show_pending; then
        [ "$CHECK_ONLY" = 0 ] || exit 0
        if [ "$ASSUME_YES" = 0 ]; then
            read -r -p "Apply these changes? [y/N] " a
            [ "$a" = y ] || [ "$a" = Y ] || { say "Nothing changed."; exit 0; }
        fi
        pull_and_test
        say "Updated to $(git -C "$REPO" rev-parse --short HEAD)."
        exec "$REPO/dns/update.sh" --installed
    else
        say "Already up to date ($(git -C "$REPO" rev-parse --short HEAD))."
        [ "$CHECK_ONLY" = 0 ] || exit 0
    fi

    first_run_files
    link_script
    copy_units
    enable_timers
    say "dns-sync $(grep -m1 'Version:' "$SRC/dns-sync.py" | awk '{print $3}') is in place."
}

main "$@"
