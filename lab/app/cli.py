# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   cli.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   The command line for everything the page does.
#
#   Runs as:   the lab user, in the infra container (bin/lab takes care of
#              that). Only "lab setup" needs root, to write the logins.
#
#   Usage:     lab <command>. "lab help" lists them (see USAGE below).
#
#   Returns:   0 on success. Non-zero if a check fails or a job stops.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import getpass, io, json, os, pathlib, shutil, subprocess, sys, tarfile, time

import addons, containers, jobs, modules, speed, updates
from clients import ApiError, OPNsense
from lab import Busy, Lab, ROOT, SECRETS, load

USAGE = """\
  lab setup                 add or change logins (asks, hidden)
  lab check                 read every system and run the checks now
  lab jobs                  list the jobs
  lab job <name> [a=b ...]  run a job from here: it shows the plan and asks first
  lab import-blocklists     bring OPNsense's current blocklist policies into the code (once)
  lab opnsense <command>    any OpenTofu command, such as: lab opnsense plan
  lab proxmox <command>     the same for containers
  lab tailscale <command>   the same for Tailscale's access rules
  lab speed                 test the internet connection now
  lab updates               look for updates everywhere now
  lab firewall-copy         OPNsense's settings and version, for infra-backup. Full of keys:
                            never send it to a screen"""

LOGINS = [
    ("page_password", "Password for the page (12 or more characters)", 12),
    ("state_passphrase", "State passphrase, from your password manager (16 or more)", 16),
    ("opnsense_view_key", "OPNsense view user: key", 20),
    ("opnsense_view_secret", "OPNsense view user: secret", 20),
    ("opnsense_jobs_key", "OPNsense jobs user: key", 20),
    ("opnsense_jobs_secret", "OPNsense jobs user: secret", 20),
    ("omada_id", "Omada viewer app: Omada ID", 16),
    ("omada_client_id", "Omada viewer app: client ID", 16),
    ("omada_client_secret", "Omada viewer app: client secret", 16),
    ("omada_jobs_client_id", "Omada jobs app: client ID", 16),
    ("omada_jobs_client_secret", "Omada jobs app: client secret", 16),
    ("npm_email", "Nginx Proxy Manager lab user: email", 5),
    ("npm_password", "Nginx Proxy Manager lab user: password", 8),
    ("ha_token", "Home Assistant long-lived token", 40),
    ("ha_backup_key", "Home Assistant backup encryption key, from its emergency kit", 20),
    ("crafty_token", "Crafty API key, to show worlds and players", 20),
    ("tailscale_client_id", "Tailscale OAuth client: ID", 8),
    ("tailscale_client_secret", "Tailscale OAuth client: secret", 20),
    ("proxmox_view_token", "Proxmox view token", 20),
    ("proxmox_build_token", "Proxmox build token", 20),
    *addons.every("LOGINS"),
]

PARTS = ("opnsense", "proxmox", "tailscale")
settings = lambda: load(ROOT / "config/settings.json", {})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | write_secrets | ###
### ----------------- ###
# Saves the logins, readable by root and the lab user only. Written next to
# the old file first, so it is never half there.
def write_secrets(data):
    tmp = SECRETS.with_name(".secrets.new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)
    os.chmod(tmp, 0o640)
    if os.geteuid() == 0 and "LAB_SECRETS" not in os.environ:
        shutil.chown(tmp, "root", "lab")
    os.replace(tmp, SECRETS)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | setup | ###
### --------- ###
# lab setup: asks for each login without showing it, or takes some from the
# installer. Only new values are changed.
def setup(args):
    from people import hash_password

    data = load(SECRETS, {})
    if args == ["--ready"]:
        return ready(data)
    if args == ["--stdin"]:  # the installer hands over the Proxmox tokens it made
        given = json.load(sys.stdin)
        if set(given) - {name for name, _, _ in LOGINS}:
            sys.exit("unknown login name")
        write_secrets({**data, **given})
        return
    print(
        "Nothing you type or paste is shown. Press Enter to skip one or keep what is there. You "
        "can run this again any time.\n"
    )
    for name, label, least in [x for x in LOGINS if modules.asks(settings(), x[0])]:
        while True:
            v = getpass.getpass(f"{label} [{'set' if data.get(name) else 'not set'}]: ").strip()
            if not v:
                break
            if len(v) < least:
                print(f"  Too short: expected {least} characters or more.")
                continue
            if (
                name == "state_passphrase"
                and data.get(name)
                and v != data[name]
                and any(
                    pathlib.Path(os.environ.get("LAB_STATE", "/var/lib/lab"), "state").glob(
                        "*.tfstate"
                    )
                )
            ):
                print(
                    "  Not changed: the saved state can only be read with the passphrase it has "
                    "now."
                )
                break
            if (
                name in ("page_password", "state_passphrase")
                and getpass.getpass("  Again, to check: ").strip() != v
            ):
                print("  They don't match.")
                continue
            data[name] = hash_password(v) if name == "page_password" else v
            write_secrets(data)
            break
    ready(data)
    print("\nReady. Now run: lab check")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | ready | ###
### --------- ###
# Download the parts OpenTofu needs. Safe to run again; an update can bring
# new ones.
def ready(data):
    if data.get("state_passphrase"):
        print("Getting OpenTofu ready...")
        for part in [p for p in PARTS if modules.on(settings(), p)]:
            as_lab = (
                ["runuser", "-u", "lab", "--"]
                if os.geteuid() == 0 and "LAB_ROOT" not in os.environ
                else []
            )
            r = subprocess.run(
                [*as_lab, "tofu", f"-chdir={ROOT / part}", "init", "-input=false", "-no-color"],
                text=True,
                capture_output=True,
                env={**os.environ, "TF_VAR_state_passphrase": data["state_passphrase"]},
            )
            if r.returncode:
                sys.exit(
                    f"OpenTofu could not get ready for {part}. Run 'lab setup' again to retry.\n"
                    f"{r.stderr.strip()[-800:]}"
                )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | check | ###
### --------- ###
# lab check: reads every system, runs the checks and prints the result.
def check(lab, title="Check run by hand", tell=False, wait=60):
    with lab.lock(wait=wait):
        status = lab.refresh(title, tell=tell)
    mark = {"pass": "PASS", "fail": "FAIL", "unknown": "????"}
    for r in status["results"]:
        print(f"{mark[r['outcome']]}  {r['name']}: {r['detail']}")
    return 0 if all(r["outcome"] == "pass" for r in status["results"]) else 1

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | run_job | ###
### ----------- ###
# lab job: shows the plan of one job, asks, and runs it.
def run_job(lab, name, pairs):
    job = lab.jobs().get(name)
    if not job:
        sys.exit("There is no such job. See: lab jobs")
    given = dict(p.split("=", 1) for p in pairs if "=" in p)
    ctx = lab.context()
    for f in job.fields:
        if f.name in given:
            continue
        if f.kind == "textarea":
            sys.exit("This one needs the page, or edit the file and run the matching job")
        if f.choices:
            print(
                f"{f.label}: " + ", ".join(f"{v} ({t})" if v != t else v for v, t in f.choices(ctx))
            )
        ask = getpass.getpass if f.kind == "password" else input
        default = f.default(ctx) if callable(f.default) else f.default
        given[f.name] = (
            ask(
                f"{f.label}"
                + (f" ({f.hint})" if f.hint else "")
                + (f" [{default}]" if default else "")
                + ": "
            ).strip()
            or default
        )
    key, plan = lab.preview(name, given)
    print(
        "\nThis will:\n"
        + "\n".join(f"  - {l}" for l in plan.lines)
        + (f"\n\nNote: {plan.warning}" if plan.warning else "")
    )
    if input("\nApply? Type yes: ").strip() != "yes":
        lab.drop(key)
        print("Nothing changed.")
        return 0
    run = follow(lab, lab.start(key))
    if run["state"] == "failed":
        if run["can_undo"] and input("Undo what it did? Type yes: ").strip() == "yes":
            lab.undo(run["id"])
            run = follow(lab, run["id"])
        if run["state"] != "undone":
            lab.dismiss(run["id"])
            print("Check by hand what it left behind.")
        return 1
    print("\nDone. " + run["after"])
    return 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | follow | ###
### ---------- ###
# Prints the steps of a run as they happen, until it ends.
def follow(lab, run_id):
    shown = {}
    while True:
        run = lab.run(run_id)
        for i, s in enumerate(run["steps"]):
            if shown.get(i) != s["state"] and s["state"] != "waiting":
                print(f"  {s['label']}: {s['state']}" + (f" ({s['note']})" if s["note"] else ""))
                shown[i] = s["state"]
        if run.get("ask") and run_id in lab.answers:
            print(f"  {run['ask']}")
            (
                lab.keep
                if input("  Does everything still work? Type yes to keep it: ").strip() == "yes"
                else lab.revert
            )(run_id)
        if run["state"] not in ("running", "undoing"):
            if run["error"] and run["state"] == "failed":
                print(f"\nStopped: {run['error']}")
            # The run is saved as finished just before its lock is let go.
            with lab.lock(wait=600):
                return lab.run(run_id)
        time.sleep(0.5)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------------- ###
### | import_blocklists | ###
### --------------------- ###
# lab import-blocklists: writes OPNsense's blocklist policies into the code,
# so OpenTofu can take them over. Once is enough.
def import_blocklists(lab):
    ctx = lab.context()
    if ctx.code.read("opnsense/blocklists.json"):
        sys.exit("The blocklists are already in the code (opnsense/blocklists.json)")
    api, out = ctx.opnsense, {}
    picked = lambda v: (
        sorted(
            k
            for k, o in v.items()
            if isinstance(o, dict) and o.get("selected") in (1, "1", True) and k
        )
        if isinstance(v, dict)
        else sorted(x for x in str(v or "").replace("\n", ",").split(",") if x)
    )
    for row in api.call("unbound/settings/search_dnsbl", {"current": 1, "rowCount": 1000})["rows"]:
        b = api.call(f"unbound/settings/get_dnsbl/{row['uuid']}")["blocklist"]
        out[row["uuid"]] = {
            "description": b["description"],
            "enabled": b["enabled"] == "1",
            "type": picked(b["type"]),
            "lists": picked(b["lists"]),
            "blocklists": picked(b["blocklists"]),
            "allowlists": picked(b["allowlists"]),
            "wildcards": picked(b["wildcards"]),
            "source_nets": picked(b["source_nets"]),
            "address": b["address"],
            "nxdomain": b["nxdomain"] == "1",
            "cache_ttl": int(b["cache_ttl"] or 0),
        }
    if not out:
        sys.exit("OPNsense has no blocklist policies")
    with lab.lock(wait=60):
        plan = ctx.code.plan("opnsense", {"opnsense/blocklists.json": out}, {})
        plan.apply()
        lab.commit(
            "Bring the blocklists into the code", [p["description"] or u for u, p in out.items()]
        )
    print(
        f"{len(out)} blocklist policies are now in opnsense/blocklists.json. Nothing in OPNsense "
        "changed."
    )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------- ###
### | firewall_copy | ###
### ----------------- ###
# lab firewall-copy: OPNsense's settings and version as a tar file for
# infra-backup. Full of keys, so it refuses to print to a screen.
def firewall_copy(lab):
    if sys.stdout.isatty():
        sys.exit("This is full of keys. infra-backup encrypts it")
    try:
        version = updates.firmware(lab.context(), look=False)["product"]["product_version"]
    except (ApiError, KeyError):
        version = ""  # the settings matter more; without it a rebuild uses the newest OPNsense
    with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as tar:
        for name, data in (
            ("config.xml", OPNsense(lab.settings, lab.secrets, "view").config_xml()),
            ("version", version.encode()),
        ):
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), 0o600, int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return 0

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | main | ###
### -------- ###
# Runs the command that was typed. Returns the exit code.
def main(argv):
    if not argv or argv[0] in ("help", "-h", "--help"):
        print(USAGE)
        return 0
    command, args = argv[0], argv[1:]
    if command == "setup":
        return setup(args)
    if command == "serve":
        import server

        return server.main()
    lab = Lab()
    if command == "check":
        return check(lab)
    if command == "nightly":
        if modules.on(lab.settings, "speed"):
            speed.measure(lab.state)
        check(lab, "Nightly check", tell=True, wait=3600)
        updates.look(lab.context())
        return 0  # a failed check is news for the page and phone, not a broken service
    if command == "speed":
        r = speed.measure(lab.state)
        print(r.get("error") or f"{r['down']} Mbps down, {r['up']} Mbps up, {r['ping']} ms")
        return 0
    if command == "updates":
        updates.look(lab.context())
        for r in updates.read(lab.state)["rows"]:
            print(
                f"{r['name']:20} {r['version'] or '-':16} "
                + (
                    r["error"]
                    or (f"new: {r['latest']} " if r["latest"] else "")
                    + (
                        f"{r['waiting']} waiting"
                        if r["waiting"]
                        else "" if r.get("unknown") else "up to date"
                    )
                    + (" the app's own version can't be read" if r.get("unknown") else "")
                )
            )
        return 0
    if command == "half-built":  # only for rebuild/everything.sh
        print(lab.half_built(clear=args == ["clear"]))
        return 0
    if command == "belongs" and len(args) > 1:  # only for rebuild/everything.sh: host, numbers
        with lab.lock(wait=1800):
            containers.follow(lab.context(), {int(i): args[0] for i in args[1:]})
            lab.commit(f"Build what was lost on {args[0]}")
        return 0
    if command == "firewall-copy":
        return firewall_copy(lab)
    if command == "jobs":
        for j in lab.jobs().values():
            print(f"{j.id:18} {j.title}: {j.about}")
        return "; ".join(addons.problems.values()) or 0
    if command == "job" and args:
        lab.patience = 1800  # a restore must not skip a job because the nightly check runs
        return run_job(lab, args[0], args[1:])
    if command == "import-blocklists":
        return import_blocklists(lab)
    if command in PARTS and args:
        os.execvpe(
            "tofu", ["tofu", f"-chdir={ROOT / command}", *args], lab.context().code.env(command)
        )
    print(USAGE)
    return 1

if __name__ == "__main__":
    os.umask(0o027)
    try:
        sys.exit(main(sys.argv[1:]))
    except (ApiError, jobs.Stop, Busy) as x:
        sys.exit(str(x))
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped. If a job was partway, the page shows it.")
