"""What a job is made of."""
import dataclasses


class Stop(Exception):
    """The job can't go ahead, for a reason worth telling the person."""


@dataclasses.dataclass
class Step:
    label: str
    do: object            # returns a short note or None
    undo: object = None   # None: nothing to put back


@dataclasses.dataclass
class Plan:
    lines: list
    steps: list
    warning: str = ""
    detail: str = ""      # the full OpenTofu plan or a diff
    after: str = ""       # what is left for the person to do
    discard: object = None
    alone: bool = False   # if a step fails, put everything back without asking: the person may not be able to reach this page
    confirm: str = ""     # ask "does it still work?" afterwards. Without a yes, or if a step fails, it undoes itself


@dataclasses.dataclass
class Field:
    name: str
    label: str
    pattern: str = ""
    kind: str = "text"    # text, textarea, password, select, switch
    choices: object = None
    hint: str = ""
    optional: bool = False
    default: object = ""  # text, or a function that looks it up


@dataclasses.dataclass
class Job:
    id: str
    title: str
    area: str
    about: str
    plan: object
    fields: tuple = ()
    hidden: bool = False  # started from the thing it changes, not from the list of jobs


def snapshot(ctx, number):
    """The first and the last step around an update. Going back only ever uses a snapshot this run took, never one it found."""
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
            return f"it is still there, so delete the snapshot 'lab-update' of {number} in Proxmox ({e})"
    return Step("Take a snapshot", take, back), Step("Delete the snapshot", drop)
