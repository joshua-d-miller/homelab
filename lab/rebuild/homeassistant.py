#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   homeassistant.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-30
#   Updated:   2026-12-30
#
#   Purpose:   Builds the Home Assistant VM on this Proxmox host: Home
#              Assistant's own image, the VM settings the page wrote down in
#              homeassistant.json, and the newest backup Home Assistant made.
#              Its first start page takes that backup, just as by hand.
#
#              A test never loads the backup. A second copy of the house would
#              switch the same lights and send the same messages. It only
#              checks that the image starts, takes the file, and that the key
#              opens it.
#
#   Runs as:   root, on the Proxmox host with the page. The page needs
#              Home Assistant's backup key: lab setup asks for it.
#
#   Usage:     See USAGE below.
#
#   Returns:   0 and one line about the result. Non-zero with the reason if it
#              does not work.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-30 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import base64, gzip, hashlib, json, lzma, os, pathlib, re, shutil, subprocess, sys, tempfile, time
import urllib.error, urllib.request

USAGE = """homeassistant.py new|check|delete test|real    one step of it"""

# The version Home Assistant gives everyone. GitHub's newest can be one it still tries out.
STABLE = "https://version.home-assistant.io/stable.json"
RELEASE = "https://api.github.com/repos/home-assistant/operating-system/releases/tags/"
OWN, SYNC = os.environ.get("CTID", "106"), os.environ.get("SYNCTHING_CTID", "204")
os.environ["PATH"] = f"/usr/local/lib/lab/bin:{os.environ['PATH']}"  # also guests on other hosts
UNFINISHED = "lab-unfinished"  # a VM without this tag is never deleted
TEST = 901
# What Home Assistant saved itself, and the copy infra-backup keeps next to the page's own backup.
SAVED = "/srv/syncthing/HomeAssistant/*.tar /srv/syncthing/InfraBackup/homeassistant.tar"
NETWORK = "/etc/NetworkManager/system-connections"
# The page can write homeassistant.json, so only plain settings of a VM are taken from it.
SETTINGS = (
    r"name|cores|cpu|memory|balloon|machine|scsihw|ostype|localtime|onboot|startup|net\d|usb\d"
)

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
### -------- ###
### | page | ###
### -------- ###
# Runs a command in the page's container and returns the bytes it prints.
def page(why, *cmd):
    r = subprocess.run(
        ["pct", "exec", OWN, "--", *cmd], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    if r.returncode:
        sys.exit(why)
    return r.stdout

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | wanted | ###
### ---------- ###
# The VM as the page wrote it down.
def wanted():
    vm = json.loads(
        page(
            "The page has no homeassistant.json yet. Run 'Copy settings into the code' first",
            "cat",
            "/opt/homelab-private/rebuild/homeassistant.json",
        )
    )
    for k, v in vm["settings"].items():
        if not re.fullmatch(SETTINGS, k) or not re.fullmatch(r"[\w=,:.+ -]+", str(v)):
            sys.exit(f"homeassistant.json has a setting that is not allowed: {k}")
    if not re.fullmatch(r"[\w-]+", vm["storage"]):
        sys.exit("homeassistant.json names no storage")
    return {**vm, "id": int(vm["id"]), "disk_gb": int(vm["disk_gb"])}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | key | ###
### ------- ###
# The key that opens Home Assistant's backups.
def key():
    found = json.loads(page("The page has no logins yet", "cat", "/etc/lab/secrets.json")).get(
        "ha_backup_key"
    )
    if not found:
        sys.exit("The page does not have Home Assistant's backup key yet. Run lab setup in infra")
    return found

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | newest | ###
### ---------- ###
# The newest backup in the Syncthing container.
def newest():
    r = subprocess.run(
        ["pct", "exec", SYNC, "--", "sh", "-c", f"ls -t {SAVED} 2>/dev/null | head -n 1"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if not r.stdout.strip():
        sys.exit("There is no backup of Home Assistant in the Syncthing container")
    return r.stdout.strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | image | ###
### --------- ###
# Downloads Home Assistant's own disk, checks it, and unpacks it to a file.
def image(folder):
    disk = folder / "haos.qcow2"
    try:
        with urllib.request.urlopen(STABLE, timeout=60) as r:
            version = json.load(r)["hassos"]["ova"]
        with urllib.request.urlopen(RELEASE + version, timeout=60) as r:
            release = json.load(r)
        name = f"haos_ova-{release['tag_name']}.qcow2.xz"
        a = next(a for a in release["assets"] if a["name"] == name)
        say(f"Downloading {name} ({a['size'] >> 20} MB)...")
        with (
            urllib.request.urlopen(a["browser_download_url"], timeout=60) as r,
            open(folder / name, "wb") as f,
        ):
            shutil.copyfileobj(r, f, 2**20)
    except (OSError, ValueError, KeyError, StopIteration) as e:
        sys.exit(f"Home Assistant's image can't be downloaded ({type(e).__name__}: {e})")
    with open(folder / name, "rb") as f:
        if a["digest"] != "sha256:" + hashlib.file_digest(f, "sha256").hexdigest():
            sys.exit("The downloaded Home Assistant image is damaged. Try again")
    say("Unpacking it...")
    with lzma.open(folder / name) as src, open(disk, "wb") as out:
        shutil.copyfileobj(src, out, 2**20)
    (folder / name).unlink()
    return disk, release["tag_name"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | inside | ###
### ---------- ###
# Runs a script in Home Assistant OS, through the guest agent.
def inside(number, script, stdin=None):
    said = json.loads(
        run(
            *("qm", "guest", "exec", str(number), "--timeout", "120"),
            *(("--pass-stdin", "1") if stdin is not None else ()),
            *("--", "sh", "-c", script),
            input=stdin,
        )
    )
    if said.get("exitcode") != 0:
        sys.exit(f"Home Assistant OS said: {(said.get('err-data') or 'nothing').strip()[-400:]}")
    return said.get("out-data", "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | ask | ###
### ------- ###
# Asks Home Assistant something: (status, answer). Status 0 when nothing
# answers.
def ask(url, body=None, timeout=20):
    data = None if body is None else json.dumps(body).encode()
    # A proxy that this host uses for the internet knows nothing of the house.
    way = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with way.open(
            urllib.request.Request(url, data, {"Content-Type": "application/json"}), timeout=timeout
        ) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode(errors="replace")
    except (OSError, ValueError):
        return 0, None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | patiently | ###
### ------------- ###
# Tries again until it works, or stops with what went wrong.
def patiently(minutes, what, do):
    end = time.monotonic() + minutes * 60
    while not (found := do()):
        if time.monotonic() > end:
            sys.exit(what)
        time.sleep(5)
    return found

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | addresses | ###
### ------------- ###
# Where this VM can answer in the house now. A new Home Assistant uses port
# 80, older ones 8123, and a backup brings back what it had.
# shortcut: not one that has its own certificate. Add https when somebody has that.
def addresses(number):
    r = subprocess.run(
        ["qm", "guest", "cmd", str(number), "network-get-interfaces"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if r.returncode:
        return []
    return [
        f"http://{a['ip-address']}:{port}"
        for port in (80, 8123)
        for card in json.loads(r.stdout)
        if card["name"].startswith("e")
        for a in card.get("ip-addresses", [])
        if a["ip-address-type"] == "ipv4"
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | new_page | ###
### ------------ ###
# Where a Home Assistant without an owner answers. Its restore page is only
# there until it has one.
def new_page(number):
    for at in addresses(number):
        code, said = ask(f"{at}/api/onboarding/backup/info", timeout=5)
        # While it still starts, it takes no backup.
        if code == 200 and said["state"] == "idle":
            return f"{at}/api/onboarding/backup"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | owned | ###
### --------- ###
# Whether a Home Assistant that has an owner runs there.
def owned(number):
    return any(
        ask(f"{at}/api/", timeout=5)[0] == 401
        and ask(f"{at}/api/onboarding/backup/info", timeout=5)[0] in (401, 404)
        for at in addresses(number)
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | create | ###
### ---------- ###
# Creates the VM from Home Assistant's image and starts it.
def create(number, vm, real):
    has = dict(vm["settings"])
    if not real:
        # Its own network card, in the same network. None of the rest it has in the house.
        bridge = re.search(r"bridge=(\w+)", has["net0"])[1]
        has = {k: v for k, v in has.items() if not re.match(r"net|usb|onboot|startup|balloon", k)}
        has.update(
            name=f"{vm['settings']['name']}-test", net0=f"virtio,bridge={bridge}", memory=2048
        )
    with tempfile.TemporaryDirectory(dir="/var/tmp") as tmp:
        disk, version = image(pathlib.Path(tmp))
        say(f"Creating VM {number}...")
        run(
            *("qm", "create", str(number), "--tags", UNFINISHED, "--bios", "ovmf", "--agent", "1"),
            # Without Microsoft's keys, or its start program is refused.
            *("--efidisk0", f"{vm['storage']}:0,efitype=4m,pre-enrolled-keys=0"),
            *("--scsi0", f"{vm['storage']}:0,import-from={disk},discard=on,ssd=1"),
            *("--boot", "order=scsi0"),
            *(x for k, v in has.items() for x in (f"--{k}", str(v))),
        )
    run("qm", "resize", str(number), "scsi0", f"{vm['disk_gb']}G")
    run("qm", "start", str(number))
    return version

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | upload | ###
### ---------- ###
# Gives Home Assistant the backup and returns what it says about it.
def upload(url, file):
    cat = subprocess.Popen(["pct", "exec", SYNC, "--", "cat", file], stdout=subprocess.PIPE)
    said = run(
        *("curl", "-sS", "--fail-with-body", "--noproxy", "*", "--max-time", "1800"),
        *("-F", "file=@-;filename=backup.tar;type=application/x-tar"),
        f"{url}/upload?agent_id=hassio.local",
        ok=range(256),
        stdin=cat.stdout,
    )
    cat.stdout.close()
    if cat.wait():
        sys.exit(f"{file} could not be read")
    if '"backup_id"' not in said:
        sys.exit(f"Home Assistant did not take {file}: {said.strip()[:300] or 'no answer'}")
    name = json.loads(said)["backup_id"]
    found = [b for b in ask(f"{url}/info", timeout=60)[1]["backups"] if b["backup_id"] == name]
    if not found or not found[0].get("homeassistant_included"):
        sys.exit(f"Home Assistant does not see its settings in {file}")
    return found[0]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | load | ###
### -------- ###
# Loads the backup, with everything that is in it, and waits for the house.
# Returns what Home Assistant could not bring back, an app for example.
def load(number, url, b):
    code, said = ask(
        f"{url}/restore",
        {
            "backup_id": b["backup_id"],
            "agent_id": "hassio.local",
            "password": key(),
            "restore_addons": [a["slug"] for a in b["addons"]],
            "restore_database": b["database_included"],
            "restore_folders": b["folders"],
        },
        1800,
    )
    if code >= 400:
        sys.exit(
            "The backup key does not open this backup. Correct it with lab setup"
            if "incorrect_password" in said
            else f"Home Assistant did not load its backup: {said[:300]}"
        )
    # It goes away while it loads, so no answer at all is fine.
    patiently(60, "Home Assistant did not come back with its backup", lambda: owned(number))

    wrong = set()

    def quiet():
        said = json.loads(inside(number, "ha jobs info --raw-json || echo '{}'") or "{}")
        jobs = (said.get("data") or {}).get("jobs")
        for j in (todo := list(jobs or [])):
            todo += j["child_jobs"]
            wrong.update(e["message"] for e in j["errors"])
        return jobs is not None and all(j["done"] for j in jobs)

    patiently(30, "Home Assistant is back, but is not done with its apps", quiet)
    return wrong

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | network | ###
### ----------- ###
# Puts the settings of its network cards back. They are part of Home
# Assistant OS, and not in its backups.
def network(number):
    opened = (
        "set -o pipefail; openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -pass "
        "file:<(python3 -Ic \"import json; "
        "print(json.load(open('/etc/lab/secrets.json'))['state_passphrase'])\") "
        "-in /var/lib/lab/data/homeassistant.tgz.enc"
    )
    files = page("The settings of its network cards can't be opened", "bash", "-c", opened)
    inside(
        number,
        f"base64 -d > /tmp/net.tar && tar -tf /tmp/net.tar >/dev/null && rm -f {NETWORK}/* && "
        f"tar -C / -xf /tmp/net.tar {NETWORK[1:]} && rm /tmp/net.tar && sync",
        base64.b64encode(gzip.decompress(files)).decode(),
    )
    run("qm", "reboot", str(number), "--timeout", "300")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | new | ###
### ------- ###
# Builds the VM. The real one also gets its backup and its network back.
def new(real):
    vm, file, _ = wanted(), newest(), key()
    number = vm["id"] if real else TEST
    if exists(number):
        sys.exit(f"VM {number} is still there, so nothing was done")
    version = create(number, vm, real)
    say("Waiting for its first start. It downloads Home Assistant, about 1 GB...")
    url = patiently(45, "Home Assistant did not start", lambda: new_page(number))
    say(f"Giving it {pathlib.Path(file).name}...")
    b = upload(url, file)
    wrong = set()
    if real:
        say("Loading it. This can take a while...")
        wrong = load(number, url, b)
        network(number)
    print(
        f"Home Assistant OS {version} "
        + (f"with the backup of {b['date'][:16].replace('T', ' ')}" if real else "started")
        + f", {len(b['addons'])} apps"
        + ("" if real else f" in the backup of {b['date'][:16].replace('T', ' ')}")
        + (f". Not everything came back: {'; '.join(sorted(wrong))[:600]}" if wrong else "")
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | check | ###
### --------- ###
# The real one has to run with its owner. For the copy: the key opens the
# backup, tried with Home Assistant's own code.
def check(real):
    number = wanted()["id"] if real else TEST
    if not exists(number):
        sys.exit(f"There is no VM {number}")
    if real:
        patiently(20, "Home Assistant does not answer", lambda: owned(number))
        run("qm", "set", str(number), "--delete", "tags")
        print("It runs, with its accounts and settings")
        return
    said = inside(
        number,
        "docker cp \"$(ls -t /mnt/data/supervisor/backup/*.tar | head -n 1)\" "
        "homeassistant:/lab.tar >&2 && docker exec -i homeassistant python3 -c '"
        "import pathlib, sys; from homeassistant.components.backup.util import validate_password; "
        'print("opens", validate_password(pathlib.Path("/lab.tar"), sys.stdin.read()))\'',
        key(),
    )
    if "opens True" not in said:
        sys.exit("The backup key does not open this backup. Correct it with lab setup")
    print("It starts, takes the backup, and your key opens it. The copy did not load it")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | delete | ###
### ---------- ###
# Deletes the VM, but only one that an unfinished rebuild left.
def delete(real):
    number = wanted()["id"] if real else TEST
    if exists(number):
        if not unfinished(number):
            sys.exit(f"VM {number} was not left by an unfinished rebuild, so it stays")
        run("qm", "stop", str(number))
        run("qm", "destroy", str(number), "--purge", "1")

if __name__ == "__main__":
    match sys.argv[1:]:
        case ["new" | "check" | "delete" as step, "real" | "test" as mode]:
            {"new": new, "check": check, "delete": delete}[step](mode == "real")
        case _:
            sys.exit(USAGE)
