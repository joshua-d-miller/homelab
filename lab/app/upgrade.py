# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   upgrade.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   Keeps this page's own code up to date from its public
#              repository. What is local (local/ and the files in
#              bootstrap/local.txt) stays.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import fnmatch, hashlib, http.client, json, os, pathlib, shutil, socket, subprocess, sys
import tempfile, threading, time

from clients import ApiError
from jobkit import Field, Job, Plan, Step, Stop

SOURCE = {"repo": "https://github.com/joshua-d-miller/homelab", "branch": "main", "folder": "lab"}
TITLE, BY_HOST = "Update this page", "Let Proxmox install it"
# These run as root, on the Proxmox host or in the container. The page can't change
# them, and shouldn't be able to.
ROOTS = (
    "bootstrap/*",
    "remote/*",
    "rebuild/opnsense.py",
    "rebuild/homeassistant.py",
    "*/versions.tf",
)
fetching, asking, _news = threading.Lock(), threading.Lock(), {"at": 0, "row": {}}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | git | ###
### ------- ###
# Runs git in a folder. Returns what it prints.
def git(folder, *args):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, timeout=300)
    if r.returncode:
        raise ApiError(f"git stopped: {r.stderr.decode(errors='replace').strip()[-300:]}")
    return r.stdout

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | matches | ###
### ----------- ###
# Whether a path is one of the patterns, or inside one.
def matches(path, patterns):
    return any(fnmatch.fnmatch(path, p) or path.startswith(p + "/") for p in patterns)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | local | ###
### --------- ###
# The patterns of what is local: the folder local/ and the lines in
# bootstrap/local.txt.
def local(root):
    lines = (root / "bootstrap/local.txt").read_text().splitlines()
    return ["local", *(l.removeprefix("./") for l in lines if l.startswith("./"))]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | fetch | ###
### --------- ###
# The newest code, in a repository of its own next to the page's.
def fetch(ctx):
    s = {**SOURCE, **ctx.settings.get("code", {})}
    found = git(ctx.state, "ls-remote", s["repo"], f"refs/heads/{s['branch']}").decode().split()
    if not found:
        raise ApiError(f"{s['repo']} has no branch {s['branch']}")
    # git has two formats, and can't fetch from one into the other
    kind = "sha256" if len(found[0]) == 64 else "sha1"
    repo = ctx.state / f"code-{kind}.git"
    with fetching:  # Home and a job can ask at the same moment
        if not repo.exists():
            subprocess.run(
                ["git", "init", "-q", "--bare", f"--object-format={kind}", repo], check=True
            )
        git(
            repo, "fetch", "-q", "--no-tags", s["repo"], f"+refs/heads/{s['branch']}:refs/heads/new"
        )
    return repo, s["folder"], kind

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | files | ###
### --------- ###
# {path: (mode, blob)} of one version.
def files(repo, commit, folder, keep):
    out = {}
    for row in git(repo, "ls-tree", "-rz", f"{commit}:{folder}").decode().split("\0")[:-1]:
        about, path = row.split("\t", 1)
        mode, _, blob = about.split()
        if mode not in ("100644", "100755"):
            raise ApiError(f"{path} in the new version is not a normal file")
        out[path] = (mode, blob)
    return {p: x for p, x in out.items() if not matches(p, keep)}

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | here | ###
### -------- ###
# {path: blob} of what this page runs now. Hashed here, because its own
# repository can have the other format.
def here(root, keep, kind="sha1"):
    paths = [
        p
        for p in git(root, "ls-files", "-z").decode().split("\0")[:-1]
        if not matches(p, keep) and (root / p).is_file()
    ]
    return {
        p: hashlib.new(kind, b"blob %d\0" % len(data) + data).hexdigest()
        for p in paths
        for data in [(root / p).read_bytes()]
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | compare | ###
### ----------- ###
# The public code next to the code here: what is different, and what the new
# version no longer has.
def compare(ctx):
    repo, folder, kind = fetch(ctx)
    try:
        git(repo, "cat-file", "-e", f"new:{folder}/app/upgrade.py")
    except ApiError:
        raise ApiError("the public code has no version yet that this page can update to") from None
    keep = local(ctx.root)
    new, now = files(repo, "new", folder, keep), here(ctx.root, keep, kind)
    # A list the new code brings, and this page never had. One you have is never replaced.
    new.update(
        {
            p: x
            for p, x in files(repo, "new", folder, ["local"]).items()
            if p not in new and not (ctx.root / p).exists()
        }
    )
    differ = {p for p in new if now.get(p) != new[p][1]}
    return repo, folder, kind, keep, new, now, differ, set(now) - set(new)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | version | ###
### ----------- ###
# Which commit this page runs, or "" when its files match none of the last
# hundred.
def version(repo, folder, keep, now):
    for commit in git(repo, "log", "-100", "--format=%H", "new", "--", folder).decode().split():
        try:
            if {p: b for p, (_, b) in files(repo, commit, folder, keep).items()} == now:
                return commit
        except ApiError:
            pass
    return ""

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | row | ###
### ------- ###
# This page in the list of versions.
def row(ctx):
    repo, folder, _, keep, new, now, differ, gone = compare(ctx)
    date = lambda c: git(repo, "log", "-1", "--format=%cs", c, "--", folder).decode().strip()
    have = version(repo, folder, keep, now)
    return {
        "version": date(have) if have else "",
        "latest": f"the version of {date('new')}" if differ or gone else "",
        "root": any(matches(p, ROOTS) for p in differ | gone),
    }

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | news | ###
### -------- ###
# The same for the line at the top of Home. Asks GitHub at most every ten
# minutes, unless someone pressed the button.
def news(ctx, now=False):
    with asking:
        if now or time.time() - _news["at"] > 600:
            try:
                row_now = {**row(ctx), "error": ""}
            except (ApiError, OSError, subprocess.SubprocessError) as e:
                why = str(e) if isinstance(e, ApiError) else type(e).__name__
                row_now = {"version": "", "latest": "", "root": False, "error": why}
            _news.update(at=time.time(), row=row_now)
        return _news["row"]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | try_out | ###
### ----------- ###
# Start a copy of the page from this folder, with nothing saved, and open
# it.
def try_out(root):
    with (
        tempfile.TemporaryDirectory() as state,
        socket.socket() as s,
        tempfile.TemporaryFile("w+") as log,
    ):
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        env = {
            **os.environ,
            "LAB_ROOT": str(root),
            "LAB_STATE": state,
            "LAB_LISTEN": f"127.0.0.1:{port}",
        }
        cli = [sys.executable, "-B", str(root / "app/cli.py")]
        r = subprocess.run([*cli, "jobs"], env=env, capture_output=True, text=True, timeout=60)
        if r.returncode:
            raise ApiError(
                "the new version does not start, so nothing was changed: "
                f"{(r.stderr or r.stdout).strip()[-300:]}"
            )
        p = subprocess.Popen([*cli, "serve"], env=env, stdout=log, stderr=log)
        try:
            for _ in range(60):
                try:
                    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    c.request("GET", "/", headers={"Host": "lab-try-out"})
                    # 403: it answers, but only by its own name
                    if c.getresponse().status in (200, 403):
                        return
                    break
                except OSError:
                    if p.poll() is not None:
                        break
                    time.sleep(0.25)
            log.seek(0)
            raise ApiError(
                "the new version does not answer, so nothing was changed: "
                f"{log.read().strip()[-300:]}"
            )
        finally:
            p.terminate()
            p.wait(20)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | write | ###
### --------- ###
# Puts the new files in place, each one whole.
def write(root, repo, new, differ, gone):
    _news["at"] = 0
    for p in sorted(differ):
        mode, blob = new[p]
        to = root / p
        to.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=to.parent)
        with os.fdopen(fd, "wb") as f:
            f.write(git(repo, "cat-file", "blob", blob))
        os.chmod(tmp, 0o755 if mode == "100755" else 0o644)
        os.replace(tmp, to)
    for p in gone:
        (root / p).unlink(missing_ok=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | staged | ###
### ---------- ###
# A copy of this page with the change made to it.
def staged(ctx, change):
    folder = tempfile.mkdtemp(prefix="lab-")
    copy = pathlib.Path(folder) / "copy"
    shutil.copytree(
        ctx.root, copy, ignore=shutil.ignore_patterns(".git", ".terraform", "facts", "*.bundle")
    )
    change(copy)
    return folder, copy

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | update | ###
### ---------- ###
# Job: updates this page's own code. When parts that run as root changed,
# the Proxmox host does it, with infra-update.
def update(ctx, v):
    repo, folder, kind, keep, new, now, differ, gone = compare(ctx)
    if not differ and not gone:
        raise Stop("This page already runs the newest version")
    roots = sorted(p for p in differ | gone if matches(p, ROOTS))
    by_hand = (
        "This version also changes parts that run as root, and the page may not touch those. "
        "In the Proxmox shell, run: infra-update"
    )
    if roots and ctx.settings.get("code"):
        raise Stop(by_hand)  # the host would install the original, not this other version
    failed = ""
    if roots:
        try:
            failed = trouble(ctx, "update")
        except ApiError as e:
            raise Stop(f"{by_hand}. ({e})") from None
    have = version(repo, folder, keep, now)
    news = (
        git(
            repo,
            "log",
            "-30",
            "--format=%s",
            *([f"{have}..new"] if have else ["-5", "new"]),
            "--",
            folder,
        )
        .decode()
        .splitlines()
    )
    work, copy = staged(ctx, lambda c: write(c, repo, new, differ, gone))
    names = sorted(differ | gone)
    diff = subprocess.run(
        ["git", "diff", "--no-index", "--no-color", "--", *(["old", "new"])],
        cwd=sides(work, ctx.root, copy, names),
        capture_output=True,
        text=True,
    ).stdout

    def check():
        try_out(copy)
        return "a copy of the new version starts and answers"

    before = {p: (ctx.root / p).read_bytes() if (ctx.root / p).is_file() else None for p in names}

    def go():
        if here(ctx.root, keep, kind) != now:
            raise ApiError("the code here changed after the preview. Preview it again")
        write(ctx.root, repo, new, differ, gone)
        return f"{len(names)} file{'s' * (len(names) != 1)}"

    if roots:
        return Plan(
            [
                *news,
                f"Change {len(names)} file{'s' * (len(names) != 1)}, also what runs as root. Your "
                "settings, lists, guides and additions stay",
            ],
            [
                Step("Try the new version on a copy", check),
                Step(BY_HOST, lambda: ctx.remote.run("proxmox", "start update") and None),
            ],
            detail=diff,
            discard=lambda: shutil.rmtree(work, ignore_errors=True),
            warning="Proxmox installs this one, and there is no undo. " + failed,
            after="Proxmox is installing it. In a few minutes this page stops for a moment, and "
            "you sign in again. If Home still offers this version after fifteen minutes, press "
            "Update this page again: it says what went wrong.",
        )
    return Plan(
        [
            *news,
            f"Change {len(names)} file{'s' * (len(names) != 1)}. Your settings, lists, guides "
            "and additions stay",
        ],
        [
            Step("Try the new version on a copy", check),
            Step("Switch to it", go, lambda: put(ctx.root, before)),
        ],
        detail=diff,
        discard=lambda: shutil.rmtree(work, ignore_errors=True),
        warning=(
            ""
            if have
            else "This page's code matches no version on GitHub exactly, so something may have "
            "been changed by hand here. The full plan shows what would be replaced. It "
            "stays in this page's own git history."
        ),
        after="The page restarts and opens again by itself. You may have to sign in. If "
        "something is wrong, run 'Go back to the version before'.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | trouble | ###
### ----------- ###
# How the last update or backup on the Proxmox host went wrong, or "".
def trouble(ctx, what):
    said = ctx.remote.run("proxmox", f"ended {what}").strip()
    if not said or said.endswith("exit 0"):
        return ""
    return f"The last one did not finish, or is still busy. It said: {said[-500:]}"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | back_up | ###
### ----------- ###
# Job: runs the nightly backup now.
def back_up(ctx, v):
    return Plan(
        ["Run the nightly backup of this page and its containers' data now"],
        [Step("Start it", lambda: ctx.remote.run("proxmox", "start backup") and None)],
        warning=trouble(ctx, "backup"),
        after="It takes a few minutes. Backups on Home shows the new time up to ten minutes "
        "later. If it doesn't, open this job again: it says what went wrong.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | sticks | ###
### ---------- ###
# What the emergency stick job can do with the USB sticks in the Proxmox host.
# Every visit to the jobs asks this, so a host that is away means no sticks.
def sticks(ctx):
    try:
        rows = json.loads(ctx.remote.run("proxmox", "sticks", timeout=15))
    except (ApiError, ValueError):
        return []
    return [
        *[("refresh", f"Update {r['title']}") for r in rows if r["ready"]],
        *[(r["id"], f"Erase {r['title']} and build it{' again' * r['ready']}") for r in rows],
    ]

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------- ###
### | emergency_stick | ###
### ------------------- ###
# Job: makes the USB stick that rebuilds everything on a new server.
def emergency_stick(ctx, v):
    title = dict(sticks(ctx)).get(v["stick"])
    if not title:
        raise Stop("That USB stick is not in the server any more")
    fresh = v["stick"] == "refresh"
    return Plan(
        [
            title,
            (
                "Copy what is new in the backup onto it"
                if fresh
                else "Put Proxmox's newest installer on it, and the whole backup, encrypted with the "
                "state passphrase"
            ),
        ],
        [
            Step(
                "Start it",
                lambda: ctx.remote.run(
                    "proxmox", f"start stick {'' if fresh else 'make '}{v['stick']}"
                )
                and None,
            )
        ],
        warning=trouble(ctx, "stick") or ("" if fresh else "Everything on this stick is erased."),
        after="It takes 10 minutes or more, depending on the stick. Leave it in until then. Open "
        "this job again to see if it finished: if not, it says what it is doing.",
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | sides | ###
### --------- ###
# Two small folders with only the files that change, so the diff has nothing
# of yours in it.
def sides(work, old, new, names):
    for side, root in (("old", old), ("new", new)):
        (pathlib.Path(work) / side).mkdir()
        for p in names:
            if (root / p).is_file():
                to = pathlib.Path(work) / side / p
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(root / p, to)
    return work

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | put | ###
### ------- ###
# Puts files back as they were before.
def put(root, before):
    _news["at"] = 0
    for p, data in before.items():
        if data is None:
            (root / p).unlink(missing_ok=True)
        else:
            (root / p).parent.mkdir(parents=True, exist_ok=True)
            mode = 0o755 if data.startswith(b"#!") else 0o644
            (root / p).write_bytes(data)
            os.chmod(root / p, mode)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | go_back | ###
### ----------- ###
# Job: undoes the last update of this page.
def go_back(ctx, v):
    last = git(ctx.root, "log", "-1", "--format=%H", f"--grep=^{TITLE}$").decode().strip()
    if not last:
        raise Stop("This page has not updated itself yet")
    keep = local(ctx.root)
    names = [
        p
        for p in git(ctx.root, "diff", "--name-only", "-z", f"{last}~1", last)
        .decode()
        .split("\0")[:-1]
        if not matches(p, keep)
    ]
    listed = set(
        git(ctx.root, "ls-tree", "-r", "--name-only", "-z", f"{last}~1").decode().split("\0")
    )
    before = {p: git(ctx.root, "show", f"{last}~1:{p}") if p in listed else None for p in names}
    if all(
        ((ctx.root / p).read_bytes() if (ctx.root / p).is_file() else None) == data
        for p, data in before.items()
    ):
        raise Stop("This page already went back from its last update")
    work, copy = staged(ctx, lambda c: put(c, before))
    current = {p: (ctx.root / p).read_bytes() if (ctx.root / p).is_file() else None for p in names}
    when = git(ctx.root, "log", "-1", "--format=%cs", last).decode().strip()
    return Plan(
        [
            f"Put back the code from before the update of {when}: {len(names)} "
            f"file{'s' * (len(names) != 1)}",
            "Your settings, lists, guides and additions stay",
        ],
        [
            Step("Try it on a copy", lambda: try_out(copy)),
            Step("Switch to it", lambda: put(ctx.root, before), lambda: put(ctx.root, current)),
        ],
        discard=lambda: shutil.rmtree(work, ignore_errors=True),
        after="The page restarts and opens again by itself. You may have to sign in.",
    )

JOBS = [
    Job(
        "update-page",
        TITLE,
        "This page",
        "Gets the newest code, tries it on a copy, then switches.",
        update,
    ),
    Job(
        "go-back",
        "Go back to the version before",
        "This page",
        "Undoes this page's last update.",
        go_back,
    ),
    Job(
        "back-up",
        "Back up now",
        "This page",
        "Runs the nightly backup right away.",
        back_up,
    ),
    Job(
        "emergency-stick",
        "Build the emergency stick",
        "This page",
        "Installs Proxmox and brings everything back on a new server. Plug a USB stick into the "
        "Proxmox host first.",
        emergency_stick,
        (Field("stick", "USB stick", kind="select", choices=sticks),),
    ),
]
