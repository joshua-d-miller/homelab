# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   jobkit.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   What a job is made of.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import dataclasses

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Stop | ###
### -------- ###
# The job can't go ahead, for a reason worth telling the person.
class Stop(Exception):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Step | ###
### -------- ###
# One step of a job, and how to undo it.
@dataclasses.dataclass
class Step:
    label: str
    do: object  # returns a short note or None
    undo: object = None  # None: nothing to put back

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Plan | ###
### -------- ###
# What a job is about to do. The page shows it first; Apply runs the steps
# in order.
@dataclasses.dataclass
class Plan:
    lines: list
    steps: list
    warning: str = ""
    detail: str = ""  # the full OpenTofu plan or a diff
    after: str = ""  # what is left for the person to do
    discard: object = None
    # if a step fails, put everything back without asking: the person may not be able
    # to reach this page
    alone: bool = False
    # ask "does it still work?" afterwards. Without a yes, or if a step fails, it
    # undoes itself
    confirm: str = ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Field | ###
### --------- ###
# One thing a job asks for.
@dataclasses.dataclass
class Field:
    name: str
    label: str
    pattern: str = ""
    kind: str = "text"  # text, textarea, password, select, switch
    choices: object = None
    hint: str = ""
    optional: bool = False
    default: object = ""  # text, or a function that looks it up
    skip_one: bool = False  # not asked when there is nothing to choose
    under: str = ""  # the switch it belongs to. Only shown while that is on

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | hosts | ###
### --------- ###
# The names of the Proxmox hosts, the main one first.
def hosts(ctx):
    return (ctx.facts.get("proxmox") or {}).get("hosts", [])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | Job | ###
### ------- ###
# A job as the page lists it. `plan` makes its Plan.
@dataclasses.dataclass
class Job:
    id: str
    title: str
    area: str
    about: str
    plan: object
    fields: tuple = ()
    hidden: bool = False  # started from the thing it changes, not from the list of jobs

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | together | ###
### ------------ ###
# Runs the steps of a plan as one. When one fails, it puts them all back, and
# says so if that fails too. Returns the last note.
def together(steps):
    done, said = [], ""
    try:
        for step in steps:
            done.append(step)
            said = step.do() or said
    except BaseException as e:
        for step in reversed(done):
            try:
                if step.undo:
                    step.undo()
            except Exception as also:
                raise Stop(f"{e}. Cleaning up after it failed too: {also}") from e
        raise
    return said

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | snapshot | ###
### ------------ ###
# The first and the last step around an update. Going back only ever uses a
# snapshot this run took, never one it found.
def snapshot(ctx, number):
    taken = []

    def take():
        ctx.remote.run("proxmox", f"snapshot {number}", timeout=600)
        taken.append(number)

    def back():
        if taken:
            ctx.remote.run("proxmox", f"rollback {number}", timeout=1200)

    def drop():
        try:
            ctx.remote.run("proxmox", f"keep {number}", timeout=600)
        except Exception as e:  # the update itself worked, so this is no reason to go back
            return (
                f"it is still there, so delete the snapshot 'lab-update' of {number} in "
                f"Proxmox ({e})"
            )

    return Step("Take a snapshot", take, back), Step("Delete the snapshot", drop)
