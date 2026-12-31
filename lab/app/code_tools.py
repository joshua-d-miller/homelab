# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   code_tools.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Changes settings through OpenTofu: edits a list, plans, checks
#              that the plan does only what was asked, and applies it.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import json, os, pathlib, re, subprocess, tempfile

from clients import ApiError, proxmox_way
from jobkit import Stop

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Code | ###
### -------- ###
# The files OpenTofu reads, and OpenTofu itself. Every change goes through
# plan(), which stops when OpenTofu wants to do anything that was not asked
# for.
class Code:
    Error = ApiError

    def __init__(self, root, state, settings, secrets):
        self.root, self.state, self.settings, self.secrets = (
            pathlib.Path(root),
            pathlib.Path(state),
            settings,
            secrets,
        )

    def env(self, part):
        s = self.secrets
        proxmox, ca = proxmox_way(self.settings) if part == "proxmox" else ("", None)
        login = {
            "opnsense": {
                "OPNSENSE_URI": self.settings["urls"]["opnsense"],
                "OPNSENSE_API_KEY": s.get("opnsense_jobs_key", ""),
                "OPNSENSE_API_SECRET": s.get("opnsense_jobs_secret", ""),
            },
            "proxmox": {
                "PROXMOX_VE_ENDPOINT": proxmox,
                "PROXMOX_VE_API_TOKEN": s.get("proxmox_build_token", ""),
            },
            "tailscale": {
                "TAILSCALE_OAUTH_CLIENT_ID": s.get("tailscale_client_id", ""),
                "TAILSCALE_OAUTH_CLIENT_SECRET": s.get("tailscale_client_secret", ""),
            },
        }
        if not s.get("state_passphrase") or not all(login[part].values()):
            raise ApiError(f"the {part} login for changes is not set up yet: run 'lab setup'")
        return {
            **os.environ,
            **login[part],
            "TF_VAR_state_passphrase": s["state_passphrase"],
            "TF_IN_AUTOMATION": "1",
            **({"SSL_CERT_FILE": ca} if ca else {}),
        }

    def tofu(self, part, *args, ok=(0,), timeout=900, stdin=None, folder=None):
        r = subprocess.run(
            ["tofu", f"-chdir={folder or self.root / part}", *args],
            env=self.env(part),
            input=stdin,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        if r.returncode not in ok:
            if part == "opnsense" and "status code 403" in r.stderr:
                raise ApiError(
                    "OPNsense refused access. Give the lab-jobs user these privileges: "
                    "'Firewall: Rules' ('Firewall: Rules [new]' before 26.7), 'Firewall: Alias: Edit', "
                    "'Interfaces: VLAN', 'Firewall: NAT: Source NAT' and 'Destination NAT', and "
                    "the others listed in the README"
                )
            lines = [l.strip("│╷╵ ") for l in r.stderr.splitlines()]
            raise ApiError("OpenTofu stopped: " + " ".join(l for l in lines if l)[:900])
        return r

    def read(self, file):
        text = (self.root / file).read_text()
        return json.loads(text) if file.endswith(".json") else text

    # A file that may not be there yet. None then.
    def maybe(self, file):
        return self.read(file) if (self.root / file).exists() else None

    # {name: text} of all files in a folder, with those in its own folders.
    def under(self, folder):
        top = self.root / folder
        return {
            # As bytes: read_text() would turn Windows line endings into others.
            str(p.relative_to(top)): p.read_bytes().decode()
            for p in sorted(top.rglob("*"))
            if p.is_file()
        }

    # None deletes the file.
    def write(self, file, data):
        path = self.root / file
        if data is None:
            return path.unlink(missing_ok=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
            f.write(
                json.dumps(data, indent=2, sort_keys=True) + "\n"
                if file.endswith(".json")
                else data
            )
        os.chmod(f.name, 0o644)
        os.replace(f.name, path)

    # Plan with the edited files, then put them back. expect: {address:
    # action}; None accepts anything. only: look at this address and nothing else.
    # deletes: it may delete what is in settings.tf. The caller shows that then.
    def plan(self, part, edits=None, expect=None, only=None, deletes=False):
        edits = edits or {}
        before = {f: self.maybe(f) for f in edits}
        (self.state / "plans").mkdir(mode=0o700, exist_ok=True)
        fd, file = tempfile.mkstemp(dir=self.state / "plans", suffix=".tfplan")
        os.close(fd)
        try:
            for f, data in edits.items():
                self.write(f, data)
            target = [f"-target={only}"] if only else []
            self.tofu(part, "plan", "-input=false", "-no-color", f"-out={file}", *target)
            shown = json.loads(self.tofu(part, "show", "-json", file).stdout)
            text = self.tofu(part, "show", "-no-color", file).stdout
        except BaseException:
            os.unlink(file)
            raise
        finally:
            for f, data in before.items():
                self.write(f, data)
        changes = {
            c["address"]: "+".join(c["change"]["actions"])
            for c in shown.get("resource_changes", [])
            if c["change"]["actions"] not in (["no-op"], ["read"])
        }
        plan = Plan(self, part, file, edits, before, changes, text.strip())
        # how each thing is right now
        plan.found = {
            c["address"]: c["change"]["before"] for c in shown.get("resource_changes", [])
        }
        # and how it will be
        plan.after = {
            c["address"]: c["change"].get("after") for c in shown.get("resource_changes", [])
        }
        plan.deletes = deletes
        # What is in settings.tf has no key in brackets. prevent_destroy there
        # does nothing once the whole block is gone from the file.
        gone = [a for a, x in changes.items() if "delete" in x and "[" not in a]
        if gone and not deletes:
            plan.discard()
            raise ApiError(
                f"this would delete {', '.join(gone)}, which was made by hand. Put it back in "
                f"{part}/settings.tf, or delete it in the system itself and copy the settings again"
            )
        if expect is not None and changes != expect:
            plan.discard()
            extra = [f"{v} {k}" for k, v in changes.items() if expect.get(k) != v]
            raise ApiError(
                "this would also change something you didn't ask for ("
                + ", ".join(extra)
                + "). Something was probably "
                "changed outside the code. Run 'Match OPNsense to the code' first"
                if extra
                else "OpenTofu sees nothing to change, so this may already be done"
            )
        return plan

    # Tells the state which Proxmox host each container is on, by number. It
    # only passes through memory, and is encrypted again when it is saved.
    def move(self, hosts):
        state = json.loads(self.tofu("proxmox", "state", "pull").stdout or "{}")
        for r in state.get("resources", []):
            for i in r["instances"]:
                a = i["attributes"]
                if "node_name" in a:
                    a["node_name"] = hosts.get(int(a["id"]), a["node_name"])
        if state:
            state["serial"] += 1
            self.tofu("proxmox", "state", "push", "-", stdin=json.dumps(state))

    # {the other system's ID: our key} for everything of one kind.
    def ids(self, part, kind):
        shown = json.loads(self.tofu(part, "show", "-json").stdout)
        rows = shown.get("values", {}).get("root_module", {}).get("resources", [])
        return {r["values"]["id"]: r["index"] for r in rows if r["type"] == kind}

    # {kind: {the other system's ID: its name in settings.tf}}.
    def named(self, part):
        shown, out = json.loads(self.tofu(part, "show", "-json").stdout), {}
        for r in shown.get("values", {}).get("root_module", {}).get("resources", []):
            if "index" in r:
                out.setdefault("listed", set()).add(r["values"].get("id"))
            else:
                out.setdefault(r["type"], {})[r["values"]["id"]] = r["name"]
        return out

    # The code OpenTofu writes for things that exist. It works in an empty
    # folder, so it also writes what the state already has.
    def written(self, part, imports):
        with tempfile.TemporaryDirectory(dir=self.state) as d:
            folder, real = pathlib.Path(d), self.root / part
            versions = (real / "versions.tf").read_text()
            (folder / "versions.tf").write_text(
                re.sub(r'(?ms)^  backend "local" \{.*?^  \}\n', "", versions)
            )
            (folder / "imports.tf").write_text(imports)
            (folder / ".terraform").mkdir()
            (folder / ".terraform/providers").symlink_to(real / ".terraform/providers")
            (folder / ".terraform.lock.hcl").write_bytes(
                (real / ".terraform.lock.hcl").read_bytes()
            )
            made = folder / "made.tf"
            look = ("plan", "-input=false", "-no-color")
            try:
                self.tofu(part, *look, f"-generate-config-out={made}", folder=folder)
            except ApiError:
                # It writes an empty port as "", and then refuses it. Without it, it means the same.
                text = made.read_text() if made.exists() else ""
                less = re.sub(r'(?m)^ *port *= ""\n', "", text)
                if less == text:
                    raise
                made.write_text(less)
                self.tofu(part, *look, folder=folder)
            return made.read_text()

    def neat(self, part, text):
        return self.tofu(part, "fmt", "-no-color", "-", stdin=text).stdout

    def differs(self, part):
        return (
            self.tofu(
                part,
                "plan",
                "-input=false",
                "-no-color",
                "-lock=false",
                "-detailed-exitcode",
                ok=(0, 2),
            ).returncode
            == 2
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Plan | ###
### -------- ###
# A change that was checked and is ready to apply. It can be undone, or
# discarded unused.
class Plan:
    def __init__(self, code, part, file, edits, before, changes, text):
        self.code, self.part, self.file, self.edits, self.before, self.changes, self.text = (
            code,
            part,
            file,
            edits,
            before,
            changes,
            text,
        )

    def apply(self):
        if any(self.code.maybe(f) != data for f, data in self.before.items()):
            raise ApiError("the code was edited after the preview. Preview it again")
        # a saved plan still reads these files when it is applied
        for f, data in self.edits.items():
            self.code.write(f, data)
        try:
            self.code.tofu(self.part, "apply", "-input=false", "-no-color", self.file)
        except BaseException:
            for f, data in self.before.items():
                self.code.write(f, data)
            raise
        self.discard()
        return ", ".join(f"{v} {k}" for k, v in self.changes.items())

    # Apply the lists as they were. Covers a failed apply too, which may
    # have done part of the work.
    def undo(self):
        plan = self.code.plan(self.part, self.before, deletes=self.deletes)
        if set(plan.changes) - set(self.changes):
            plan.discard()
            raise ApiError("undoing would change more than this job did, so nothing was undone")
        plan.apply()

    def discard(self):
        pathlib.Path(self.file).unlink(missing_ok=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------------- ###
### | reservation | ###
### --------------- ###
# The change that reserves an address, once it is sure nobody has it. host: a
# DNS name for it.
def reservation(ctx, net, mac, ip, name, subnet, host=""):
    # one made by hand stays as it is, and only gets the name
    held = host and any((r["mac"], r["address"]) == (mac, ip) for r in net["reservations"])
    taken = (
        [] if held else [r for r in net["reservations"] if r["address"] == ip or r["mac"] == mac]
    )
    if taken:
        raise Stop(
            f"{taken[0]['address']} is already reserved for {taken[0]['name'] or taken[0]['mac']}"
        )
    rows = {
        **ctx.code.read("opnsense/reservations.json"),
        mac: {
            "address": ip,
            "name": name,
            **({} if held else {"subnet": subnet}),
            **({"host": host} if host else {}),
        },
    }
    if held and mac in ctx.code.read("opnsense/reservations.json"):
        raise Stop(f"{name} already has {ip} in the code. Run 'Match OPNsense to the code'")
    expect = {} if held else {f'opnsense_kea_dhcpv4_reservation.device["{mac}"]': "create"}
    if host:
        expect[f'opnsense_unbound_host_override.device["{host}"]'] = "create"
    return ctx.code.plan("opnsense", {"opnsense/reservations.json": rows}, expect)
