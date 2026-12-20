#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   hk-provision
#
#   Version:   1.7.3
#   Author:    Joshua Miller
#   Created:   2026-12-20
#   Updated:   2026-12-20
#
#   Purpose:   Brings a Meross HomeKit device back after a factory reset, and
#              moves a new one into Home Assistant, with no manual steps.
#              A reset device loses its Wi-Fi and its pairing, and its
#              HomeKit pairing ID changes. For each device in the vault this:
#                1. spots the device's setup hotspot (Meross_SW_xxxx)
#                2. joins it and sends the IoT Wi-Fi settings
#                3. removes the dead Home Assistant entry and pairs the device
#                   again with the setup code from the vault
#                4. puts the saved entity IDs, name and area back. With pin
#                   set up, the HA HomeKit Bridge and Apple Home never notice. A device with
#                   nothing saved is named from its vault label instead:
#                   "Area | Device" gives it that name and puts it in that
#                   HA area.
#
#   Runs as:   root, as homekit-provisioner.service, on a host that has a
#              Wi-Fi radio the Meross hotspots can reach (a container works if
#              the radio is handed to it). Needs iw, ip and python3-aiohttp.
#
#   Usage:     hk-provision run | learn | name <last4> [label] | add <last4>
#                            | host <last4> [address|auto] | meross-probe
#                            | meross-link <last4> | sync [--check]
#                            | pin [--apply] | set-wifi | set-token
#                            | hotspot-probe <hotspot> | selftest
#                run         the service loop; scans for hotspots forever
#                learn       save how every vault device looks in HA right now
#                name        name a paired device from its vault label (give
#                            a label to change it first)
#                add         put a device in the vault (code typed hidden)
#                set-wifi    store the IoT Wi-Fi name and password
#                set-token   store the Home Assistant access token
#                host        show or set the address Meross LAN uses: a static IP or
#                            name, or "auto" to use the DNS name worked out from
#                            the label (same rule as the dns-sync tool)
#                meross-probe  show what Meross LAN's setup asks for, adds nothing
#                meross-link add a device to Meross LAN (firmware visibility),
#                            name and label it, put it in its area, and hide
#                            its everyday entities, leaving the update entity
#                            (or update button) shown
#                hotspot-probe  join a reset device's setup hotspot and print what it
#                            says about itself (pause the service first)
#                sync        for every vault device: name it if nothing is saved,
#                            then add it to Meross LAN or tidy it. --check only
#                            reports. One line each, then pin (below);
#                            exits 1 if any failed
#                pin         keep Apple Home's accessories the same after a
#                            reset: moves each device's HomeKit Bridge
#                            accessory ID to its entity ID. Needs homekit/ha/
#                            set up in HA. --apply makes the change (the
#                            bridge stops for a few seconds)
#                selftest    check the helpers, needs no network or radio
#              <last4> is the last four hex digits of the device's MAC.
#
#   Returns:   run loops forever. The other commands exit 0 on success.
#
#   Known limitations
#     - Only recovers devices whose setup hotspot is named <name>xxxx (name =
#       Meross_SW_, Meross_SL_ or Meross_MG_ by default, or "hotspots" in
#       the vault), and
#       whose MAC starts with an allowed prefix (MEROSS_OUIS by default, or
#       "prefixes" in the vault).
#     - Matches devices by the last four hex digits of their MAC, never by
#       pairing ID (the pairing ID changes on every reset).
#     - A new device is named and given an entity ID, but it still has to be
#       added to the HA HomeKit Bridge's entity list once, and given a room in
#       Apple Home. Run sync (or pin --apply) after that, before its first
#       reset, or Apple Home sees it as new after the reset.
#     - pin relies on how HA's HomeKit Bridge looks up accessory IDs (unique ID
#       first, then entity ID) and edits the bridge's storage file through a
#       shell_command; a change to either in HA could undo it. pin shows the
#       state each time it runs.
#     - Devices are handled one at a time.
#     - The Meross LAN link drives that integration's setup flow without having
#       its source: it follows whatever steps Home Assistant returns and stops
#       with a message if they are not what it expects. Run meross-probe first.
#     - Meross LAN is told the device's address once; a DNS name keeps working
#       when the IP changes, a bare IP may not. The automatic name follows the
#       dns-sync rule (device first, then area, letters and digits only), so it
#       does not know about a custom name set after ";" in names.ini; set a
#       static host for those.
#     - learn and name take full effect within ten minutes, when the running
#       service next refreshes its own copy.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.7.3   | 2026-12-20 | Joshua Miller | Meross_MG_ (the MSG200 garage   |
#   |         |            |               | opener's hotspot) is looked for |
#   |         |            |               | by default.                     |
#   | 1.7.2   | 2026-12-20 | Joshua Miller | A command (learn, sync) saving  |
#   |         |            |               | at the same moment as the       |
#   |         |            |               | service no longer crashes: each |
#   |         |            |               | process has its own temp file.  |
#   | 1.7.1   | 2026-12-20 | Joshua Miller | A device with several accessor- |
#   |         |            |               | ies (garage opener doors, two-  |
#   |         |            |               | outlet plug) puts them on other |
#   |         |            |               | HA devices. learn, restore and  |
#   |         |            |               | pin now find them by pairing ID.|
#   | 1.7.0   | 2026-12-20 | Joshua Miller | New: pin. A reset gave the      |
#   |         |            |               | device a new unique ID, so the  |
#   |         |            |               | HomeKit Bridge gave Apple Home  |
#   |         |            |               | a new accessory (name, room and |
#   |         |            |               | automations lost). pin keys the |
#   |         |            |               | accessory ID to the entity ID,  |
#   |         |            |               | which restore keeps. sync runs  |
#   |         |            |               | it. Needs homekit/ha/ in HA.    |
#   | 1.6.3   | 2026-12-20 | Joshua Miller | sync no longer fails on every  |
#   |         |            |               | device when one entry in HA's   |
#   |         |            |               | device registry has no          |
#   |         |            |               | config_entries key.             |
#   | 1.6.2   | 2026-12-20 | Joshua Miller | The encrypted setup channel now |
#   |         |            |               | starts with the Appliance.      |
#   |         |            |               | Encrypt.ECDHE key exchange, as  |
#   |         |            |               | the Meross tool does. Verified  |
#   |         |            |               | there on an MSS110 7.3.46.      |
#   | 1.6.1   | 2026-12-20 | Joshua Miller | Newer firmware wants an         |
#   |         |            |               | encrypted setup channel, not    |
#   |         |            |               | only an encrypted password. The |
#   |         |            |               | fallback now uses that channel. |
#   | 1.6.0   | 2026-12-20 | Joshua Miller | Newer Meross firmware (7.x,     |
#   |         |            |               | such as the MSS110 plug) closes |
#   |         |            |               | the plain Wi-Fi request. Now    |
#   |         |            |               | falls back to Config.WifiX, with|
#   |         |            |               | an encrypted password. Needs    |
#   |         |            |               | openssl.                        |
#   | 1.5.4   | 2026-12-20 | Joshua Miller | New: hotspot-probe <Meross_SW_ |
#   |         |            |               | xxxx> shows what a setup        |
#   |         |            |               | hotspot says about itself. The  |
#   |         |            |               | Meross_SL_ (light) hotspot is   |
#   |         |            |               | now looked for by default.      |
#   | 1.5.3   | 2026-12-20 | Joshua Miller | The Meross LAN switch or light  |
#   |         |            |               | gets the same icon as the       |
#   |         |            |               | HomeKit one, not a plug.        |
#   | 1.5.2   | 2026-12-20 | Joshua Miller | A named device's main entity   |
#   |         |            |               | gets an icon from its name (fan,|
#   |         |            |               | lamp, light...), kept on reset. |
#   | 1.5.1   | 2026-12-20 | Joshua Miller | Only Meross devices are linked  |
#   |         |            |               | to Meross LAN: detected from    |
#   |         |            |               | the maker or MAC prefix. A      |
#   |         |            |               | device's own "meross_lan" in    |
#   |         |            |               | the vault overrides detection.  |
#   | 1.5.0   | 2026-12-20 | Joshua Miller | New: sync [--check] names and   |
#   |         |            |               | links every vault device to     |
#   |         |            |               | Meross LAN in one pass.         |
#   | 1.4.4   | 2026-12-20 | Joshua Miller | A device with no cloud binding  |
#   |         |            |               | gets an Update button, not an   |
#   |         |            |               | update entity. Both are now     |
#   |         |            |               | left visible, not hidden.       |
#   | 1.4.3   | 2026-12-20 | Joshua Miller | A device added to Meross LAN is |
#   |         |            |               | now named from its label, put   |
#   |         |            |               | in the label's area, given the  |
#   |         |            |               | label "Meross LAN" on every    |
#   |         |            |               | entity, and its entities are    |
#   |         |            |               | renamed meross_<name>. The      |
#   |         |            |               | update entity is made visible.  |
#   |         |            |               | The vault key firmware_label    |
#   |         |            |               | is now meross_label.            |
#   | 1.4.2   | 2026-12-20 | Joshua Miller | meross-probe follows menus and  |
#   |         |            |               | shows the first form's fields.  |
#   | 1.4.1   | 2026-12-20 | Joshua Miller | The start-up log line gives the |
#   |         |            |               | number of devices, not their    |
#   |         |            |               | IDs.                            |
#   | 1.4.0   | 2026-12-20 | Joshua Miller | Devices can also be added to    |
#   |         |            |               | Meross LAN for firmware         |
#   |         |            |               | visibility, with their everyday |
#   |         |            |               | entities hidden. New: host,     |
#   |         |            |               | meross-probe, meross-link. The  |
#   |         |            |               | address defaults to the DNS     |
#   |         |            |               | name from the label and the     |
#   |         |            |               | vault's "dns_zone". Update      |
#   |         |            |               | entities get an HA label.       |
#   | 1.3.0   | 2026-12-20 | Joshua Miller | The setup hotspot names to look |
#   |         |            |               | for can be set in the vault     |
#   |         |            |               | ("hotspots"), for models that   |
#   |         |            |               | name theirs differently.        |
#   | 1.2.0   | 2026-12-20 | Joshua Miller | The Meross MAC prefixes can be  |
#   |         |            |               | set in the vault ("prefixes"),  |
#   |         |            |               | for when Meross adds new ones.  |
#   | 1.1.0   | 2026-12-20 | Joshua Miller | Hotspots with the c4:e7:ae      |
#   |         |            |               | prefix were never matched: both |
#   |         |            |               | Meross prefixes are allowed now.|
#   |         |            |               | A device that left its hotspot  |
#   |         |            |               | after taking the Wi-Fi settings |
#   |         |            |               | was reported as failed; it is   |
#   |         |            |               | now carried on to pairing. New  |
#   |         |            |               | devices are named from their    |
#   |         |            |               | vault label (name and HA area).  |
#   |         |            |               | New: name, set-token. Secret    |
#   |         |            |               | files must be chmod 600.        |
#   | 1.0.0   | 2026-12-20 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import asyncio, base64, errno, getpass, hashlib, http.client, json, os, re
import socket, subprocess, sys, tempfile, time, urllib.error, urllib.request, uuid
import contextlib, io, shutil
from collections import Counter
import aiohttp

CONF = "/etc/homekit-provisioner"
VAULT = f"{CONF}/vault.json"        # setup codes, labels, HA address
WIFI_PW = f"{CONF}/wifi-password"   # IoT Wi-Fi password (chmod 600)
PAUSE = f"{CONF}/PAUSE"             # create this file to pause the service
STATE = "/var/lib/homekit-provisioner/state.json"
IFACE = os.environ.get("HK_IFACE", "wlo1")
AP_IP, MY_IP = "10.10.10.1", "10.10.10.2"   # a Meross setup hotspot's addresses
SCAN_EVERY = 15                     # seconds between hotspot scans
MEROSS_OUIS = ("48:e1:e9", "c4:e7:ae")      # default Meross MAC prefixes; the vault can override
HOTSPOT_NAMES = ("Meross_SW_", "Meross_SL_", "Meross_MG_")              # default setup hotspot name starts; the vault can override
MEROSS_LABEL = "Meross LAN"                       # HA label put on every Meross LAN entity (vault "meross_label")
MEROSS_DOMAIN = "meross_lan"                     # Home Assistant integration used for firmware visibility
PRIMARY = ("switch", "light", "fan", "cover")   # entity types that get a new entity ID
ICONS = (("fan", "mdi:fan"), ("lamp", "mdi:lamp"), ("chandelier", "mdi:chandelier"),
         ("ceiling", "mdi:ceiling-light"), ("strip", "mdi:led-strip-variant"),
         ("printer", "mdi:printer"), ("opener", "mdi:garage"), ("plug", "mdi:power-plug"),
         ("lights", "mdi:lightbulb-group"), ("light", "mdi:lightbulb"))   # first word match wins
DEFAULTS = {"ha_url": "http://homeassistant.local:8123",
            "token_file": f"{CONF}/ha-token", "ssid": "",
            "notify": None, "devices": {}}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SMALL HELPERS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------ ###
### | sh | ###
### ------ ###
# Runs a command and returns the finished process (never raises on exit code).
def sh(*cmd, timeout=30):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | log | ###
### ------- ###
# Prints a line that systemd/journald picks up immediately.
def log(msg):
    print(msg, flush=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | load_json | ###
### ------------- ###
# Reads a JSON file, returning `default` if it does not exist.
def load_json(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | save_json | ###
### ------------- ###
# Writes JSON atomically with mode 600 (these files hold setup codes).
def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"   # the service and a command can save at the same moment
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | read_secret | ###
### --------------- ###
# Reads a one-line secret file.
def read_secret(path):
    with open(path) as f:
        return f.read().strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | write_secret | ###
### ---------------- ###
# Writes a one-line secret file with mode 600 from the first byte.
def write_secret(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(value)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | check_private | ###
### ----------------- ###
# Stops the run unless every file exists, is owned by whoever is running this,
# and nobody else can read it (they hold setup codes and tokens).
def check_private(*paths):
    for path in paths:
        try:
            st = os.stat(path)
        except OSError as e:
            sys.exit(f"cannot read {path}: {e}")
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            sys.exit(f"{path} must be owned by the user running this and be chmod 600")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | pairing_code | ###
### ---------------- ###
# Turns "12345678" or "1234-5678" into the "123-45-678" form HA expects.
def pairing_code(raw):
    digits = re.sub(r"\D", "", raw)
    assert len(digits) == 8, "a HomeKit setup code has 8 digits"
    return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | slug | ###
### -------- ###
# Lower-case letters and digits with single underscores, for entity IDs.
def slug(text):
    return re.sub(r"[^a-z0-9]+", "_", text.lower().replace("'", "")).strip("_")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | parse_label | ###
### --------------- ###
# "Area | Device" -> (area, device). A label with no bar is all device name.
def parse_label(label):
    area, bar, device = label.partition("|")
    if not bar:
        return None, label.strip()
    return area.strip() or None, device.strip()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# FINDING AND CONFIGURING THE DEVICE
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ---------------- ###
### | get_prefixes | ###
### ---------------- ###
# The MAC prefixes a hotspot may have: "prefixes" from the vault if set, else
# MEROSS_OUIS. Each must look like "aa:bb:cc"; anything else stops the run,
# since a typo would silently match nothing.
def get_prefixes(cfg):
    prefixes = [p.strip().lower() for p in cfg.get("prefixes") or MEROSS_OUIS]
    for p in prefixes:
        if not re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){0,5}", p):
            sys.exit(f'bad MAC prefix "{p}" in the vault, expected something like 48:e1:e9')
    return tuple(prefixes)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | get_hotspot_names | ###
### --------------------- ###
# The setup hotspot name starts to look for: "hotspots" from the vault if set,
# else HOTSPOT_NAMES. Each must be a plain, non-empty name; the four hex digits
# of the MAC are added after it, and still have to match the BSSID.
def get_hotspot_names(cfg):
    names = cfg.get("hotspots") or HOTSPOT_NAMES
    for n in names:
        if not isinstance(n, str) or not n.strip() or len(n) > 24 or not n.isprintable():
            sys.exit(f'bad hotspot name "{n}" in the vault (1 to 24 printable characters)')
    return tuple(names)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | find_hotspots | ###
### ----------------- ###
# Parses `iw scan` output and returns [(ssid, suffix)] for setup hotspots
# (SSID = one of `names` + four hex digits) that are in the vault. A hotspot only counts if its BSSID starts
# with an allowed prefix AND ends in the same four hex digits as its SSID, so
# a neighbour's device (or an unlisted one of yours) is never touched.
def find_hotspots(scan_text, suffixes, prefixes=MEROSS_OUIS, names=HOTSPOT_NAMES):
    found = []
    ssid_re = re.compile(r"SSID: ((?:%s)([0-9A-Fa-f]{4}))[ \t]*$"
                         % "|".join(re.escape(n) for n in names), re.M)
    for block in re.split(r"(?m)^BSS ", scan_text)[1:]:
        bssid = block.split("(")[0].strip().lower()
        m = ssid_re.search(block)
        if not m:
            continue
        suffix = m.group(2).lower()
        if (bssid.startswith(tuple(prefixes))
                and bssid.replace(":", "")[-4:] == suffix
                and suffix in suffixes):
            found.append((m.group(1), suffix))
    return found

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | device_gone | ###
### --------------- ###
# True when a failed Wi-Fi request means the device has left its setup hotspot,
# which a device does once it has taken the settings: either the link to the
# hotspot is gone, or a request that timed out is now met with "no route".
def device_gone(err, timed_out_before, link_text):
    reason = getattr(err, "reason", err)
    unreachable = getattr(reason, "errno", None) in (errno.EHOSTUNREACH, errno.ENETUNREACH)
    return "Connected to" not in link_text or (timed_out_before and unreachable)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | meross_request | ###
### ------------------ ###
# Sends one signed request to a device in setup mode. In setup mode the
# device key is empty, so sign = md5(messageId + timestamp).
def meross_request(namespace, method, payload, channel_key=None):
    mid, ts = uuid.uuid4().hex, int(time.time())
    body = {"header": {"messageId": mid, "namespace": namespace,
                       "method": method, "payloadVersion": 1,
                       "from": f"http://{MY_IP}/config", "timestamp": ts,
                       "timestampMs": 0,
                       "sign": hashlib.md5(f"{mid}{ts}".encode()).hexdigest()},
            "payload": payload}
    data, kind = json.dumps(body).encode(), "application/json"
    if channel_key:
        data, kind = base64.b64encode(aes_cbc(data, channel_key)), "text/plain"
    req = urllib.request.Request(f"http://{AP_IP}/config", data, {"Content-Type": kind})
    with urllib.request.urlopen(req, timeout=20) as resp:
        if channel_key:
            return json.loads(aes_cbc(base64.b64decode(resp.read()), channel_key, decrypt=True).rstrip(b"\0"))
        return json.load(resp)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | aes_cbc | ###
### ----------- ###
# AES-256-CBC the way Meross does it: the key is a 32-character text, the IV is
# sixteen "0" characters and the data is padded with NUL bytes (on the way in).
# Done by openssl, so there is nothing to install but openssl itself.
def aes_cbc(raw, key_text, decrypt=False):
    if not shutil.which("openssl"):
        raise RuntimeError("openssl is needed for this device: apt install openssl")
    if not decrypt:
        raw += b"\0" * (-len(raw) % 16)
    return subprocess.run(["openssl", "enc", "-aes-256-cbc", "-nopad"] + (["-d"] if decrypt else [])
                          + ["-K", key_text.encode().hex(), "-iv", (b"0" * 16).hex()],
                          input=raw, capture_output=True, check=True).stdout

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | wifix_password | ###
### ------------------ ###
# The Wi-Fi password as Appliance.Config.WifiX wants it: aes_cbc with the key
# md5(type + uuid + MAC) as hex text, then base64. `hw` is the "hardware" part
# of the device's System.All answer.
def wifix_password(password, hw):
    key = hashlib.md5(f"{hw['type']}{hw['uuid']}{hw['macAddress']}".encode()).hexdigest()
    return base64.b64encode(aes_cbc(password.encode(), key)).decode()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | ecdh_secret | ###
### --------------- ###
# Newer Meross firmware (it lists Appliance.Encrypt.ECDHE) only takes setup
# commands over an encrypted channel. Both sides agree a key with an elliptic
# curve (P-256) exchange: we send our public point, it sends its own, and
# the key is the md5 of the shared secret as 32 hex characters (that is what
# aes_cbc takes). openssl does the curve work; the temp folder holds our
# private key for a moment and is removed. Returns (our public point,
# function that takes the device's public point and gives the key text).
EC_SPKI = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")


def ecdh_start(tmp):
    pem = f"{tmp}/k.pem"
    run = lambda *a, **kw: subprocess.run(["openssl", *a], capture_output=True, check=True, **kw).stdout
    run("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", pem)
    mine = run("ec", "-in", pem, "-pubout", "-outform", "DER")[-65:]

    def finish(theirs):
        open(f"{tmp}/p.der", "wb").write(EC_SPKI + theirs)
        secret = run("pkeyutl", "-derive", "-inkey", pem, "-peerkey", f"{tmp}/p.der", "-peerform", "DER")
        return hashlib.md5(secret).hexdigest()
    return mine, finish

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | ecdh_channel | ###
### ---------------- ###
# Does the exchange with the device in setup mode and returns the key text to
# pass to meross_request. Raises if openssl is missing.
def ecdh_channel():
    if not shutil.which("openssl"):
        raise RuntimeError("openssl is needed for this device: apt install openssl")
    with tempfile.TemporaryDirectory() as tmp:
        mine, finish = ecdh_start(tmp)
        reply = meross_request("Appliance.Encrypt.ECDHE", "SET",
                               {"ecdhe": {"step": 1, "pubkey": base64.b64encode(mine).decode()}})
        return finish(base64.b64decode(reply["payload"]["ecdhe"]["pubkey"]))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | give_wifi | ###
### ------------- ###
# Joins the device's setup hotspot, sends it the IoT network's name and
# password (WPA2/AES), and always leaves the hotspot again afterwards. If the
# device drops its hotspot mid-way it has taken the settings, so that counts as
# done (see device_gone).
def give_wifi(hotspot, ssid, password):
    sh("ip", "link", "set", IFACE, "up")
    try:
        joined = sh("iw", "dev", IFACE, "connect", "-w", hotspot, timeout=25)
        if "Connected to" not in sh("iw", "dev", IFACE, "link").stdout:
            raise RuntimeError("could not join the hotspot: "
                               + (joined.stdout + joined.stderr).strip())
        sh("ip", "addr", "replace", f"{MY_IP}/24", "dev", IFACE)
        b64 = lambda s: base64.b64encode(s.encode()).decode()
        payload = {"wifi": {"ssid": b64(ssid), "password": b64(password),
                            "encryption": 6, "cipher": 3}}
        timed_out = False
        for attempt in range(1, 4):
            try:
                reply = meross_request("Appliance.Config.Wifi", "SET", payload)
                if reply["header"]["method"] == "SETACK":
                    return
            except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
                log(f"  wifi request {attempt} failed: {e}")
                if device_gone(e, timed_out, sh("iw", "dev", IFACE, "link").stdout):
                    log("  the device left its setup hotspot, so it probably took the Wi-Fi settings")
                    return
                timed_out = timed_out or "timed out" in str(e)
            time.sleep(2)
        log("  trying the encrypted setup channel (newer firmware)")
        try:
            hw = meross_request("Appliance.System.All", "GET", {})["payload"]["all"]["system"]["hardware"]
            key = ecdh_channel()
            reply = meross_request("Appliance.Config.WifiX", "SET",
                                   {"wifi": {**payload["wifi"], "password": wifix_password(password, hw)}}, key)
            if reply["header"]["method"] == "SETACK":
                return
            log(f"  WifiX answered {reply['header']['method']}")
        except (OSError, ValueError, KeyError, http.client.HTTPException, subprocess.CalledProcessError) as e:
            log(f"  encrypted setup failed: {e}")
            if device_gone(e, timed_out, sh("iw", "dev", IFACE, "link").stdout):
                log("  the device left its setup hotspot, so it probably took the Wi-Fi settings")
                return
        raise RuntimeError("the device never acknowledged the Wi-Fi settings")
    finally:
        sh("iw", "dev", IFACE, "disconnect")
        sh("ip", "addr", "flush", "dev", IFACE)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# TALKING TO HOME ASSISTANT
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------ ###
### | HA | ###
### ------ ###
# Minimal Home Assistant client: ws() for the websocket API (registries,
# flow list, services) and rest() for the config-flow endpoints.
class HA:
    def __init__(self, url, token):
        self.url, self.token = url.rstrip("/"), token

    async def _ws(self, msgs):
        ws_url = self.url.replace("http", "ws", 1) + "/api/websocket"
        async with aiohttp.ClientSession() as s, s.ws_connect(ws_url) as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": self.token})
            assert (await ws.receive_json())["type"] == "auth_ok", "HA rejected the token"
            results = []
            for i, m in enumerate(msgs, 1):
                await ws.send_json({"id": i, **m})
                r = await ws.receive_json()
                if not r.get("success", True):
                    raise RuntimeError(f"{m['type']}: {r.get('error')}")
                results.append(r.get("result"))
            return results

    def ws(self, *msgs):
        return asyncio.run(self._ws(msgs))

    def rest(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(
            self.url + path, data, method=method,
            headers={"Authorization": f"Bearer {self.token}",
                     "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            return {"http_error": e.code, "body": e.read().decode()[:300]}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | pairing_entities | ###
### ------------------- ###
# Every HomeKit Device entity that belongs to the pairing of device `dev_id`.
# A device with several accessories (a garage opener with one per door, a
# two-outlet plug) puts them on separate HA devices, which may not be linked
# to it, but all their unique IDs start with the same "<pairing id>_".
def pairing_entities(entities, dev_id):
    hk = [e for e in entities if e["platform"] == "homekit_controller" and "_" in (e.get("unique_id") or "")]
    ids = {e["unique_id"].split("_", 1)[0] for e in hk if e.get("device_id") == dev_id}
    return [e for e in hk if e["unique_id"].split("_", 1)[0] in ids]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | device_snapshot | ###
### ------------------- ###
# Looks the device up in HA's registries by its name suffix (e.g. "-00aa")
# and returns its area, custom name, config entries and entities keyed by
# the part of unique_id after the pairing ID (stable across resets).
def device_snapshot(ha, suffix):
    devices, entities = ha.ws({"type": "config/device_registry/list"},
                              {"type": "config/entity_registry/list"})
    for d in devices:
        name = (d.get("name") or "").lower()
        if (name.endswith("-" + suffix)
                and any("homekit_controller" in i[0] for i in d["identifiers"])):
            keyed = {}
            for e in pairing_entities(entities, d["id"]):
                keyed[e["unique_id"].split("_", 1)[1]] = {
                    "entity_id": e["entity_id"], "name": e.get("name"),
                    "area_id": e.get("area_id"), "icon": e.get("icon")}
            return {"device_id": d["id"], "config_entries": d["config_entries"],
                    "manufacturer": d.get("manufacturer"),
                    "macs": [c[1].lower() for c in d.get("connections", [])
                             if len(c) == 2 and c[0] == "mac"],
                    "area_id": d.get("area_id"),
                    "name_by_user": d.get("name_by_user"), "entities": keyed}
    return None

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | remember | ###
### ------------ ###
# Saves what a healthy device looks like, so it can be restored after a reset.
def remember(state, suffix, snap):
    if snap:
        state[suffix] = {k: snap[k] for k in ("area_id", "name_by_user", "entities")}
        save_json(STATE, state)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | flows_for | ###
### ------------- ###
# Pending HomeKit discovery cards whose name ends in "-<suffix>".
def flows_for(ha, suffix):
    flows = ha.ws({"type": "config_entries/flow/progress"})[0]
    return [f for f in flows if f["handler"] == "homekit_controller"
            and f["context"].get("title_placeholders", {}).get("name", "")
                 .lower().endswith("-" + suffix)]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | abort_flows | ###
### --------------- ###
# Cancels pending discovery cards without using "Ignore" (an ignore entry
# would hide the device the next time it needs pairing).
def abort_flows(ha, flows):
    for f in flows:
        ha.rest("DELETE", f"/api/config/config_entries/flow/{f['flow_id']}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | wait_for_flow | ###
### ----------------- ###
# Waits for HA to hear the reset device announce itself and returns the
# newest discovery card (flow IDs sort by creation time).
def wait_for_flow(ha, suffix, timeout=150):
    end = time.time() + timeout
    while time.time() < end:
        flows = sorted(flows_for(ha, suffix), key=lambda f: f["flow_id"])
        if flows:
            abort_flows(ha, flows[:-1])
            return flows[-1]
        time.sleep(3)
    raise RuntimeError("HA never saw the device announce itself as unpaired")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | pair | ###
### -------- ###
# Submits the setup code to the discovery card, retrying a few times because
# the device is sometimes briefly busy right after joining Wi-Fi.
def pair(ha, flow, code):
    last = None
    for _ in range(3):
        r = ha.rest("POST", f"/api/config/config_entries/flow/{flow['flow_id']}",
                    {"pairing_code": code})
        if r.get("type") == "create_entry":
            return
        last = {k: r.get(k) for k in ("type", "step_id", "errors", "http_error", "reason")}
        time.sleep(5)
    raise RuntimeError(f"HA would not pair it: {last}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | ensure_area | ###
### --------------- ###
# Returns the ID of the HA area with this name, creating the area if it does
# not exist yet.
def ensure_area(ha, name):
    for a in ha.ws({"type": "config/area_registry/list"})[0]:
        if a["name"].lower() == name.lower():
            return a["area_id"]
    return ha.ws({"type": "config/area_registry/create", "name": name})[0]["area_id"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | pick_icon | ###
### ------------- ###
# An icon for a device name: the first ICONS entry whose word is in it, or
# None if none is.
def pick_icon(device):
    words = re.findall(r"[a-z]+", device.lower())
    return next((icon for word, icon in ICONS if word in words), None)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | naming_steps | ###
### ---------------- ###
# The HA registry updates that name a freshly paired device from its label.
# The device gets the part after the bar as its name, and the area. Its
# switch, light, fan or cover entity gets the ID <type>.<area>_<device>, with
# the area in it so three devices called "Fan" never collide. The other
# entities (identify buttons and so on) keep HA's defaults. That entity also
# gets an icon picked from the device name (fan, lamp, light...), for HA only:
# Apple Home takes its icon from the HomeKit service type, not from this.
def naming_steps(snap, label, area_id):
    area, device = parse_label(label)
    dev = {"type": "config/device_registry/update", "device_id": snap["device_id"],
           "name_by_user": device}
    if area_id:
        dev["area_id"] = area_id
    steps = [dev]
    base = slug(f"{area} {device}" if area else device)
    mine = sorted((k, e["entity_id"]) for k, e in snap["entities"].items()
                  if e["entity_id"].split(".")[0] in PRIMARY)
    per_type = Counter(eid.split(".")[0] for _, eid in mine)
    seen = Counter()
    for _, eid in mine:
        kind = eid.split(".")[0]
        seen[kind] += 1
        new_id = f"{kind}.{base}" + (f"_{seen[kind]}" if per_type[kind] > 1 else "")
        upd = {"type": "config/entity_registry/update", "entity_id": eid}
        if new_id != eid:
            upd["new_entity_id"] = new_id
        if pick_icon(device):
            upd["icon"] = pick_icon(device)
        if len(upd) > 2:
            steps.append(upd)
    return steps

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | name_from_label | ###
### ------------------- ###
# Names an already-paired device from its vault label (see naming_steps),
# then saves how it looks so a later reset restores exactly this. Returns a
# list of anything that could not be done.
def name_from_label(ha, state, suffix, label):
    new, end = None, time.time() + 60
    while time.time() < end:
        new = device_snapshot(ha, suffix)
        if new and new["entities"]:
            break
        time.sleep(3)
    if not new:
        raise RuntimeError("paired, but the new device never appeared in HA")
    area, _ = parse_label(label)
    problems = []
    for step in naming_steps(new, label, ensure_area(ha, area) if area else None):
        try:
            ha.ws(step)
        except Exception as e:
            problems.append(f"{step['type']}: {e}")
    remember(state, suffix, device_snapshot(ha, suffix))
    return problems

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | restore | ###
### ----------- ###
# Puts the saved entity IDs, names and area back on the freshly paired
# device. A device with nothing saved is named from its vault label instead.
# Returns a list of anything that could not be restored.
def restore(ha, state, suffix, label=None):
    saved = state.get(suffix)
    if not saved:
        if label and label != suffix:
            return name_from_label(ha, state, suffix, label)
        return ["no saved names and no label for this device; entities keep HA's "
                "default names (run 'hk-provision name <last4> \"Area | Device\"')"]
    new, end = None, time.time() + 60
    while time.time() < end:
        new = device_snapshot(ha, suffix)
        if new and len(new["entities"]) >= len(saved["entities"]):
            break
        time.sleep(3)
    if not new:
        raise RuntimeError("paired, but the new device never appeared in HA")

    steps = []
    dev = {"type": "config/device_registry/update", "device_id": new["device_id"]}
    if saved.get("area_id"):
        dev["area_id"] = saved["area_id"]
    if saved.get("name_by_user"):
        dev["name_by_user"] = saved["name_by_user"]
    if len(dev) > 2:
        steps.append(dev)

    problems = []
    for key, old in saved["entities"].items():
        cur = new["entities"].get(key)
        if not cur:
            problems.append(f"{old['entity_id']} did not come back")
            continue
        upd = {"type": "config/entity_registry/update", "entity_id": cur["entity_id"]}
        if cur["entity_id"] != old["entity_id"]:
            upd["new_entity_id"] = old["entity_id"]
        if old.get("name"):
            upd["name"] = old["name"]
        if old.get("area_id"):
            upd["area_id"] = old["area_id"]
        if old.get("icon"):
            upd["icon"] = old["icon"]
        if len(upd) > 2:
            steps.append(upd)

    for step in steps:
        try:
            ha.ws(step)
        except Exception as e:
            problems.append(f"{step['type']}: {e}")
    remember(state, suffix, device_snapshot(ha, suffix))
    return problems

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | notify | ###
### ---------- ###
# Posts a persistent notification in HA, plus a push if "notify" is set in
# the vault (for example "notify.mobile_app_your_phone").
def notify(ha, cfg, title, message):
    try:
        ha.ws({"type": "call_service", "domain": "persistent_notification",
               "service": "create",
               "service_data": {"title": title, "message": message}})
        if cfg.get("notify"):
            domain, service = cfg["notify"].split(".", 1)
            ha.ws({"type": "call_service", "domain": domain, "service": service,
                   "service_data": {"title": title, "message": message}})
    except Exception as e:
        log(f"could not notify: {e}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# MEROSS LAN (FIRMWARE VISIBILITY)
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | derive_dns | ###
### -------------- ###
# 'Basement | Pat's Office Lights' -> 'patsofficelights.basement' (device first,
# then area, letters and digits only). Must stay identical to derive_dns in the
# dns-sync tool, so both name a device the same way. Returns '' if a part is
# not a valid DNS label.
def derive_dns(text):
    parts = [re.sub(r"[^a-z0-9]", "", p.lower()) for p in text.split("|")]
    name = ".".join(reversed(parts)) if len(parts) == 2 else "".join(parts)
    ok = all(re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", p) for p in name.split("."))
    return name if ok else ""


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | meross_host | ###
### --------------- ###
# The address Meross LAN should use for a device. A "host" in the vault (an IP
# or a name) wins, as a static choice. Otherwise, if the vault has "dns_zone",
# it is the DNS name worked out from the label, which follows the device when
# its IP changes. Returns None if neither is available.
# Meross is detected from what Home Assistant knows of the HomeKit device: its
# maker, or a MAC address with a Meross prefix. A device's own "meross_lan" in
# the vault wins over detection (false opts out, true forces it).
def is_meross(snap, cfg):
    macs = tuple(m.lower() for m in snap.get("macs", []))
    return ("meross" in (snap.get("manufacturer") or "").lower()
            or any(m.startswith(get_prefixes(cfg)) for m in macs))


def wants_meross(cfg, dev_cfg, snap):
    if "meross_lan" in dev_cfg:
        return bool(dev_cfg["meross_lan"])
    return bool(snap) and is_meross(snap, cfg)


def meross_host(cfg, dev_cfg):
    if dev_cfg.get("host"):
        return dev_cfg["host"]
    name = derive_dns(dev_cfg.get("label", ""))
    zone = (cfg.get("dns_zone") or "").strip(".")
    return f"{name}.{zone}" if name and zone else None


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | resolves | ###
### ------------ ###
# True if this machine can turn the name into an address (an IP always can).
# Home Assistant may use a different resolver, so a False is a warning.
def resolves(host):
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | valid_host | ###
### -------------- ###
# True for an IPv4 address or a plain DNS name (letters, digits, dots, dashes).
def valid_host(host):
    return bool(re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", host or ""))


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | ensure_label | ###
### ---------------- ###
# Returns the ID of the HA label with this name, creating it if needed.
def ensure_label(ha, name):
    for lab in ha.ws({"type": "config/label_registry/list"})[0]:
        if lab["name"].lower() == name.lower():
            return lab["label_id"]
    return ha.ws({"type": "config/label_registry/create", "name": name})[0]["label_id"]


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | find_meross_lan | ###
### ------------------- ###
# Finds the device Meross LAN made for the switch ending in `suffix`: first by
# the device ID saved the last time, then by a MAC address ending in the suffix.
# `devices` is HA's device registry, `entry_ids` the Meross LAN config entries.
def find_meross_lan(devices, entry_ids, suffix, saved_id=None):
    mine = [d for d in devices if set(d.get("config_entries", [])) & set(entry_ids)]
    for d in mine:
        if saved_id and d["id"] == saved_id:
            return d
    for d in mine:
        macs = [c[1].replace(":", "").lower() for c in d.get("connections", [])
                if len(c) == 2 and c[0] == "mac"]
        if any(m.endswith(suffix) for m in macs):
            return d
    return None


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | meross_steps | ###
### ---------------- ###
# The registry changes that tidy a Meross LAN device after it is added. `entry`
# is its config entry, `device` its device record, `entities` HA's entity
# registry, `name` the device part of the vault label, `label_id` the label to
# put on each entity and `area_id` the area (None for no area change). It:
#   - names the device "<name> (Meross LAN)" and retitles the entry,
#   - puts the device in the area,
#   - renames entities from the plugin's model name to meross_<name>, so they
#     cannot clash with the HomeKit entities or a second device of the model,
#   - labels every entity,
#   - gives the switch or light the same icon as the HomeKit one (see pick_icon),
#   - hides everything except the firmware entity (an update entity, or the
#     Update button a device with no cloud binding gets), which is made visible. Nothing
#     is disabled, so a hidden sensor still works.
# Applying it twice changes nothing the second time.
def meross_steps(entry, device, entities, name, label_id, area_id, visible):
    steps = []
    full = f"{name} (Meross LAN)"
    change = {k: v for k, v in (("name_by_user", full if device.get("name_by_user") != full else None),
                                ("area_id", area_id if area_id and device.get("area_id") != area_id else None))
              if v}
    if change:
        steps.append({"type": "config/device_registry/update", "device_id": device["id"], **change})
    title = f"Meross LAN: {name}"
    if entry and entry.get("title") != title:
        steps.append({"type": "config_entries/update", "entry_id": entry["entry_id"], "title": title})
    old, base = slug(device.get("name") or ""), "meross_" + slug(name)
    taken = {e["entity_id"] for e in entities}
    for e in entities:
        if e["device_id"] != device["id"] or e["platform"] != MEROSS_DOMAIN:
            continue
        kind, _, obj = e["entity_id"].partition(".")
        upd = {}
        if old and (obj == old or obj.startswith(old + "_")):
            new_id = f"{kind}.{base}{obj[len(old):]}"
            if new_id not in taken:
                upd["new_entity_id"] = new_id
                taken.add(new_id)
        if kind == "update" or (kind == "button" and obj.endswith("_update")):
            if e.get("hidden_by"):
                upd["hidden_by"] = None
        elif not visible and not e.get("hidden_by"):
            upd["hidden_by"] = "user"
        if label_id and label_id not in (e.get("labels") or []):
            upd["labels"] = sorted(set(e.get("labels") or []) | {label_id})
        if kind in PRIMARY and pick_icon(name) and e.get("icon") != pick_icon(name):
            upd["icon"] = pick_icon(name)
        if upd:
            steps.append({"type": "config/entity_registry/update", "entity_id": e["entity_id"], **upd})
    return steps

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | flow_next | ###
### ------------- ###
# Decides what to send to the next step of Meross LAN's setup flow. Returns
# {"do": "done"}, {"do": "stop", "why": ...}, {"do": "menu", "option": ...} or
# {"do": "submit", "data": {...}}. The host goes in any field with "host" in its
# name and the key stays empty (the integration then talks to the device
# without one). It never picks anything that mentions the cloud or an account.
def flow_next(step, host):
    kind = step.get("type")
    if kind == "create_entry":
        return {"do": "done"}
    if kind == "abort":
        return {"do": "stop", "why": step.get("reason", "aborted")}
    if step.get("errors"):
        return {"do": "stop", "why": f"HA reported {step['errors']}"}
    if kind == "menu":
        options = step.get("menu_options") or []
        names = list(options.keys()) if isinstance(options, dict) else list(options)
        for n in names:
            low = n.lower()
            if any(w in low for w in ("cloud", "profile", "account", "key", "hub", "mqtt")):
                continue
            if any(w in low for w in ("device", "manual", "host")):
                return {"do": "menu", "option": n}
        return {"do": "stop", "why": f"menu options not recognised: {names}"}
    if kind == "form":
        data = {}
        for f in step.get("data_schema") or []:
            n = f["name"]
            if "host" in n.lower():
                data[n] = host
            elif "key" in n.lower():
                data[n] = ""
            elif "default" in f:
                data[n] = f["default"]
            elif not f.get("optional"):
                return {"do": "stop", "why": f'required field "{n}" is not one I can fill'}
        return {"do": "submit", "data": data}
    return {"do": "stop", "why": f"unexpected step type {kind}"}


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | run_flow | ###
### ------------ ###
# Walks Meross LAN's setup flow for one host. With probe=True it only shows the
# steps (it follows menus, never submits a form) and cancels, adding nothing.
# Always cancels a flow it abandons.
def run_flow(ha, host, probe=False):
    step = ha.rest("POST", "/api/config/config_entries/flow",
                   {"handler": MEROSS_DOMAIN, "show_advanced_options": False})
    seen = []
    flow_id = step.get("flow_id")
    try:
        for _ in range(6):
            seen.append({k: step.get(k) for k in ("type", "step_id", "menu_options", "errors", "reason")}
                        | {"fields": [f["name"] + ("?" if f.get("optional") else "") + (f"={f['default']!r}" if "default" in f else "")
                                      for f in step.get("data_schema") or []]})
            act = flow_next(step, host)
            if probe and act["do"] != "menu":
                return seen
            if act["do"] == "done":
                return seen
            if act["do"] == "stop":
                if "already_configured" in act["why"]:
                    return seen
                raise RuntimeError(f"Meross LAN setup stopped: {act['why']}; steps seen: {seen}")
            body = {"next_step_id": act["option"]} if act["do"] == "menu" else act["data"]
            step = ha.rest("POST", f"/api/config/config_entries/flow/{flow_id}", body)
            flow_id = step.get("flow_id", flow_id)
        raise RuntimeError(f"Meross LAN setup did not finish in 6 steps; steps seen: {seen}")
    finally:
        if flow_id and (probe or seen and flow_next(step, host)["do"] != "done"):
            ha.rest("DELETE", f"/api/config/config_entries/flow/{flow_id}")


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | meross_registry | ###
### ------------------- ###
# What Home Assistant holds for Meross LAN: its config entries, and the whole
# device and entity registries.
def meross_registry(ha):
    entries = ha.ws({"type": "config_entries/get", "domain": MEROSS_DOMAIN})[0]
    devices, entities = ha.ws({"type": "config/device_registry/list"},
                              {"type": "config/entity_registry/list"})
    return entries, devices, entities

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | link_meross_lan | ###
### ------------------- ###
# Makes sure the switch is in Meross LAN and tidied (see meross_steps): named,
# placed in the label's area, labelled, and its everyday entities hidden.
# Needs an address (DNS name from the label, or "host" in the vault). Returns a
# list of notes. A device with "meross_visible": true in the vault is added
# but its entities stay shown.
def link_meross_lan(ha, state, cfg, suffix):
    dev_cfg = cfg["devices"][suffix]
    host = meross_host(cfg, dev_cfg)
    if not valid_host(host):
        raise RuntimeError(f"no usable address for {suffix}: set dns_zone in the vault, "
                           f"or hk-provision host {suffix} <ip-or-name>")
    saved = state.get("_meross", {}).get(suffix)

    entries, devices, entities = meross_registry(ha)
    found = find_meross_lan(devices, [e["entry_id"] for e in entries], suffix, saved)
    notes = []
    if not found:
        before = {d["id"] for d in devices}
        if not resolves(host):
            notes.append(f"warning: {host} does not resolve from here")
        run_flow(ha, host)
        end = time.time() + 60
        while time.time() < end and not found:
            time.sleep(3)
            entries, devices, entities = meross_registry(ha)
            ids = [e["entry_id"] for e in entries]
            found = (find_meross_lan(devices, ids, suffix)
                     or next((d for d in devices if d["id"] not in before
                              and set(d.get("config_entries", [])) & set(ids)), None))
        if not found:
            raise RuntimeError("Meross LAN accepted the host but no device appeared")
        notes.append("added to Meross LAN")
        count = -1      # the device shows up before all of its entities do
        for _ in range(10):
            entries, devices, entities = meross_registry(ha)
            now = sum(1 for e in entities if e["device_id"] == found["id"])
            if now == count:
                break
            count = now
            time.sleep(3)
    state.setdefault("_meross", {})[suffix] = found["id"]
    save_json(STATE, state)
    area, name = parse_label(dev_cfg.get("label") or suffix)
    device = next(d for d in devices if d["id"] == found["id"])
    entry = next((e for e in entries if e["entry_id"] in device["config_entries"]), None)
    label_name = cfg.get("meross_label", MEROSS_LABEL)
    label_id = ensure_label(ha, label_name) if label_name else None
    steps = meross_steps(entry, device, entities, name, label_id,
                         ensure_area(ha, area) if area else None, bool(dev_cfg.get("meross_visible")))
    for step in steps:
        ha.ws(step)
    if dev_cfg.get("meross_visible"):
        notes.append("entities left visible")
    if steps and "added to Meross LAN" not in notes:
        notes.append("tidied")
    return notes or ["already in Meross LAN"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | cmd_host | ###
### ------------ ###
# Shows or sets the address Meross LAN uses for a device. With no address it
# shows the one in effect and whether it resolves. "auto" clears a static
# choice, so the DNS name from the label and the vault's dns_zone is used. A
# DNS name is best: it keeps working when the IP changes.
def cmd_host(suffix, host=None):
    suffix = suffix.lower()
    cfg = load_json(VAULT)
    if suffix not in cfg["devices"]:
        sys.exit(f"{suffix} is not in the vault: hk-provision add {suffix}")
    dev = cfg["devices"][suffix]
    if host == "auto":
        dev.pop("host", None)
        save_json(VAULT, cfg)
    elif host:
        if not valid_host(host):
            sys.exit("expected an IPv4 address, a DNS name, or auto")
        dev["host"] = host
        save_json(VAULT, cfg)
    now = meross_host(cfg, dev)
    how = "static" if dev.get("host") else "from its label"
    if not now:
        sys.exit(f"{suffix}: no address; set dns_zone in the vault or give one here")
    print(f"{suffix}: Meross LAN will use {now} ({how}); "
          + ("it resolves" if resolves(now) else "it does not resolve from here"))


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | cmd_hotspot_probe | ###
### --------------------- ###
# For a device whose Wi-Fi setup fails: joins its setup hotspot, asks it what
# it can do and prints the answers (ids and addresses blanked). Sends nothing
# that changes the device. Create the PAUSE file first so the service leaves
# the radio alone, and remove it afterwards.
def cmd_hotspot_probe(hotspot):
    assert re.fullmatch(r"[\w-]{1,32}", hotspot), "give the hotspot name, e.g. Meross_SW_00AA"
    quiet = lambda x: ({k: "-" if k in ("uuid", "macAddress", "wifiMac", "innerIp", "ssid", "key")
                        else quiet(v) for k, v in x.items()} if isinstance(x, dict)
                       else [quiet(i) for i in x] if isinstance(x, list) else x)
    sh("ip", "link", "set", IFACE, "up")
    try:
        sh("iw", "dev", IFACE, "connect", "-w", hotspot, timeout=25)
        if "Connected to" not in sh("iw", "dev", IFACE, "link").stdout:
            sys.exit(f"could not join {hotspot}")
        sh("ip", "addr", "replace", f"{MY_IP}/24", "dev", IFACE)
        for ns in ("Appliance.System.Ability", "Appliance.System.All", "Appliance.Config.WifiList"):
            try:
                print(ns, json.dumps(quiet(meross_request(ns, "GET", {}).get("payload")), indent=1))
            except (OSError, ValueError, http.client.HTTPException) as e:
                print(ns, "failed:", e)
        try:   # the same question over the encrypted channel newer firmware wants
            key = ecdh_channel()
            reply = meross_request("Appliance.Config.WifiList", "GET", {}, key)
            print("key exchange ok; encrypted Appliance.Config.WifiList", json.dumps(quiet(reply.get("payload")))[:300])
        except (OSError, ValueError, KeyError, http.client.HTTPException, subprocess.CalledProcessError) as e:
            print("encrypted channel failed:", e)
    finally:
        sh("iw", "dev", IFACE, "disconnect")
        sh("ip", "addr", "flush", "dev", IFACE)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------------- ###
### | cmd_meross_probe | ###
### -------------------- ###
# Shows what Meross LAN's setup asks for first, then cancels. Adds nothing.
def cmd_meross_probe():
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    for step in run_flow(ha, "probe.invalid", probe=True):
        print(json.dumps(step, indent=1))


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | cmd_meross_link | ###
### ------------------- ###
# Adds one vault device to Meross LAN and tidies it (see link_meross_lan).
def cmd_meross_link(suffix):
    suffix = suffix.lower()
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    if suffix not in cfg["devices"]:
        sys.exit(f"{suffix} is not in the vault: hk-provision add {suffix}")
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    print(f"{suffix}: " + "; ".join(link_meross_lan(ha, load_json(STATE, {}), cfg, suffix)))


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | cmd_sync | ###
### ------------ ###
# Goes through every device in the vault: names a paired device that has
# nothing saved from its label, then adds it to Meross LAN (or tidies it if it
# is already there). One line per device; a failure on one does not stop the
# rest. With --check it only reports what it would do. Exits 1 if any failed.
def cmd_sync(check=False):
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    state, failed = load_json(STATE, {}), 0
    for suffix, dev in sorted(cfg["devices"].items()):
        label, notes = dev.get("label", suffix), []
        try:
            snap = device_snapshot(ha, suffix)
            if not snap:
                print(f"{suffix}: not found in HA, skipped")
                continue
            if not wants_meross(cfg, dev, snap):
                print(f"{suffix}: not a Meross device, skipped (set \"meross_lan\": true on it to force)")
                continue
            if suffix not in state:
                if label == suffix:
                    notes.append("not named: no label in the vault")
                elif check:
                    notes.append("would be named from its label")
                else:
                    problems = name_from_label(ha, state, suffix, label)
                    notes.append("named from its label" + (" - check: " + "; ".join(problems) if problems else ""))
            if not check:
                notes += link_meross_lan(ha, state, cfg, suffix)
            else:
                entries, devices, _ = meross_registry(ha)
                host = meross_host(cfg, dev)
                if find_meross_lan(devices, [e["entry_id"] for e in entries], suffix, state.get("_meross", {}).get(suffix)):
                    notes.append("in Meross LAN")
                elif valid_host(host):
                    notes.append(f"would be added to Meross LAN at {host}" + ("" if resolves(host) else " (does not resolve from here)"))
                else:
                    notes.append(f"no address for Meross LAN: set dns_zone, or hk-provision host {suffix} <ip-or-name>")
        except Exception as e:
            failed += 1
            notes.append(f"FAILED: {e}")
        print(f"{suffix}: " + "; ".join(notes))
    try:   # keep Apple Home's accessories the same across resets
        for line in pin(ha, cfg, apply=not check):
            print("bridge pin: " + line)
    except Exception as e:
        failed += 1
        print(f"bridge pin: FAILED: {e}")
    sys.exit(1 if failed else 0)


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | pin_targets | ###
### --------------- ###
# The HA HomeKit Bridge gives each accessory an ID (aid) and stores it under
# the entity's unique ID, which a reset changes (it holds the pairing ID). It
# falls back to the entity ID, which restore puts back. So every vault
# device's switch, light, fan or cover is pinned: {entity_id: the bridge's key
# for its current unique ID}. `devices`/`entities` are HA's registries.
def pin_targets(devices, entities, suffixes):
    mine = [d["id"] for d in devices
            if any("homekit_controller" in i[0] for i in d.get("identifiers", []))
            and any((d.get("name") or "").lower().endswith("-" + s) for s in suffixes)]
    return {e["entity_id"]: f"homekit_controller.{e['entity_id'].split('.')[0]}.{e['unique_id']}"
            for d in mine for e in pairing_entities(entities, d)
            if e["entity_id"].split(".")[0] in PRIMARY}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | ha_pin | ###
### ---------- ###
# Runs hk_pin.py inside HA through its hk_pin shell_command (see homekit/ha/).
# Returns its report {entry_id: {pinned, moved, absent, written}}, or raises
# with a message saying what to set up.
def ha_pin(ha, entries, pins, apply):
    payload = base64.b64encode(json.dumps({"entries": entries, "pins": pins, "apply": apply}).encode()).decode()
    r = ha.rest("POST", "/api/services/shell_command/hk_pin?return_response", {"payload": payload})
    if r.get("http_error"):
        raise RuntimeError("HA has no hk_pin shell_command yet: copy homekit/ha/ into HA (see the README)"
                           if r["http_error"] in (400, 404) else f"HA said {r}")
    out = (r.get("service_response") or {})
    try:
        report = json.loads(out.get("stdout") or "")
    except ValueError:
        raise RuntimeError(f"hk_pin.py failed: {(out.get('stderr') or out.get('stdout') or out)!s:.300}")
    if "error" in report:
        raise RuntimeError(f"hk_pin.py: {report['error']}")
    return report

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | pin | ###
### ------- ###
# Pins every vault device in every HomeKit Bridge entry (see pin_targets).
# Dry run unless apply. A file that needs a change is edited with its entry
# disabled, since a running bridge writes its own copy back; Apple Home shows
# "No Response" for a few seconds. Returns one line per entry that holds any.
def pin(ha, cfg, apply):
    devices, entities = ha.ws({"type": "config/device_registry/list"},
                              {"type": "config/entity_registry/list"})
    pins = pin_targets(devices, entities, cfg["devices"])
    entries = {e["entry_id"]: e["title"] for e in ha.ws({"type": "config_entries/get", "domain": "homekit"})[0]
               if not e.get("disabled_by")}
    if not pins or not entries:
        return ["nothing to pin"]
    report = ha_pin(ha, list(entries), pins, False)
    lines = []
    for entry, r in report.items():
        if r.get("error") or not (r["pinned"] or r["moved"]):
            continue
        if r["moved"] and apply:
            ha.ws({"type": "config_entries/disable", "entry_id": entry, "disabled_by": "user"})
            try:
                time.sleep(5)      # let the stopped bridge finish its own last save
                r = ha_pin(ha, [entry], pins, True)[entry]
            finally:
                ha.ws({"type": "config_entries/disable", "entry_id": entry, "disabled_by": None})
            lines.append(f"{entries[entry]}: pinned {len(r['moved'])} more; {len(r['pinned']) + len(r['moved'])} pinned")
        elif r["moved"]:
            lines.append(f"{entries[entry]}: {len(r['pinned'])} pinned, would pin "
                         + ", ".join(r["moved"]))
        else:
            lines.append(f"{entries[entry]}: all {len(r['pinned'])} pinned")
    return lines or ["no bridge holds these devices yet"]


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | cmd_pin | ###
### ----------- ###
def cmd_pin(apply=False):
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    for line in pin(HA(cfg["ha_url"], read_secret(cfg["token_file"])), cfg, apply):
        print(line)
    if not apply:
        print("nothing changed (add --apply to pin)")


# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# THE TWO RECOVERY STAGES
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------------ ###
### | handle_hotspot | ###
### ------------------ ###
# Stage 1: a reset device is broadcasting its hotspot. Remember how it looked,
# clear stale discovery cards, give it Wi-Fi, and mark it as waiting to pair.
def handle_hotspot(cfg, ha, state, hotspot, suffix):
    remember(state, suffix, device_snapshot(ha, suffix))
    abort_flows(ha, flows_for(ha, suffix))
    give_wifi(hotspot, cfg["ssid"], read_secret(WIFI_PW))
    state.setdefault("_pending", {})[suffix] = "pair"
    save_json(STATE, state)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | finish | ###
### ---------- ###
# Stage 2: pair in HA and restore names. The saved stage ("pair" or "restore")
# means a retry never deletes a device that was already re-paired.
def finish(cfg, ha, state, suffix):
    if state["_pending"][suffix] == "pair":
        old = device_snapshot(ha, suffix)
        if old:
            remember(state, suffix, old)
            for entry_id in old["config_entries"]:
                ha.rest("DELETE", f"/api/config/config_entries/entry/{entry_id}")
        flow = wait_for_flow(ha, suffix)
        pair(ha, flow, pairing_code(cfg["devices"][suffix]["code"]))
        state["_pending"][suffix] = "restore"
        save_json(STATE, state)
    problems = restore(ha, state, suffix, cfg["devices"][suffix].get("label"))
    del state["_pending"][suffix]
    save_json(STATE, state)
    return problems

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# COMMANDS
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------- ###
### | run | ###
### ------- ###
# The service loop: every SCAN_EVERY seconds look for a reset device's hotspot
# and finish any half-done recovery. Snapshots of healthy devices are refreshed
# every 10 minutes so renames you make in HA are not lost.
def run():
    cfg = load_json(VAULT)
    check_private(VAULT, WIFI_PW, cfg["token_file"])
    if not cfg["ssid"]:
        sys.exit("no IoT Wi-Fi set: run hk-provision set-wifi")
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    prefixes, names = get_prefixes(cfg), get_hotspot_names(cfg)
    state = load_json(STATE, {})
    cooldown, retry, told, last_refresh = {}, {}, set(), 0
    log("watching for reset devices (%d in the vault)" % len(cfg["devices"]))
    while True:
        try:
            if os.path.exists(PAUSE):
                time.sleep(SCAN_EVERY)
                continue
            pending = state.get("_pending", {})

            if time.time() - last_refresh > 600:
                for suffix in cfg["devices"]:
                    if suffix not in pending:
                        remember(state, suffix, device_snapshot(ha, suffix))
                last_refresh = time.time()

            sh("ip", "link", "set", IFACE, "up")
            scan = sh("iw", "dev", IFACE, "scan", timeout=30).stdout
            for hotspot, suffix in find_hotspots(scan, set(cfg["devices"]), prefixes, names):
                if time.time() < cooldown.get(suffix, 0):
                    continue
                cooldown[suffix] = time.time() + 300
                label = cfg["devices"][suffix].get("label", suffix)
                log(f"{hotspot}: {label} was reset, recovering")
                try:
                    handle_hotspot(cfg, ha, state, hotspot, suffix)
                except Exception as e:
                    log(f"  failed: {e}")
                    notify(ha, cfg, f"{label} needs attention",
                           f"Could not give it Wi-Fi: {e}")

            for suffix in list(state.get("_pending", {})):
                if time.time() < retry.get(suffix, 0):
                    continue
                label = cfg["devices"].get(suffix, {}).get("label", suffix)
                try:
                    problems = finish(cfg, ha, state, suffix)
                    told.discard(suffix)
                    msg = "Re-paired and restored." + (
                        " Check: " + "; ".join(problems) if problems else "")
                    log(f"{label}: {msg}")
                    notify(ha, cfg, f"{label} recovered", msg)
                    dev = cfg["devices"].get(suffix, {})
                    if (cfg.get("meross_lan") and meross_host(cfg, dev)
                            and wants_meross(cfg, dev, device_snapshot(ha, suffix))):
                        try:
                            log(f"{label}: Meross LAN: " + "; ".join(link_meross_lan(ha, state, cfg, suffix)))
                        except Exception as e:
                            log(f"{label}: Meross LAN link failed (recovery is unaffected): {e}")
                except Exception as e:
                    retry[suffix] = time.time() + 60
                    log(f"{label}: pairing step failed, will retry: {e}")
                    if suffix not in told:
                        told.add(suffix)
                        notify(ha, cfg, f"{label} needs attention",
                               f"Re-pairing failed, retrying every minute: {e}")
        except Exception as e:
            log(f"loop error: {e}")
        time.sleep(SCAN_EVERY)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | cmd_learn | ###
### ------------- ###
# Records how each vault device looks in HA right now (entity IDs, area).
# Run this once while everything is healthy.
def cmd_learn():
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    state = load_json(STATE, {})
    for suffix in cfg["devices"]:
        snap = device_snapshot(ha, suffix)
        if not snap:
            print(f"{suffix}: not found in HA")
            continue
        remember(state, suffix, snap)
        print(f"{suffix}: saved {len(snap['entities'])} entities, area={snap['area_id']}")
        for key, e in snap["entities"].items():
            print(f"    {e['entity_id']}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | cmd_name | ###
### ------------ ###
# Names a paired device from its vault label. Give a label to change it first.
def cmd_name(suffix, label=None):
    suffix = suffix.lower()
    cfg = load_json(VAULT)
    check_private(VAULT, cfg["token_file"])
    if suffix not in cfg["devices"]:
        sys.exit(f"{suffix} is not in the vault: hk-provision add {suffix}")
    if label:
        cfg["devices"][suffix]["label"] = label
        save_json(VAULT, cfg)
    label = cfg["devices"][suffix].get("label", suffix)
    if label == suffix:
        sys.exit(f"give it a name: hk-provision name {suffix} 'Area | Device'")
    ha = HA(cfg["ha_url"], read_secret(cfg["token_file"]))
    problems = name_from_label(ha, load_json(STATE, {}), suffix, label)
    print(f"{suffix}: named '{label}'" + (" - check: " + "; ".join(problems) if problems else ""))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | cmd_add | ###
### ----------- ###
# Adds a device to the vault. The setup code is typed hidden, so it never
# lands in your shell history. The label is "Area | Device", for example
# "Basement | Office Lights".
def cmd_add(suffix):
    suffix = suffix.lower()
    assert re.fullmatch(r"[0-9a-f]{4}", suffix), "suffix = last 4 hex digits of the MAC"
    cfg = load_json(VAULT) or dict(DEFAULTS)
    code = getpass.getpass("HomeKit setup code (8 digits, hidden): ")
    pairing_code(code)  # validates
    label = input("Name as 'Area | Device' (e.g. Basement | Office Lights): ").strip() or suffix
    cfg["devices"][suffix] = {"code": code, "label": label}
    save_json(VAULT, cfg)
    print(f"saved {suffix} ({label})")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | cmd_set_wifi | ###
### ---------------- ###
# Stores the IoT Wi-Fi name in the vault and its password in a 600 file.
def cmd_set_wifi():
    cfg = load_json(VAULT) or dict(DEFAULTS)
    ssid = input(f"Wi-Fi name [{cfg['ssid']}]: ").strip() or cfg["ssid"]
    write_secret(WIFI_PW, getpass.getpass("Wi-Fi password (hidden): "))
    cfg["ssid"] = ssid
    save_json(VAULT, cfg)
    print("saved")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | cmd_set_token | ###
### ----------------- ###
# Stores the Home Assistant access token in a 600 file (typed hidden). Make
# the token in HA under your profile: Security, Long-lived access tokens.
def cmd_set_token():
    cfg = load_json(VAULT) or dict(DEFAULTS)
    write_secret(cfg["token_file"], getpass.getpass("Home Assistant token (hidden): "))
    save_json(VAULT, cfg)
    print(f"saved to {cfg['token_file']}")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
# SELF-TEST AND MAIN
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

### ------------ ###
### | selftest | ###
### ------------ ###
# Checks the pure helpers without touching the network or the radio.
def selftest():
    assert pairing_code("12345678") == "123-45-678"
    assert pairing_code("1234-5678") == "123-45-678"
    try:
        pairing_code("1234")
        raise SystemExit("a short code should have been rejected")
    except AssertionError:
        pass
    scan = ("BSS 48:e1:e9:00:00:aa(on wlo1)\n\tSSID: Meross_SW_00AA\n"
            "BSS aa:bb:cc:dd:ee:ff(on wlo1)\n\tSSID: Neighbour\n"
            "BSS 48:e1:e9:11:22:33(on wlo1)\n\tSSID: Meross_SW_BEEF\n"
            "BSS 48:e1:e9:aa:bb:cc(on wlo1)\n\tSSID: Meross_SW_00AA\n"
            "BSS c4:e7:ae:00:00:bb(on wlo1)\n\tSSID: Meross_SW_00BB\n"
            "BSS 11:22:33:00:00:cc(on wlo1)\n\tSSID: Meross_SW_00CC\n")
    assert find_hotspots(scan, {"00aa", "00bb", "00cc"}) == [
        ("Meross_SW_00AA", "00aa"), ("Meross_SW_00BB", "00bb")]  # both prefixes; a stranger's OUI is ignored
    assert find_hotspots(scan, set()) == []
    assert find_hotspots(scan, {"00aa", "00bb"}, ("c4:e7:ae",)) == [("Meross_SW_00BB", "00bb")]  # vault override
    assert get_prefixes({}) == MEROSS_OUIS
    other = "BSS 48:e1:e9:00:00:dd(on wlo1)\n\tSSID: Meross_PL_00DD\n"
    assert find_hotspots(other, {"00dd"}) == []                       # unknown name: ignored
    assert find_hotspots(other, {"00dd"}, names=("Meross_PL_",)) == [("Meross_PL_00DD", "00dd")]
    assert find_hotspots(scan + other, {"00aa", "00dd"}, names=("Meross_SW_", "Meross_PL_")) == [
        ("Meross_SW_00AA", "00aa"), ("Meross_PL_00DD", "00dd")]       # several names at once
    assert get_hotspot_names({}) == HOTSPOT_NAMES
    assert get_hotspot_names({"hotspots": ["A_"]}) == ("A_",)
    for bad in ([""], [5], ["x" * 30]):
        try:
            get_hotspot_names({"hotspots": bad})
            raise AssertionError("a bad hotspot name was accepted")
        except SystemExit:
            pass
    assert get_prefixes({"prefixes": ["AA:BB:CC"]}) == ("aa:bb:cc",)
    try:
        get_prefixes({"prefixes": ["nonsense"]})
        raise AssertionError("a bad prefix was accepted")
    except SystemExit:
        pass

    link_up = "Connected to 48:e1:e9:00:00:aa (on wlo1)"
    unreachable = OSError(errno.EHOSTUNREACH, "No route to host")
    assert device_gone(unreachable, True, link_up)           # timed out before, now no route
    assert not device_gone(unreachable, False, link_up)      # first failure, link still up
    assert not device_gone(OSError("busy"), True, link_up)   # a different error
    assert device_gone(OSError("x"), False, "Not connected.")  # the link is gone

    assert parse_label("Basement | Office Lights") == ("Basement", "Office Lights")
    assert parse_label("Office Light") == (None, "Office Light")
    assert slug("Pat's Office Lights") == "pats_office_lights"
    snap = {"device_id": "d1", "entities": {
        "x1": {"entity_id": "switch.meross_00aa"},
        "x2": {"entity_id": "button.meross_00aa_identify"}}}
    steps = naming_steps(snap, "Basement | Pat's Office Lights", "area1")
    assert steps[0] == {"type": "config/device_registry/update", "device_id": "d1",
                        "name_by_user": "Pat's Office Lights", "area_id": "area1"}
    assert steps[1] == {"type": "config/entity_registry/update",
                        "entity_id": "switch.meross_00aa",
                        "new_entity_id": "switch.basement_pats_office_lights",
                        "icon": "mdi:lightbulb-group"}
    assert len(steps) == 2                                   # the identify button is left alone
    two = {"device_id": "d1", "entities": {"a": {"entity_id": "switch.x_1"},
                                           "b": {"entity_id": "switch.x_2"}}}
    assert [s.get("new_entity_id") for s in naming_steps(two, "Fan", None)[1:]] == [
        "switch.fan_1", "switch.fan_2"]                      # two of a kind get numbers
    assert "area_id" not in naming_steps(two, "Fan", None)[0]
    assert [pick_icon(n) for n in ("Fan", "Floor Lamp", "Lights and Plug", "Ceiling Lights", "Door Opener",
                                   "Island Light", "Chandelier Lights", "LED Strip", "Thing")] == [
        "mdi:fan", "mdi:lamp", "mdi:power-plug", "mdi:ceiling-light", "mdi:garage",
        "mdi:lightbulb", "mdi:chandelier", "mdi:led-strip-variant", None]
    assert "icon" not in naming_steps(two, "Thing", None)[1]

    assert derive_dns("Basement | Pat's Office Lights") == "patsofficelights.basement"   # same vectors as dns-sync
    assert derive_dns("Basement Bathroom | Fan") == "fan.basementbathroom"
    assert derive_dns("Office Light") == "officelight" and derive_dns("") == "" and derive_dns("A | ") == ""
    assert meross_host({"dns_zone": "iot.example.net"}, {"label": "Basement | Fan"}) == "fan.basement.iot.example.net"
    assert meross_host({"dns_zone": "iot.example.net"}, {"label": "Basement | Fan", "host": "10.1.1.9"}) == "10.1.1.9"
    hw = {"type": "mss110", "uuid": "U" * 32, "macAddress": "aa:bb:cc:dd:ee:ff"}
    key = hashlib.md5(b"mss110" + b"U" * 32 + b"aa:bb:cc:dd:ee:ff").hexdigest()
    assert aes_cbc(base64.b64decode(wifix_password("hunter2", hw)), key, decrypt=True) == b"hunter2" + b"\0" * 9
    msg = json.dumps({"a": 1}).encode()
    assert aes_cbc(aes_cbc(msg, key), key, decrypt=True).rstrip(b"\0") == msg   # the channel round trip
    with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
        pub1, fin1 = ecdh_start(t1)
        pub2, fin2 = ecdh_start(t2)
        assert len(pub1) == 65 and pub1[0] == 4 and fin1(pub2) == fin2(pub1) and len(fin1(pub2)) == 32   # both sides agree
    mer, other = {"manufacturer": "Meross"}, {"manufacturer": "Acme", "macs": ["aa:bb:cc:00:00:01"]}
    assert wants_meross({}, {}, mer) and wants_meross({}, {}, {"macs": ["48:E1:E9:00:00:01"]})
    assert not wants_meross({}, {}, other) and not wants_meross({}, {}, None)
    assert not wants_meross({}, {"meross_lan": False}, mer) and wants_meross({}, {"meross_lan": True}, other)
    assert meross_host({}, {"label": "Basement | Fan"}) is None and resolves("127.0.0.1")
    assert valid_host("10.0.20.5") and valid_host("office.iot.example.net")
    assert not valid_host("") and not valid_host("a b") and not valid_host("x;y")
    devs = [{"id": "m1", "config_entries": ["e1"], "connections": [["mac", "48:E1:E9:00:00:AA"]]},
            {"id": "m2", "config_entries": ["e1"], "connections": []},
            {"id": "h1", "config_entries": ["hk"], "connections": [["mac", "48:e1:e9:00:00:aa"]]}]
    assert find_meross_lan(devs, ["e1"], "00aa")["id"] == "m1"          # by MAC, not the HomeKit device
    assert find_meross_lan(devs, ["e1"], "ffff", saved_id="m2")["id"] == "m2"   # by saved ID
    assert find_meross_lan(devs, ["e1"], "ffff") is None
    dev = {"id": "m1", "name": "Dimmer Switch", "config_entries": ["e1"]}
    entry = {"entry_id": "e1", "title": "mss550x - 2112dd3e"}
    ents = [{"entity_id": "switch.dimmer_switch", "device_id": "m1", "platform": "meross_lan"},
            {"entity_id": "select.dimmer_switch_led_mode", "device_id": "m1", "platform": "meross_lan", "labels": ["old"]},
            {"entity_id": "update.dimmer_switch_update", "device_id": "m1", "platform": "meross_lan", "hidden_by": "integration"},
            {"entity_id": "sensor.dimmer_switch_signal_strength", "device_id": "m1", "platform": "meross_lan", "hidden_by": "user"},
            {"entity_id": "switch.dimmer_switch_2", "device_id": "other", "platform": "meross_lan"},
            {"entity_id": "switch.hk", "device_id": "h1", "platform": "homekit_controller"}]
    st = meross_steps(entry, dev, ents, "Josh's Office Lights", "L1", "basement", False)
    u = "config/entity_registry/update"
    assert st == [
        {"type": "config/device_registry/update", "device_id": "m1",
         "name_by_user": "Josh's Office Lights (Meross LAN)", "area_id": "basement"},
        {"type": "config_entries/update", "entry_id": "e1", "title": "Meross LAN: Josh's Office Lights"},
        {"type": u, "entity_id": "switch.dimmer_switch", "new_entity_id": "switch.meross_joshs_office_lights",
         "hidden_by": "user", "labels": ["L1"], "icon": "mdi:lightbulb-group"},
        {"type": u, "entity_id": "select.dimmer_switch_led_mode",
         "new_entity_id": "select.meross_joshs_office_lights_led_mode", "hidden_by": "user", "labels": ["L1", "old"]},
        {"type": u, "entity_id": "update.dimmer_switch_update",
         "new_entity_id": "update.meross_joshs_office_lights_update", "hidden_by": None, "labels": ["L1"]},
        {"type": u, "entity_id": "sensor.dimmer_switch_signal_strength",
         "new_entity_id": "sensor.meross_joshs_office_lights_signal_strength", "labels": ["L1"]}]   # HomeKit and other devices untouched
    done_dev = {**dev, "name_by_user": "Josh's Office Lights (Meross LAN)", "area_id": "basement"}
    done_entry = {**entry, "title": "Meross LAN: Josh's Office Lights"}
    done = [{**e, "entity_id": e["entity_id"].replace("dimmer_switch", "meross_joshs_office_lights"), "labels": ["L1", "old"], "icon": "mdi:lightbulb-group",
             "hidden_by": None if e["entity_id"].startswith("update") else "user"} for e in ents[:4]]
    assert meross_steps(done_entry, done_dev, done, "Josh's Office Lights", "L1", "basement", False) == []   # second run does nothing
    btn = [{"entity_id": "button.meross_x_update", "device_id": "m1", "platform": "meross_lan", "hidden_by": "user", "labels": ["L1"]},
           {"entity_id": "button.meross_x_restart", "device_id": "m1", "platform": "meross_lan", "labels": ["L1"]}]
    assert [(x["entity_id"], x.get("hidden_by", "-")) for x in meross_steps(done_entry, {**done_dev, "name": "X"}, btn, "X", "L1", "basement", False)
            if x["type"] == u] == [("button.meross_x_update", None), ("button.meross_x_restart", "user")]   # Update button shown, Restart hidden
    shown = meross_steps(done_entry, done_dev, [{**done[0], "hidden_by": None}], "Josh's Office Lights", "L1", "basement", True)
    assert shown == []                                                      # meross_visible keeps entities shown
    clash = ents[:1] + [{"entity_id": "switch.meross_joshs_office_lights", "device_id": "x", "platform": "other"}]
    assert "new_entity_id" not in meross_steps(entry, dev, clash, "Josh's Office Lights", "L1", None, True)[-1]   # never takes an ID in use
    assert [s["type"] for s in meross_steps(entry, dev, [], "X", None, None, True)] == ["config/device_registry/update", "config_entries/update"]
    calls = []

    def run_sync(devices, saved, check=False):      # cmd_sync with Home Assistant and the files stubbed out
        def fake_link(ha, st, cfg, sfx):
            if sfx == "bad":
                raise RuntimeError("boom")
            calls.append(("link", sfx))
            return ["added to Meross LAN"]
        stubs = {"load_json": lambda p, d=None: {"token_file": "t", "ha_url": "u", "devices": devices} if p == VAULT else saved,
                 "check_private": lambda *a: None, "read_secret": lambda p: "x", "HA": lambda *a: None,
                 "device_snapshot": lambda ha, sfx: None if sfx == "gone" else {"entities": {}, "manufacturer": "Acme" if sfx == "zz" else "Meross"},
                 "name_from_label": lambda ha, st, sfx, lab: calls.append(("name", sfx)) or [],
                 "link_meross_lan": fake_link,
                 "pin": lambda ha, cfg, apply: [f"pin apply={apply}"],
                 "meross_registry": lambda ha: ([{"entry_id": "e1"}], [{"id": "m1", "config_entries": ["e1"],
                                                                      "connections": [["mac", "48:e1:e9:00:aa:aa"]]}], [])}
        keep, out, code = {k: globals()[k] for k in stubs}, io.StringIO(), None
        globals().update(stubs)
        try:
            with contextlib.redirect_stdout(out):
                try:
                    cmd_sync(check)
                except SystemExit as e:
                    code = e.code
        finally:
            globals().update(keep)
        return code, out.getvalue().splitlines()

    code, lines = run_sync({"aa": {"label": "A | One"}, "bad": {"label": "X | Bad"}, "bb": {"label": "B | Two"},
                            "cc": {"label": "C | Three"}, "dd": {}, "gone": {"label": "G | Gone"},
                            "zz": {"label": "Z | Lamp"}},
                           {"aa": {}, "bad": {}, "cc": {}, "gone": {}, "zz": {}})
    assert code == 1 and calls == [("link", "aa"), ("name", "bb"), ("link", "bb"), ("link", "cc"), ("link", "dd")]
    assert lines == ["aa: added to Meross LAN", "bad: FAILED: boom", "bb: named from its label; added to Meross LAN",
                     "cc: added to Meross LAN", "dd: not named: no label in the vault; added to Meross LAN",
                     "gone: not found in HA, skipped",
                     'zz: not a Meross device, skipped (set "meross_lan": true on it to force)',
                     "bridge pin: pin apply=True"]
    calls.clear()
    code, lines = run_sync({"aaaa": {"label": "A | One"}, "bbbb": {"label": "B | Two", "host": "127.0.0.1"}, "cccc": {"label": "C | Three"}},
                           {"aaaa": {}, "bbbb": {}}, check=True)
    assert code == 0 and not calls and lines == [
        "aaaa: in Meross LAN", "bbbb: would be added to Meross LAN at 127.0.0.1",
        "cccc: would be named from its label; no address for Meross LAN: set dns_zone, or hk-provision host cccc <ip-or-name>",
        "bridge pin: pin apply=False"]   # --check changes nothing
    assert flow_next({"type": "create_entry"}, "h")["do"] == "done"
    assert flow_next({"type": "menu", "menu_options": ["profile", "device"]}, "h") == {"do": "menu", "option": "device"}
    assert flow_next({"type": "menu", "menu_options": ["cloud_account", "profile"]}, "h")["do"] == "stop"
    form = {"type": "form", "data_schema": [{"name": "host"}, {"name": "key", "optional": True},
                                            {"name": "protocol", "default": "auto"}]}
    assert flow_next(form, "10.1.1.1") == {"do": "submit", "data": {"host": "10.1.1.1", "key": "", "protocol": "auto"}}
    assert flow_next({"type": "form", "data_schema": [{"name": "mystery"}]}, "h")["do"] == "stop"
    assert flow_next({"type": "form", "errors": {"base": "cannot_connect"}}, "h")["do"] == "stop"

    with tempfile.NamedTemporaryFile() as f:
        os.chmod(f.name, 0o600)
        check_private(f.name)
        os.chmod(f.name, 0o644)
        try:
            check_private(f.name)
            raise AssertionError("a world-readable secret file was accepted")
        except SystemExit:
            pass
    # pin: which entities are pinned, and the bridge is always started again
    devs = [{"id": "h1", "name": "MSS550-00aa", "identifiers": [["homekit_controller:accessory-id", "x"]]},
            {"id": "h2", "name": "MSS550-00bb", "identifiers": [["homekit_controller:accessory-id", "y"]]},
            {"id": "m1", "name": "Office", "identifiers": [["meross_lan", "z"]]}]
    ents = [{"entity_id": "switch.a_lights", "platform": "homekit_controller", "device_id": "h1", "unique_id": "AA:01_1_9"},
            {"entity_id": "button.a_identify", "platform": "homekit_controller", "device_id": "h1", "unique_id": "AA:01_1_2"},
            {"entity_id": "switch.b", "platform": "homekit_controller", "device_id": "h2", "unique_id": "BB:02_1_9"},
            {"entity_id": "switch.meross_a", "platform": "meross_lan", "device_id": "m1", "unique_id": "q"}]
    assert pin_targets(devs, ents, ["00aa"]) == {"switch.a_lights": "homekit_controller.switch.AA:01_1_9"}
    kid = devs + [{"id": "k1", "name": "OutLet1", "identifiers": [["homekit_controller:accessory-id", "x:2"]]}]   # not linked, same pairing
    door = ents + [{"entity_id": "cover.door", "platform": "homekit_controller", "device_id": "k1", "unique_id": "AA:01_2_9"}]
    assert pin_targets(kid, door, ["00aa"]) == {"switch.a_lights": "homekit_controller.switch.AA:01_1_9",
                                                "cover.door": "homekit_controller.cover.AA:01_2_9"}

    class FakeHA:
        def __init__(self, moved, fail=False):
            self.calls, self.moved, self.fail = [], moved, fail

        def ws(self, *msgs):
            self.calls += [m for m in msgs if m["type"] == "config_entries/disable"]
            return [devs if m["type"].startswith("config/device") else ents if m["type"].startswith("config/entity")
                    else [{"entry_id": "E1", "title": "HASS Bridge"}, {"entry_id": "E2", "title": "TV"}]
                    if m["type"] == "config_entries/get" else None for m in msgs]

        def rest(self, method, path, body):
            job = json.loads(base64.b64decode(body["payload"]))
            if job["apply"] and self.fail:
                return {"http_error": 500, "body": "boom"}
            hit = {"pinned": [], "moved": self.moved, "absent": 0, "written": job["apply"]}
            rep = {e: (hit if e == "E1" else {"pinned": [], "moved": [], "absent": 1, "written": False}) for e in job["entries"]}
            return {"service_response": {"stdout": json.dumps(rep), "stderr": "", "returncode": 0}}
    cfg = {"devices": {"00aa": {}}}
    fake = FakeHA(["switch.a_lights"])
    assert pin(fake, cfg, False) == ["HASS Bridge: 0 pinned, would pin switch.a_lights"] and fake.calls == []
    real_sleep, time.sleep = time.sleep, lambda s: None
    try:
        fake = FakeHA(["switch.a_lights"])
        assert pin(fake, cfg, True) == ["HASS Bridge: pinned 1 more; 1 pinned"]
        assert [c["disabled_by"] for c in fake.calls] == ["user", None]
        fake = FakeHA(["switch.a_lights"], fail=True)
        try:
            pin(fake, cfg, True)
            raise AssertionError("a failed pin was not reported")
        except RuntimeError:
            pass
        assert [c["disabled_by"] for c in fake.calls] == ["user", None]   # started again after a failure
    finally:
        time.sleep = real_sleep
    assert pin(FakeHA([]), cfg, False) == ["no bridge holds these devices yet"]

    print("selftest ok")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | main | ###
### -------- ###
def main():
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    if cmd == "run":
        run()
    elif cmd == "learn":
        cmd_learn()
    elif cmd == "name" and len(args) in (1, 2):
        cmd_name(*args)
    elif cmd == "add" and len(args) == 1:
        cmd_add(args[0])
    elif cmd == "host" and len(args) in (1, 2):
        cmd_host(*args)
    elif cmd == "meross-probe":
        cmd_meross_probe()
    elif cmd == "meross-link" and len(args) == 1:
        cmd_meross_link(args[0])
    elif cmd == "hotspot-probe" and len(args) == 1:
        cmd_hotspot_probe(*args)
    elif cmd == "sync" and args in ([], ["--check"]):
        cmd_sync(bool(args))
    elif cmd == "pin" and args in ([], ["--apply"]):
        cmd_pin(bool(args))
    elif cmd == "set-wifi":
        cmd_set_wifi()
    elif cmd == "set-token":
        cmd_set_token()
    elif cmd == "selftest":
        selftest()
    else:
        print("usage: hk-provision run | learn | name <last4> [label] | add <last4>"
              " | host <last4> <address> | meross-probe | meross-link <last4>"
              " | sync [--check] | pin [--apply] | set-wifi | set-token | hotspot-probe <hotspot> | selftest")
        sys.exit(1)


if __name__ == "__main__":
    main()
