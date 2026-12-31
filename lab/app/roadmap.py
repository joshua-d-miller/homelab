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

import modules, rules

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
### -------- ###
### | seen | ###
### -------- ###
# What the last look at the network says about a step: (done, note), or None
# when its words are not something the page can see. It never guesses: without
# facts there is no answer.
def seen(step, facts, settings, lists):
    guests = {g["id"]: g["name"] for g in (facts.get("proxmox") or {}).get("guests", [])}
    if guests and (m := re.search(r"^(?:delete|remove) (?:vm|lxc|container) (\d+)$", step, re.I)):
        name = guests.get(int(m[1]))
        return not name, f"{name} is still there" if name else "It is gone"
    if m := re.search(r"pct set (\d+) --hostname (\S+)$", step):
        name = guests.get(int(m[1]))
        return (name == m[2], f"It is called {name}") if name else None
    if m := re.search(r'^set "(\w+)" to (true|false)\b', step, re.I):
        known = m[1] in modules.MODULES
        on = modules.on(settings, m[1]) if known else settings.get(m[1], True)
        return on == (m[2].lower() == "true"), f"It is {str(on).lower()}"
    used = [b for b in (facts.get("opnsense") or {}).get("blocklists", []) if b["enabled"]]
    if m := re.search(r"\bremove (.+)$", step, re.I):
        key = next((k for k, n in lists.items() if n.lower() == m[1].lower()), None)
        if key and used:
            on = any(key in b["types"] for b in used)
            return not on, "It is still used" if on else "It is not used"
    if facts.get("npm") and re.search(r"\b(remaining sites|old certificates)\b", step, re.I):
        late = rules.late(facts, settings)
        if late is None:
            return None
        if late or "sites" in step.lower():
            return not late, "Left: " + ", ".join(late) if late else "Every site has moved"
        in_use = {str(x["certificate_id"]) for x in facts["npm"]["sites"]}
        old = [c["name"] for k, c in facts["npm"]["certificates"].items() if k not in in_use]
        return not old, "Not used: " + ", ".join(old) if old else "Only used ones are left"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | look | ###
### -------- ###
# The plans as the page shows them, with what it sees at each step. That is
# never saved, so it is always about now.
def look(plans, facts, settings, lists):
    return [
        {
            **p,
            "steps": [
                {**s, "seen": {"done": found[0], "note": found[1]}} if found else s
                for s in p["steps"]
                for found in [seen(s["text"], facts, settings, lists)]
            ],
        }
        for p in plans
    ]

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
