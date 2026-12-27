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
    confirm: str = ""     # ask "does it still work?" afterwards. Without a yes, or if a step fails, it undoes itself


@dataclasses.dataclass
class Field:
    name: str
    label: str
    pattern: str = ""
    kind: str = "text"    # text, textarea, password, select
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
