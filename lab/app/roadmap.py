# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   roadmap.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Plans for later. They live in roadmap.json, so git keeps every
#              version.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import datetime, re, secrets

STATUS = {"now": "Doing now", "next": "Next", "later": "Later", "idea": "Ideas", "done": "Done"}
FILE = "roadmap.json"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Wrong | ###
### --------- ###
# What was typed can't be saved, for a reason worth telling the person.
class Wrong(Exception):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | text | ###
### -------- ###
# Checks one text: its length, and no control characters.
def text(v, label, most, least=0):
    v = re.sub(r"[^\S\n]+", " ", str(v if v is not None else "")).strip()
    if not least <= len(v) <= most or any(ord(c) < 32 and c != "\n" for c in v):
        raise Wrong(f"{label}: use {least or 'up'} to {most} letters")
    return v

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | clean | ###
### --------- ###
# A plan from the form. Steps keep their tick when the words stay the same.
def clean(body, old=None):
    if body.get("status") not in STATUS:
        raise Wrong("Pick where this plan belongs")
    steps = body.get("steps")
    if (
        not isinstance(steps, list)
        or len(steps) > 60
        or not all(isinstance(s, dict) for s in steps)
    ):
        raise Wrong("Steps: use up to 60 lines")
    today = datetime.date.today().isoformat()
    return {
        "id": old["id"] if old else secrets.token_hex(4),
        "title": text(body.get("title"), "Title", 120, 1),
        "why": text(body.get("why"), "Notes", 4000),
        "status": body["status"],
        "steps": [
            {"text": t, "done": s.get("done") is True}
            for s in steps
            if (t := text(s.get("text"), "Step", 400))
        ],
        "added": old["added"] if old else today,
        "changed": today,
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | change | ###
### ---------- ###
# Returns (new list, what happened). body: {"id", "delete"} or a whole plan.
def change(plans, body):
    at = next((i for i, p in enumerate(plans) if p["id"] == body.get("id")), None)
    if body.get("id") and at is None:
        raise Wrong("That plan is no longer there. Reload the page")
    if body.get("delete") is True:
        if at is None:
            raise Wrong("That plan is no longer there. Reload the page")
        return plans[:at] + plans[at + 1 :], f"Roadmap: delete '{plans[at]['title']}'"
    if at is None:
        new = clean(body)
        return [new, *plans], f"Roadmap: add '{new['title']}'"
    new = clean(body, plans[at])
    moved = f", now under {STATUS[new['status']]}" if new["status"] != plans[at]["status"] else ""
    return plans[:at] + [new] + plans[at + 1 :], f"Roadmap: revise '{new['title']}'{moved}"
