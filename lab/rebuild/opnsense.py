#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   opnsense.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Makes the OPNsense VM again: OPNsense's own image, the settings
#              in opnsense.json, and the last saved configuration.
#
#   Runs as:   root, on the Proxmox host. bootstrap/install.sh puts it in
#              /usr/local/lib/lab, where the page's job starts it. On a new
#              host there is no internet and no page yet, so it also works
#              alone from the unpacked infra backup.
#
#   Usage:     opnsense.py <command> (see USAGE below)
#
#   Returns:   0 on success. Non-zero with the reason if a step fails.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import atexit, bz2, getpass, hashlib, io, json, os, pathlib, random, re, shutil
import socket, struct, subprocess, sys, tarfile, tempfile, time, urllib.request
import xml.etree.ElementTree as ET

USAGE = """\
opnsense.py rebuild test   everything below on a copy with no way to the house or the modem,
                           then delete it
opnsense.py rebuild real   only when the real VM is gone
opnsense.py new|check|delete test|real    one step of it
opnsense.py image          download the image if it isn't here yet, and print where it is"""

HERE = pathlib.Path(__file__).resolve().parent
VM = json.loads((HERE / "opnsense.json").read_text())
MIRROR = "https://pkg.opnsense.org/releases/"
CACHE = pathlib.Path("/var/lib/lab-opnsense")
OWN = os.environ.get("CTID", "106")
os.environ["PATH"] = f"{HERE / 'bin'}:{os.environ['PATH']}"  # reaches the page on another host
UNFINISHED = "lab-unfinished"  # a VM without this tag is never deleted
NETNS, LAN, WAN = "labtest", "labtest0", "labtest1"  # bridges that lead nowhere
KEPT = "data/opnsense.tgz.enc"
DECRYPT = "openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass"

# Started inside OPNsense before it has read any settings.
LOAD = r"""set -e
mkdir -p /conf
cp /mnt/config.xml /conf/config.xml
chmod 640 /conf/config.xml
mkdir -p /usr/local/etc/rc.syshook.d/start
cp /mnt/report.sh /usr/local/etc/rc.syshook.d/start/99-lab
chmod 755 /usr/local/etc/rc.syshook.d/start/99-lab
echo "lab: configuration"" loaded"
"""
# Runs once, when OPNsense has started with the settings.
REPORT = r"""#!/bin/sh
# Written by rebuild/opnsense.py. Runs once and removes itself.
rm -f "$0"
missing=
for p in $(/usr/local/sbin/pluginctl -g system.firmware.plugins | tr , ' '); do pkg info -e "$p" || missing="$missing $p"; done
line="lab: report"" version=$(opnsense-version -v) host=$(hostname) rules=$(pfctl -sr | wc -l | tr -d ' ') missing=$(echo $missing | tr ' ' ,) end"
if [ -c /dev/ttyu0 ]; then echo "$line" > /dev/ttyu0; fi
@REAL@
exit 0
"""
# The plugins in the settings are not in the image. This is OPNsense's own update, told
# to install what is missing.
# It starts after four minutes, so it does not restart services while "check" looks at them.
UPDATE = r"""cat > /tmp/lab-update.sh <<'X'
sleep 240
for i in $(jot 360); do
    host -W 2 pkg.opnsense.org >/dev/null 2>&1 && exec /usr/local/opnsense/scripts/firmware/launcher.sh update sync
    sleep 10
done
X
daemon -f sh /tmp/lab-update.sh"""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | say | ###
### ------- ###
# Prints progress to stderr. Stdout is for the result.
def say(text):
    print(text, file=sys.stderr, flush=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | run | ###
### ------- ###
# Runs a command and returns what it prints. Stops when it fails.
def run(*cmd, ok=(0,), **kw):
    r = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    if r.returncode not in ok:
        sys.exit(f"{' '.join(cmd[:3])} failed: {(r.stderr.strip() or r.stdout.strip())[-500:]}")
    return r.stdout

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | exists | ###
### ---------- ###
# Whether Proxmox has this VM.
def exists(number):
    return (
        subprocess.run(
            ["qm", "status", str(number)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        ).returncode
        == 0
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | unfinished | ###
### -------------- ###
# Whether an unfinished rebuild left this VM. Only those are ever deleted.
def unfinished(number):
    return (
        re.search(rf"^tags:.*\b{UNFINISHED}\b", run("qm", "config", str(number)), re.M) is not None
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | numbers | ###
### ----------- ###
# 26.10 is newer than 26.7. Takes the first version in a file name or a
# path.
def numbers(name):
    return [int(n) for n in re.search(r"\d+(\.\d+)+", pathlib.Path(name).name)[0].split(".")]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | digest | ###
### ---------- ###
# The SHA-256 of a file.
def digest(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | fetch | ###
### --------- ###
# Opens a file on OPNsense's mirror.
def fetch(path):
    return urllib.request.urlopen(MIRROR + path, timeout=60)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | image | ###
### --------- ###
# OPNsense's own ready-made disk for the version in use, or the newest when
# that is not known. Returns where it is.
def image(version):
    series = ".".join(version.split(".")[:2])
    for folder in (CACHE, HERE.parent):
        for f in sorted(
            folder.glob(f"OPNsense-{series or '*'}*-nano-amd64.img.bz2"), key=numbers, reverse=True
        ):
            total = f.with_name(f.name + ".sha256")
            if total.exists() and digest(f) == total.read_text().split()[0]:
                return f
    CACHE.mkdir(mode=0o700, exist_ok=True)
    try:
        series = series or max(
            re.findall(r'href="(\d\d\.\d+)/"', fetch("").read().decode()), key=numbers
        )
        listed = re.findall(
            r'href="(OPNsense-[\d.]+-checksums-amd64\.sha256)"', fetch(series + "/").read().decode()
        )
        name, total = re.search(
            r"\((OPNsense-[\d.]+-nano-amd64\.img\.bz2)\) = ([0-9a-f]{64})",
            fetch(f"{series}/{max(listed, key=numbers)}").read().decode(),
        ).groups()
        say(f"Downloading {name} (about 500 MB)...")
        part = CACHE / (name + ".part")
        with fetch(f"{series}/{name}") as r, open(part, "wb") as f:
            shutil.copyfileobj(r, f, 2**20)
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(
            f"OPNsense's image can't be downloaded ({e}). Without internet, put the "
            "OPNsense-*.img.bz2 and .sha256 files from the backup next to infra-backup.tgz"
        )
    if digest(part) != total:
        part.unlink()
        sys.exit("The downloaded OPNsense image is damaged. It was deleted, so try again")
    for old in CACHE.glob("OPNsense-*-nano-amd64.img.bz2*"):
        if old != part:
            old.unlink()
    part.rename(CACHE / name)
    (CACHE / (name + ".sha256")).write_text(total + "\n")
    return CACHE / name

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | config | ###
### ---------- ###
# The last saved config.xml and the version it came from. It is full of
# keys, so it only ever goes to memory (/run).
def config():
    alone = HERE.parent / KEPT
    if alone.exists():
        word = os.environ.get("STATE_PASSPHRASE") or getpass.getpass(
            "State passphrase (from your password manager): "
        )
        r = subprocess.run(
            [*DECRYPT.split(), "env:LAB_PASS", "-in", str(alone)],
            env={**os.environ, "LAB_PASS": word},
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        why = "That passphrase does not open the backup"
    else:
        opened = (
            f"set -o pipefail; {DECRYPT} file:<(python3 -Ic \"import json; "
            "print(json.load(open('/etc/lab/secrets.json'))['state_passphrase'])\") -in "
            f"/var/lib/lab/{KEPT}"
        )
        r = subprocess.run(
            ["pct", "exec", OWN, "--", "bash", "-c", opened],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        why = "There is no copy of OPNsense's settings yet. Run infra-backup on the Proxmox host"
    try:
        if r.returncode:
            raise ValueError
        with tarfile.open(fileobj=io.BytesIO(r.stdout)) as t:
            files = {m.name: t.extractfile(m).read() for m in t if m.isfile()}
        text, version = files["config.xml"], files["version"].decode()
    except (ValueError, KeyError, tarfile.TarError):
        sys.exit(why)
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        root = None
    if root is None or root.tag != "opnsense" or root.find("interfaces/lan") is None:
        sys.exit("The saved OPNsense settings are damaged")
    return text, root, version

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Serial | ###
### ---------- ###
# The VM's serial port, where OPNsense's image talks.
class Serial:

    def __init__(self, number):
        self.s, self.seen = socket.socket(socket.AF_UNIX), ""
        for _ in range(50):
            try:
                return self.s.connect(f"/var/run/qemu-server/{number}.serial0")
            except OSError:
                time.sleep(0.2)
        sys.exit("The new VM did not start")

    def expect(self, pattern, seconds, doing):
        end = time.monotonic() + seconds
        while not (m := re.search(pattern, self.seen)):
            self.s.settimeout(max(end - time.monotonic(), 0.01))
            try:
                more = self.s.recv(65536)
            except TimeoutError:
                more = b""
            if not more:
                sys.exit(
                    f"OPNsense got stuck while {doing}. The last it said: "
                    f"{' / '.join(self.seen.split(chr(10))[-6:]).replace(chr(13), '')[-500:]}"
                )
            self.seen += more.decode(errors="replace")
        self.seen = self.seen[m.end() :]
        return m

    def send(self, text):
        self.s.sendall(text.encode())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | ready_for_real | ###
### ------------------ ###
# Stops unless the real VM is gone and this host's network is ready for it.
def ready_for_real():
    if exists(VM["id"]):
        sys.exit(
            f"VM {VM['id']} is still there, so nothing was done. If it is broken for good, "
            "delete it in Proxmox first"
        )
    for key in ("lan_bridge", "wan_bridge"):
        if not pathlib.Path("/sys/class/net", VM[key], "bridge").exists():
            sys.exit(
                f"This host has no {VM[key]} yet. In Proxmox, open the host → Network and create "
                f"it: {VM['lan_bridge']} with the port to the house switch and 'VLAN aware' "
                f"ticked, {VM['wan_bridge']} with the port to the modem and no address"
            )
    if (
        pathlib.Path("/sys/class/net", VM["lan_bridge"], "bridge/vlan_filtering")
        .read_text()
        .strip()
        != "1"
    ):
        sys.exit(
            f"{VM['lan_bridge']} is not VLAN aware, so the other networks would not work. Tick "
            "'VLAN aware' on it in Proxmox, host → Network"
        )
    if (
        subprocess.run(
            ["ping", "-c", "2", "-W", "1", "-w", "5", VM["address"]], stdout=subprocess.DEVNULL
        ).returncode
        == 0
    ):
        sys.exit(f"Something already answers at {VM['address']}, OPNsense's address")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | nowhere | ###
### ----------- ###
# Two bridges without a port, and one pretend device on the LAN side.
def nowhere(up):
    for cmd in [
        ["ip", "netns", "del", NETNS],
        ["ip", "link", "del", "labtest-v"],
        ["ip", "link", "del", LAN],
        ["ip", "link", "del", WAN],
    ]:
        subprocess.run(cmd, stderr=subprocess.DEVNULL)
    if up:
        for cmd in (
            f"link add {LAN} type bridge",
            f"link add {WAN} type bridge",
            f"link set {LAN} up",
            f"link set {WAN} up",
            f"netns add {NETNS}",
            f"link add labtest-v type veth peer name eth0 netns {NETNS}",
            f"link set labtest-v master {LAN} up",
            f"-n {NETNS} link set eth0 up",
        ):
            run("ip", *cmd.split())
        # Debian drops answers from addresses it has no route to. A device that
        # is still asking for its address has no routes.
        run(
            "ip",
            "netns",
            "exec",
            NETNS,
            "sysctl",
            "-qw",
            "net.ipv4.conf.all.rp_filter=0",
            "net.ipv4.conf.eth0.rp_filter=0",
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | new | ###
### ------- ###
# Makes the VM: the image as its disk, and the saved settings for its first
# start. A test copy gets a network that leads nowhere.
def new(real):
    number = VM["id"] if real else VM["test_id"]
    if real:
        ready_for_real()
    elif exists(number):
        sys.exit(
            f"VM {number} is still there from an earlier try. Remove it with: {HERE}/opnsense.py "
            "delete test"
        )
    text, root, version = config()
    packed = image(version)
    with (
        tempfile.TemporaryDirectory(dir="/run") as tmp,
        tempfile.TemporaryDirectory(dir="/var/tmp") as big,
    ):
        tmp, disk = pathlib.Path(tmp), pathlib.Path(big, "opnsense.raw")
        say("Unpacking the image...")
        with bz2.open(packed) as src, open(disk, "wb") as out:
            while block := src.read(2**20):
                out.seek(len(block), 1) if not block.strip(b"\0") else out.write(block)
            out.truncate()
        (tmp / "cd").mkdir()
        (tmp / "cd/config.xml").write_bytes(text)
        (tmp / "cd/load.sh").write_text(LOAD)
        (tmp / "cd/report.sh").write_text(REPORT.replace("@REAL@", UPDATE if real else ""))
        run(
            "genisoimage",
            "-quiet",
            "-r",
            "-J",
            "-V",
            "LAB",
            "-o",
            str(tmp / "config.iso"),
            str(tmp / "cd"),
        )
        if not real:
            nowhere(True)
        lan, wan = (VM["lan_bridge"], VM["wan_bridge"]) if real else (LAN, WAN)
        say(f"Creating VM {number}...")
        run(
            "qm",
            "create",
            str(number),
            "--name",
            VM["name"] + ("" if real else "-test"),
            "--tags",
            UNFINISHED,
            "--ostype",
            "other",
            "--cpu",
            "host",
            "--cores",
            str(VM["cores"]),
            "--memory",
            str(VM["memory_mb"] if real else 2048),
            "--balloon",
            str(VM["memory_min_mb"] if real else 0),
            "--scsihw",
            "virtio-scsi-pci",
            "--net0",
            f"virtio={VM['lan_mac']},bridge={lan}",
            "--net1",
            f"virtio={VM['wan_mac']},bridge={wan}",
            "--serial0",
            "socket",
            "--agent",
            "1",
            "--tablet",
            "0",
            "--onboot",
            "1" if real else "0",
        )
        run(
            "qm",
            "set",
            str(number),
            "--scsi0",
            f"{VM['storage']}:0,import-from={disk}",
            "--boot",
            "order=scsi0",
        )
        disk.unlink()
        run("qm", "resize", str(number), "scsi0", f"{VM['disk_gb']}G")
        say("Starting it and loading the settings...")
        # Proxmox only takes files from its storages, but any block device. As a
        # CD it would look for a real drive, so it goes in as a disk.
        # The loop device goes away by itself once the VM lets go of it.
        loop = run("losetup", "--read-only", "--find", "--show", str(tmp / "config.iso")).strip()
        atexit.register(subprocess.run, ["losetup", "--detach", loop], stderr=subprocess.DEVNULL)
        run("qm", "set", str(number), "--scsi1", f"{loop},ro=1,backup=0")
        run("qm", "start", str(number))
        port = Serial(number)
        port.expect("start the configuration importer:", 600, "starting")
        port.send(" ")
        port.expect("leave blank to exit: ", 120, "opening its importer")
        port.send("!\n")
        port.expect(r"[#%] $", 30, "opening its importer")
        port.send(
            "sh -c 'mount -t cd9660 /dev/iso9660/LAB /mnt && sh /mnt/load.sh; umount /mnt'; exit\n"
        )
        port.expect("lab: configuration loaded", 60, "loading the settings")
        port.expect("leave blank to exit: ", 60, "loading the settings")
        port.send("\n")
        r = port.expect(
            r"lab: report version=(\S*) host=(\S*) rules=(\d*) missing=(\S*) end",
            1200,
            "starting with the settings",
        )
        # The settings must not stay behind on a disk the VM can read.
        run("qm", "set", str(number), "--delete", "scsi1")
    want = f"{root.findtext('system/hostname')}.{root.findtext('system/domain')}"
    if r[2] != want:
        sys.exit(f"OPNsense started as {r[2]}, not as {want}, so it did not take the settings")
    if int(r[3] or 0) < 10:
        sys.exit("OPNsense started without its firewall rules")
    print(
        f"OPNsense {r[1]} started as {want} with {r[3]} firewall rules"
        + (
            f". Not in the image, installed once it has internet: {r[4].replace(',', ', ')}"
            if r[4]
            else ""
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | ask_dns | ###
### ----------- ###
# Whether a DNS server finds this name.
def ask_dns(name, server):
    q = (
        struct.pack(">6H", 4242, 0x100, 1, 0, 0, 0)
        + b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
        + b"\0"
        + struct.pack(">2H", 1, 1)
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(3)
        s.sendto(q, (server, 53))
        a = s.recv(2048)
    return a[:2] == q[:2] and a[3] & 15 == 0 and struct.unpack(">H", a[6:8])[0] > 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | ask_dhcp | ###
### ------------ ###
# What a new device does first: shout for an address and see who answers.
def ask_dhcp(card):
    mac = bytes([2, *random.randbytes(5)])
    q = (
        struct.pack(">4BI2H16x6s202x4s", 1, 1, 6, 0, 4242, 0, 0x8000, mac, b"\x63\x82\x53\x63")
        + b"\x35\x01\x01\xff"
    )
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, card.encode())
        # Every address, because a new device has none yet. The line above keeps
        # it to this one card.
        s.bind(("", 68))
        s.settimeout(5)
        s.sendto(q, ("255.255.255.255", 67))
        a = s.recv(2048)
    return socket.inet_ntoa(a[16:20])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | probe | ###
### --------- ###
# As a device in the house would. For the copy this runs inside the pretend
# network.
def probe(name, port, real):
    def patiently(what, do):
        for _ in range(30):
            try:
                if found := do():
                    return found
            except OSError:
                pass
            time.sleep(4)
        sys.exit(what)

    lan = VM["address"]
    if not real:
        given = patiently("OPNsense gives out no addresses", lambda: ask_dhcp("eth0"))
        run("ip", "addr", "replace", f"{given}/24", "dev", "eth0")
    patiently("OPNsense does not answer DNS questions", lambda: ask_dns(name, lan))
    patiently(
        "OPNsense's own page does not open",
        lambda: socket.create_connection((lan, port), 3).close() or True,
    )
    if real:
        patiently(
            "OPNsense works, but has no internet yet. Unplug the modem for a minute, plug it "
            "back in, then check again",
            lambda: ask_dns("pkg.opnsense.org", lan),
        )
    print(
        "It answers DNS and opens its page"
        + (
            ", and the internet works"
            if real
            else f", and gave a pretend device the address {given}"
        )
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | check | ###
### --------- ###
# Checks that the firewall works: its page, DNS and DHCP all have to answer.
def check(real):
    number = VM["id"] if real else VM["test_id"]
    if not exists(number):
        sys.exit(f"There is no VM {number}")
    root = config()[1]
    port = root.findtext("system/webgui/port") or (
        "80" if root.findtext("system/webgui/protocol") == "http" else "443"
    )
    inside = [] if real else ["ip", "netns", "exec", NETNS]
    print(
        run(
            *inside,
            sys.executable,
            str(HERE / "opnsense.py"),
            "probe",
            f"{root.findtext('system/hostname')}.{root.findtext('system/domain')}",
            port,
            "real" if real else "test",
        ),
        end="",
    )
    if real:
        run("qm", "set", str(number), "--delete", "tags")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | delete | ###
### ---------- ###
# Deletes the VM, but only one that an unfinished rebuild left.
def delete(real):
    number = VM["id"] if real else VM["test_id"]
    if exists(number):
        if not unfinished(number):
            sys.exit(f"VM {number} was not left by an unfinished rebuild, so it stays")
        run("qm", "stop", str(number))
        run("qm", "destroy", str(number), "--purge", "1")
    if not real:
        nowhere(False)

if __name__ == "__main__":
    match sys.argv[1:]:
        case ["image"]:
            print(image(config()[2]))
        case ["probe", name, port, mode]:
            probe(name, int(port), mode == "real")
        case ["new" | "check" | "delete" as step, "real" | "test" as mode]:
            {"new": new, "check": check, "delete": delete}[step](mode == "real")
        case ["rebuild", "real" | "test" as mode]:
            new(mode == "real")
            check(mode == "real")
            if mode == "test":
                delete(False)
                print("The copy is deleted")
        case _:
            sys.exit(USAGE)
