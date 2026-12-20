#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   hk_pin
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-20
#   Updated:   2026-12-20
#
#   Purpose:   Runs inside Home Assistant (as /config/hk_pin.py, called by the
#              hk_pin shell_command in hk_pin.yaml) for hk-provision's "pin"
#              command. The HomeKit Bridge keeps each accessory's ID (aid) in
#              /config/.storage/homekit.<entry>.aids, keyed by the entity's
#              unique ID. A reset Meross device comes back with a new unique
#              ID, so the bridge would give it a new aid and Apple Home would
#              see a new accessory. When the unique ID is not found, the bridge
#              looks the aid up by entity ID and does not move it back. So
#              this moves each given entity's aid to its entity ID, where
#              every later reset finds it. The aid itself never changes, so
#              Apple Home sees no difference.
#
#   Usage:     python3 hk_pin.py <payload>      (payload = base64 of JSON)
#              python3 hk_pin.py --selftest
#              JSON: {"entries": [<homekit entry id>, ...],
#                     "pins": {<entity_id>: <platform.domain.unique_id>},
#                     "apply": false}
#              Prints a JSON report per entry: pinned, moved (or would be
#              moved), and how many of the pins that file does not hold.
#              With "apply", writes only files that change, after a copy to
#              <file>.bak-hkpin. The bridge must be stopped (hk-provision
#              disables the entry first), or it writes its own copy back.
#
#   Returns:   0, or 1 on a bad payload.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-20 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #

import base64
import json
import os
import re
import shutil
import sys

STORE = "/config/.storage"
ENTRY_ID = re.compile(r"[0-9A-Za-z]{10,40}")
ENTITY_ID = re.compile(r"[a-z_]+\.[0-9a-z_]+")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | rekey | ###
### --------- ###
# Moves each entity's aid from its unique-ID key to its entity-ID key, in the
# "data" part of one aids file. The unique-ID key is looked up first by the
# bridge, so when it exists it is the aid Apple Home uses now: that one wins,
# even over an older entity-ID key. Returns (pinned, moved, absent).
def rekey(data, pins):
    alloc = data.setdefault("allocations", {})
    types = data.get("accessory_types", {})
    pinned, moved, absent = [], [], 0
    for eid, uid in sorted(pins.items()):
        if uid in alloc:
            alloc[eid] = alloc.pop(uid)
            if uid in types:
                types[eid] = types.pop(uid)
            moved.append(eid)
        elif eid in alloc:
            pinned.append(eid)
        else:
            absent += 1
    return pinned, moved, absent

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | main | ###
### -------- ###
def main(arg):
    try:
        job = json.loads(base64.b64decode(arg, validate=True))
        entries, pins, apply = job["entries"], job["pins"], bool(job.get("apply"))
        assert all(isinstance(e, str) and ENTRY_ID.fullmatch(e) for e in entries)
        assert all(ENTITY_ID.fullmatch(k) and isinstance(v, str) for k, v in pins.items())
    except Exception as e:
        print(json.dumps({"error": f"bad payload: {e}"}))
        return 1
    report = {}
    for entry in entries:
        path = f"{STORE}/homekit.{entry}.aids"
        if not os.path.exists(path):
            report[entry] = {"error": "no aids file"}
            continue
        with open(path) as f:
            doc = json.load(f)
        pinned, moved, absent = rekey(doc.setdefault("data", {}), pins)
        report[entry] = {"pinned": pinned, "moved": moved, "absent": absent, "written": False}
        if apply and moved:
            shutil.copy2(path, path + ".bak-hkpin")
            with open(path + ".tmp", "w") as f:
                json.dump(doc, f, indent=4)
            os.replace(path + ".tmp", path)
            report[entry]["written"] = True
    print(json.dumps(report))
    return 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | selftest | ###
### ------------ ###
def selftest():
    data = {"allocations": {"homekit_controller.switch.AA_1_9": 11, "switch.done": 12,
                            "homekit_controller.light.BB_1_9": 13, "light.both": 99,
                            "other.thing": 14},
            "accessory_types": {"homekit_controller.switch.AA_1_9": "outlet"}}
    pins = {"switch.new": "homekit_controller.switch.AA_1_9",
            "switch.done": "homekit_controller.switch.CC_1_9",
            "light.both": "homekit_controller.light.BB_1_9",
            "switch.gone": "homekit_controller.switch.DD_1_9"}
    pinned, moved, absent = rekey(data, pins)
    assert moved == ["light.both", "switch.new"] and pinned == ["switch.done"] and absent == 1
    assert data["allocations"] == {"switch.new": 11, "switch.done": 12, "light.both": 13, "other.thing": 14}
    assert data["accessory_types"] == {"switch.new": "outlet"}
    assert rekey(data, pins)[1] == []            # running it again changes nothing
    assert main("not base64!") == 1
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
