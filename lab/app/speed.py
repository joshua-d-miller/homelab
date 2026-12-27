# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   speed.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Measures the internet connection against Cloudflare, the same
#              way speed.cloudflare.com does.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import http.client, json, os, threading, time

from clients import tls

HOST, SECONDS, LINES, KEEP = "speed.cloudflare.com", 6, 6, 90
HEADERS = {"User-Agent": "Mozilla/5.0", "Connection": "keep-alive"}
running = threading.Lock()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | connect | ###
### ----------- ###
# A connection to the test site.
def connect():
    # Honors a proxy if the machine has one, which containers here don't.
    return http.client.HTTPSConnection(HOST, timeout=15, context=tls())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | ping | ###
### -------- ###
# The shortest of a few round trips, in milliseconds.
def ping():
    c, best = connect(), []
    for _ in range(6):
        start = time.monotonic()
        c.request("GET", "/__down?bytes=0", headers=HEADERS)
        r = c.getresponse()
        r.read()
        if r.status != 200:
            raise OSError(f"the test site answered {r.status}")
        best.append((time.monotonic() - start) * 1000)
    c.close()
    return round(min(best[1:]))  # the first one also opens the connection

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | many | ###
### -------- ###
# Run on several connections and count what moved after the first second,
# once they are all at full speed.
def many(work):
    begin = time.monotonic()
    counted, problems = [0] * LINES, []

    def go(i):
        try:
            while time.monotonic() - begin < SECONDS:
                for n in work():
                    now = time.monotonic() - begin
                    if now > SECONDS:
                        return
                    if now > 1:
                        counted[i] += n
        except (OSError, http.client.HTTPException) as e:
            problems.append(e)

    threads = [threading.Thread(target=go, args=(i,)) for i in range(LINES)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    if len(problems) == LINES or not sum(counted):
        raise OSError(f"the test did not run: {problems[0] if problems else 'nothing moved'}")
    return round(sum(counted) * 8 / (SECONDS - 1) / 1e6)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | down | ###
### -------- ###
# Downloads one block, and says how much came in as it arrives.
def down():
    c = connect()
    try:
        c.request("GET", "/__down?bytes=50000000", headers=HEADERS)
        r = c.getresponse()
        if r.status != 200:
            raise OSError(f"the test site answered {r.status}")
        while block := r.read(262144):
            yield len(block)
    finally:
        c.close()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------ ###
### | up | ###
### ------ ###
# Uploads one block, and says how much went out as it goes.
def up():
    c, block, size = connect(), bytes(131072), 25 * 2**20
    try:
        c.putrequest("POST", "/__up")
        for k, v in {
            **HEADERS,
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }.items():
            c.putheader(k, v)
        c.endheaders()
        for _ in range(size // len(block)):
            c.send(block)
            yield len(block)
        c.getresponse().read()
    finally:
        c.close()

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | read | ###
### -------- ###
# The saved measurements.
def read(state):
    try:
        return json.loads((state / "speed.json").read_text())
    except FileNotFoundError:
        return []

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | measure | ###
### ----------- ###
# One test. Returns its result, or None when one is already running.
def measure(state):
    if not running.acquire(blocking=False):
        return None
    try:
        row = {"at": int(time.time())}
        try:
            row.update(ping=ping(), down=many(down), up=many(up))
        except (OSError, http.client.HTTPException) as e:
            row["error"] = str(e)[:200]
        tmp = state / f".speed.{os.getpid()}"
        tmp.write_text(json.dumps([*read(state), row][-KEEP:]))
        os.replace(tmp, state / "speed.json")
        return row
    finally:
        running.release()
