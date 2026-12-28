# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   push.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-28
#   Updated:   2026-12-28
#
#   Purpose:   Sends notifications to the phones and computers that turned
#              them on, through the service of their browser's maker (Web
#              Push). Those services can't read them. openssl does the keys
#              and AES, so nothing has to be installed.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-28 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import base64, hashlib, hmac, json, os, subprocess, tempfile, threading, time
import urllib.parse

from clients import ApiError, request

# Apple, Google, Mozilla and Microsoft. The page sends to no other address.
SERVICES = (
    ".push.apple.com",
    "fcm.googleapis.com",
    ".push.services.mozilla.com",
    ".notify.windows.com",
)
# What comes before the 65 bytes of a public P-256 key in DER.
SPKI = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d030107034200")
busy = threading.Lock()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | openssl | ###
### ----------- ###
# Runs openssl and returns what it prints.
def openssl(*args, data=b""):
    r = subprocess.run(["openssl", *args], input=data, capture_output=True, timeout=30)
    if r.returncode:
        raise ApiError(f"openssl stopped: {r.stderr.decode(errors='replace').strip()[-200:]}")
    return r.stdout

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | b64 and unb64 | ###
### ----------------- ###
# The base64 of the web: other letters, and no padding.
def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()

def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | new_key | ###
### ----------- ###
# Makes a private P-256 key in a file.
def new_key(path):
    openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", path)
    os.chmod(path, 0o600)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | public | ###
### ---------- ###
# The public half of a key, as 65 bytes.
def public(path):
    return openssl("pkey", "-in", path, "-pubout", "-outform", "DER")[-65:]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | own | ###
### ------- ###
# This page's own key, made the first time. Phones only accept messages
# signed with the key they were given.
def own(state):
    path = state / "push.pem"
    with busy:
        if not path.exists():
            new_key(f"{path}.new")
            os.replace(f"{path}.new", path)
    return path

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | sealed | ###
### ---------- ###
# AES-128-GCM: the text encrypted, and 16 bytes that prove nobody changed it.
def sealed(key, nonce, text):
    count = len(text) // 16 + 1
    blocks = bytes(16) + b"".join(nonce + (i + 1).to_bytes(4, "big") for i in range(count + 1))
    out = openssl("enc", "-aes-128-ecb", "-nopad", "-K", key.hex(), data=blocks)
    h, first, stream = int.from_bytes(out[:16], "big"), out[16:32], out[32:]
    hidden = bytes(a ^ b for a, b in zip(text, stream))
    tag = 0
    padded = hidden + bytes(-len(hidden) % 16) + (8 * len(hidden)).to_bytes(16, "big")
    for i in range(0, len(padded), 16):
        x, tag = tag ^ int.from_bytes(padded[i : i + 16], "big"), 0
        for bit in range(127, -1, -1):  # x times h, the way GCM multiplies
            tag ^= (x >> bit & 1) * h
            h = h >> 1 ^ (h & 1) * (0xE1 << 120)
        h = int.from_bytes(out[:16], "big")
    return hidden + bytes(a ^ b for a, b in zip(tag.to_bytes(16, "big"), first))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | encrypt | ###
### ----------- ###
# A message only this phone can read (RFC 8291). `key` and `salt` are new for
# every message; tests bring their own.
def encrypt(text, theirs, auth, key=None, salt=None):
    mac = lambda k, *parts: hmac.new(k, b"".join(parts), hashlib.sha256).digest()
    salt = salt or os.urandom(16)
    with tempfile.TemporaryDirectory() as d:
        if not key:
            key = f"{d}/key"
            new_key(key)
        with open(f"{d}/theirs", "wb") as f:
            f.write(SPKI + theirs)
        peer = ("-peerkey", f"{d}/theirs", "-peerform", "DER")
        shared, mine = openssl("pkeyutl", "-derive", "-inkey", key, *peer), public(key)
    secret = mac(mac(auth, shared), b"WebPush: info\0", theirs, mine, b"\1")
    start = mac(salt, secret)
    aes = mac(start, b"Content-Encoding: aes128gcm\0\1")[:16]
    nonce = mac(start, b"Content-Encoding: nonce\0\1")[:12]
    # the 2 says that this is the last part
    return salt + (4096).to_bytes(4, "big") + b"\x41" + mine + sealed(aes, nonce, text + b"\2")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | signed | ###
### ---------- ###
# Proof that a message comes from this page (RFC 8292).
def signed(path, service, host):
    about = {"aud": service, "exp": int(time.time()) + 12 * 3600, "sub": f"https://{host}"}
    text = ".".join(b64(json.dumps(x).encode()) for x in ({"typ": "JWT", "alg": "ES256"}, about))
    der = openssl("dgst", "-sha256", "-sign", str(path), data=text.encode())
    # openssl gives two numbers in DER. The web wants them as 32 bytes each.
    r_end = 4 + der[3]
    numbers = der[4:r_end], der[r_end + 2 :]
    return text + "." + b64(b"".join(n.lstrip(b"\0").rjust(32, b"\0") for n in numbers))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | devices | ###
### ----------- ###
# The phones and computers that turned notifications on.
def devices(state):
    try:
        return json.loads((state / "push.json").read_text())
    except FileNotFoundError:
        return []

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | keep | ###
### -------- ###
# Replaces or drops one device in the list.
def keep(state, endpoint, device=None):
    with busy:
        rows = [d for d in devices(state) if d["endpoint"] != endpoint] + [device] * bool(device)
        new = state / "push.json.new"
        new.write_text(json.dumps(rows))
        new.chmod(0o600)
        os.replace(new, state / "push.json")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | add | ###
### ------- ###
# Adds a device, once a first message to it was accepted.
def add(state, host, given, browser):
    try:
        endpoint, keys = given["endpoint"], given["keys"]
        u = urllib.parse.urlsplit(endpoint)
        fine = (
            u.scheme == "https"
            and u.netloc == u.hostname
            and f".{u.hostname}".endswith(tuple("." + s.lstrip(".") for s in SERVICES))
            and len(endpoint) < 2000
            and (len(unb64(keys["p256dh"])), len(unb64(keys["auth"]))) == (65, 16)
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        fine = False
    if not fine:
        raise ApiError("This browser's notification service is not one this page knows")
    kinds = ("iPhone", "iPad", "Android", "Windows", "Macintosh", "Linux")
    device = {
        "endpoint": endpoint,
        "p256dh": keys["p256dh"],
        "auth": keys["auth"],
        "name": next((k for k in kinds if k in browser), "Browser").replace("intosh", ""),
    }
    send(state, host, device, "Alerts are on", "You hear from this page when something breaks.")
    keep(state, endpoint, device)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | send | ###
### -------- ###
# Sends one message to one device.
def send(state, host, device, title, message):
    path, u = own(state), urllib.parse.urlsplit(device["endpoint"])
    text = json.dumps({"title": title, "message": message}).encode()
    body = encrypt(text, unb64(device["p256dh"]), unb64(device["auth"]))
    proof = signed(path, f"https://{u.netloc}", host)
    request(
        f"The notification service of {device['name']}",
        "POST",
        device["endpoint"],
        {
            "Authorization": f"vapid t={proof}, k={b64(public(path))}",
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            "TTL": "86400",
            "Urgency": "high",
        },
        body,
        raw=True,
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | send_all | ###
### ------------ ###
# Sends a message to every device. Forgets the ones that turned it off, and
# fails when it reached none.
def send_all(state, host, title, message):
    sent, problem = 0, "no phone has alerts on any more"
    for d in devices(state):
        try:
            send(state, host, d, title, message)
            sent += 1
        except ApiError as e:
            problem = str(e)
            if getattr(e, "code", None) in (404, 410):
                keep(state, d["endpoint"])
    if not sent:
        raise ApiError(problem)
