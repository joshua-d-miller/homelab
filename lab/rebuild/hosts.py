#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   hosts.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2027-01-01
#   Updated:   2027-01-01
#
#   Purpose:   Which Proxmox hosts the backup knows, and which of them still
#              answer. So a restore only replaces the one that is gone.
#
#   Runs as:   root, on the new Proxmox host, from rebuild/go.sh, in the
#              InfraBackup folder, with the passphrase in STATE_PASSPHRASE.
#
#   Usage:     hosts.py <network port>
#
#   Returns:   One line for each host: on or gone, name, address, gateway,
#              yes if the modem is on it, and its votes.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2027-01-01 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import io, json, pathlib, re, socket, struct, subprocess, sys, tarfile, time

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----- ###
### | had | ###
### ----- ###
# What one host's part of the backup says about it, and who was in its cluster
# with how many votes.
def had(file, lan, wan):
    cipher = ("-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-pass", "env:STATE_PASSPHRASE")
    plain = subprocess.run(
        ["openssl", "enc", "-d", *cipher, "-in", file], capture_output=True, check=True
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(plain)) as tar:
        names = set(tar.getnames())
        text = lambda n: tar.extractfile(n).read().decode() if n in names else ""
        nets, cluster = text("etc/network/interfaces"), text("etc/pve/corosync.conf")
    parts = dict(re.findall(r"(?ms)^iface (\S+) inet \w+\n(.*?)(?=^\S|\Z)", nets))
    found = [
        re.search(rf"(?m)^\s+{k} ([\d./]+)", parts.get(lan, "")) for k in ("address", "gateway")
    ]
    votes = {
        re.search(r"\bname: *(\S+)", n)[1]: int(re.search(r"quorum_votes: *(\d+)|$", n)[1] or 1)
        for n in re.findall(r"(?s)\bnode \{(.*?)\}", cluster)
    }
    return [f and f[1] for f in found], wan in parts, votes

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | known | ###
### --------- ###
# The hosts there were at the last backup. A host that left long ago can still
# have a file, so the newest file decides who belongs.
def known(folder, lan, wan):
    files = sorted(folder.glob("proxmox-*.tgz.enc"), key=lambda f: f.stat().st_mtime, reverse=True)
    parts = {f.name[8:-8]: had(f, lan, wan) for f in files}
    if not parts:
        return []
    newest = next(iter(parts))
    votes = parts[newest][2] or {newest: 1}
    return [
        (name, *parts[name][0], "yes" if parts[name][1] else "no", votes[name])
        for name in votes
        if name in parts and all(parts[name][0])
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | answers | ###
### ----------- ###
# Which of these addresses another machine on this port's network has. Asked
# the way computers find each other, so this one needs no address yet.
def answers(port, addresses, seconds=6):
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)) as s:
        s.bind((port, 0))
        s.settimeout(0.2)
        mac, found = s.getsockname()[4], set()
        end = time.monotonic() + seconds
        ask = 0
        while (now := time.monotonic()) < end:
            if now >= ask:
                ask = now + 1
                for a in addresses:
                    s.send(
                        b"\xff" * 6 + mac + struct.pack("!HHHBBH", 0x806, 1, 0x800, 6, 4, 1)
                        + mac + bytes(4) + bytes(6) + socket.inet_aton(a)
                    ) # fmt: skip
            try:
                got = s.recv(2048)
            except TimeoutError:
                continue
            if got[12:14] == b"\x08\x06" and got[20:22] == b"\x00\x02" and got[22:28] != mac:
                found.add(socket.inet_ntoa(got[28:32]))
    return found & set(addresses)

if __name__ == "__main__":
    here = json.loads(pathlib.Path("rebuild/opnsense.json").read_text())
    hosts = known(pathlib.Path("data"), here["lan_bridge"], here["wan_bridge"])
    up = answers(sys.argv[1], [h[1].split("/")[0] for h in hosts])
    for h in hosts:
        print("on" if h[1].split("/")[0] in up else "gone", *h)
