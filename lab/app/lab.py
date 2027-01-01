# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   lab.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   The lab itself: collects facts, runs the checks, runs jobs and
#              keeps the git history.
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import contextlib, datetime, fcntl, json, os, pathlib, secrets as random, subprocess
import threading, time

import byhand, collect, firewall, jobs, lists, modules, people, push, roadmap, rules, speed, tailnet
import updates, watch, wifi
from clients import ApiError, HomeAssistant

ROOT = pathlib.Path(os.environ.get("LAB_ROOT") or pathlib.Path(__file__).resolve().parent.parent)
STATE = pathlib.Path(os.environ.get("LAB_STATE") or "/var/lib/lab")
SECRETS = pathlib.Path(os.environ.get("LAB_SECRETS") or "/etc/lab/secrets.json")
SOURCES = {
    "opnsense": "OPNsense",
    "omada": "Omada",
    "proxmox": "Proxmox",
    "npm": "Nginx Proxy Manager",
    "home_assistant": "Home Assistant",
    "tailscale": "Tailscale",
}
now = lambda: int(time.time())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Busy | ###
### -------- ###
# Something else is running.
class Busy(Exception):
    pass

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | load | ###
### -------- ###
# Reads a JSON file, or returns `default` when there is none.
def load(path, default):
    try:
        return json.loads(pathlib.Path(path).read_text())
    except FileNotFoundError:
        return default

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | save | ###
### -------- ###
# Writes JSON whole, so nobody ever reads half a file.
def save(path, data):
    path = pathlib.Path(path)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | Lab | ###
### ------- ###
# Everything the page and the command line share. Only one job or check runs
# at a time, also across programs.
class Lab:
    def __init__(self, poll=5):
        self.root, self.state, self.poll = ROOT, STATE, poll
        self.plans, self.undos, self.previews, self.checking, self.answers = {}, {}, {}, False, {}
        self.notes, self.wrong = threading.Lock(), set()
        self.patience = 5  # seconds a job waits for what is running. The page needs its answer soon
        for folder in (STATE / "runs", ROOT / "facts"):
            folder.mkdir(exist_ok=True)

    settings = property(lambda self: load(ROOT / "config/settings.json", {}))
    secrets = property(lambda self: load(SECRETS, {}))

    # ---- one thing at a time
    @contextlib.contextmanager
    def lock(self, wait=0):
        with open(STATE / "lock", "w") as f:
            end = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= end:
                        raise Busy(
                            "Something else is running. Try again when it finishes"
                        ) from None
                    time.sleep(1)
            yield

    # ---- facts and checks
    def facts(self):
        settings = self.settings
        return {
            k: load(ROOT / f"facts/{k}.json", None) if modules.on(settings, k) else None
            for k in SOURCES
        }

    def status(self):
        return load(STATE / "status.json", {"at": 0, "sources": {}, "results": []})

    # Read every system, run the checks, commit what changed. Call with
    # the lock held.
    def refresh(self, title="Nightly check", tell=False, body=()):
        old_facts, status, facts, changed = self.facts(), self.status(), {}, []
        for key, read in collect.sources(self.settings, self.secrets).items():
            try:
                facts[key] = json.loads(json.dumps(read()))
                status["sources"][key] = {"at": now(), "error": ""}
                if old_facts[key] is not None:
                    changed += [
                        f"{SOURCES[key]}: {d}"
                        for d in collect.differences(old_facts[key], facts[key])
                    ]
                save(ROOT / f"facts/{key}.json", facts[key])
            except Exception as e:
                facts[key] = None  # old facts stay in git, but no check may pass on them
                error = (
                    str(e)
                    if isinstance(e, ApiError)
                    else f"its answer was not as expected ({type(e).__name__}: {e})"
                )
                status["sources"][key] = {
                    "at": status["sources"].get(key, {}).get("at", 0),
                    "error": error,
                }
        self.remember_rules()
        self.byhand = []
        mine = (
            [("tailscale", "Tailscale matches the code", self.check_tailscale)]
            if self.code("tailscale/policy.hujson").strip()
            else []
        )
        if self.code(wifi.FILE):
            mine.append(("wifi-code", "Wi-Fi matches the code", self.check_wifi))
        status["results"] = rules.run(
            facts,
            self.settings,
            [
                ("code", "OPNsense and Proxmox match the code", self.check_code),
                *mine,
                ("hours", "Hour-long unblocks end on time", self.check_hours),
                *watch.checks(self.secrets),
            ],
        )
        for r in status["results"]:
            for key in SOURCES:
                if r["outcome"] == "unknown" and r["detail"] == f"{key} was not read":
                    r["detail"] = (
                        f"{SOURCES[key]}: "
                        f"{status['sources'].get(key, {}).get('error') or 'its module is off'}"
                    )
        status["byhand"] = self.byhand
        status["at"] = now()
        if tell:
            status["told"] = self.tell(status)
        save(STATE / "status.json", status)
        self.commit(title, [*body, *changed])
        return status

    # Run only the checks of watch.py again. A new problem counts once it is
    # there twice in a row, so a restart is no alarm.
    def look_again(self):
        found = rules.run(self.facts(), self.settings, watch.checks(self.secrets), watch.IDS)
        wrong = {r["id"] for r in found if r["outcome"] != "pass"}
        sure, self.wrong = {r["id"] for r in found} - (wrong - self.wrong), wrong
        with self.lock():
            status = self.status()
            if not status["at"]:
                return  # the first full check has not run yet
            new = {r["id"]: r for r in found if r["id"] in sure}
            status["results"] = [new.pop(r["id"], r) for r in status["results"]] + [*new.values()]
            status["told"] = self.tell(status, watch.IDS)
            save(STATE / "status.json", status)

    # What was changed by hand stays in the status, so the page can ask about each.
    def check_code(self, facts, settings):
        ctx = self.context()
        try:
            self.byhand, unread = byhand.look(ctx, facts)
        except ApiError as e:
            raise rules.Unknown(str(e)) from None
        if self.byhand:
            raise rules.Broken("; ".join(f"{x['text']} ({x['how']})" for x in self.byhand))
        if unread:
            raise rules.Unknown("; ".join(unread))
        more = [
            n
            for n, f in (
                ("firewall rules", firewall.FILE),
                ("firewall lists", lists.FILE),
                ("OPNsense's settings", "opnsense/settings.tf"),
                ("Proxmox's settings", "proxmox/settings.tf"),
            )
            if self.code(f)
        ]
        return ", ".join(["names", "reservations", "blocklists", *more]) + " match git"

    def check_tailscale(self, facts, settings):
        if not tailnet.same(
            "\n".join(rules.fact(facts, "tailscale", "policy")),
            self.code("tailscale/policy.hujson"),
        ):
            raise rules.Broken(
                "someone changed the rules outside the code. 'Match Tailscale to the code' "
                "shows what"
            )
        return "the policy file matches git"

    def check_wifi(self, facts, settings):
        code, now = self.code(wifi.FILE), {
            n["name"]: n for n in rules.fact(facts, "omada", "networks")
        }
        wrong = sorted(
            n
            for n in code.keys() | now.keys()
            if n not in code or n not in now or any(now[n].get(k) != v for k, v in code[n].items())
        )
        if wrong:
            raise rules.Broken(
                f"changed outside the code: {', '.join(wrong)}. The Wi-Fi page lets you keep it "
                "or put it back"
            )
        return f"{len(code)} networks match git"

    def code(self, file):
        try:
            return jobs.Code(ROOT, STATE, self.settings, self.secrets).read(file)
        except FileNotFoundError:
            return ""

    # OPNsense numbers a rule itself when it is made, so keep which
    # number is which of ours.
    def remember_rules(self):
        if self.code(firewall.FILE):
            try:
                save(
                    STATE / "rule-ids.json",
                    jobs.Code(ROOT, STATE, self.settings, self.secrets).ids(
                        "opnsense", firewall.KIND
                    ),
                )
            except ApiError as e:
                print(f"rule numbers not read: {e}", flush=True)

    # ---- pages that are read from the facts and the code
    def firewall_view(self):
        facts = self.facts()
        if not facts["opnsense"]:
            return {"networks": [], "aliases": [], "gone": [], "taken_over": False}
        return {
            **firewall.view(
                facts, self.code(firewall.FILE) or {}, load(STATE / "rule-ids.json", {})
            ),
            **lists.view(facts, self.code(lists.FILE) or {}),
        }

    def wifi_view(self):
        return wifi.view(
            self.facts(), self.code(wifi.FILE) or {}, bool(self.secrets.get("omada_jobs_client_id"))
        )

    def tailscale_view(self):
        facts = self.facts()["tailscale"]
        return {
            **(
                tailnet.view("\n".join(facts["policy"]), self.code(tailnet.FILE))
                if facts
                else {"rules": []}
            ),
            "ready": bool(self.secrets.get("tailscale_client_id")),
            "problem": self.status()["sources"].get("tailscale", {}).get("error", ""),
        }

    def plans_list(self):
        return load(ROOT / roadmap.FILE, [])

    def plans_view(self):
        return roadmap.look(self.plans_list(), self.facts(), self.settings, jobs.KNOWN)

    def change_plan(self, body):
        with self.notes:  # not the job lock: a plan can be written down while a job runs
            plans, what = roadmap.change(self.plans_list(), body)
            save(ROOT / roadmap.FILE, plans)
            try:
                with self.lock():
                    self.git("add", "--", roadmap.FILE)
                    if self.git("status", "--porcelain", "--", roadmap.FILE).strip():
                        self.git("commit", "-q", "-m", what, "--", roadmap.FILE)
            except Busy:
                pass  # a job is running; its commit takes this along
        return self.plans_view()

    def measure_later(self):
        threading.Thread(target=speed.measure, args=(STATE,), daemon=True).start()

    def look_later(self):
        threading.Thread(target=updates.look, args=(self.context(),), daemon=True).start()

    def check_hours(self, facts, settings):
        late = [
            d
            for d, a in load(ROOT / "opnsense/allowed.json", {}).items()
            if a["until"] and a["until"] < now() - 900
        ]
        if late:
            raise rules.Broken("still allowed after the hour ended: " + ", ".join(late))
        return "none are overdue"

    # Send a phone alert when the set of problems is different from the
    # last one sent. `only`: the checks that ran, when it was not all of them.
    def tell(self, status, only=None):
        told = status.get("told", [])
        kept = [t for t in told if only and t.split(":")[0] not in only]
        bad = sorted(
            kept
            + [
                f"{r['id']}:{r['outcome']}"
                for r in status["results"]
                if r["outcome"] != "pass" and (not only or r["id"] in only)
            ]
        )
        ways = []
        if push.devices(self.state):
            host = self.settings["page"]["host"]
            ways.append(lambda title, text: push.send_all(self.state, host, title, text))
        if modules.on(self.settings, "home_assistant"):
            service = self.settings["home_assistant"]["notify"]
            if service:
                ways.append(
                    lambda title, text: HomeAssistant(self.settings, self.secrets).service(
                        f"notify/{service}", {"title": title, "message": text}
                    )
                )
        if bad == told or not ways:
            return told
        lines = [
            f"{r['name']}: {r['detail']}"
            for r in status["results"]
            if f"{r['id']}:{r['outcome']}" in bad
        ]
        title = f"Homelab: {len(lines)} to look at" if lines else "Homelab: all checks pass"
        text = "\n".join(lines)[:900] or "Everything that was failing is fixed."
        arrived = False
        for way in ways:
            try:
                way(title, text)
                arrived = True
            except ApiError as e:
                print(f"alert not sent: {e}", flush=True)
        return bad if arrived else told

    # The phones that get alerts from the page itself.
    def phones(self):
        return {
            "key": push.b64(push.public(push.own(self.state))),
            "phones": [{k: d[k] for k in ("endpoint", "name")} for d in push.devices(self.state)],
        }

    def change_phones(self, body, browser):
        host = self.settings["page"]["host"]
        if "add" in body:
            push.add(self.state, host, body["add"], browser)
        elif "remove" in body:
            push.keep(self.state, body["remove"])
        else:
            push.send_all(self.state, host, "This is a test", "Alerts look like this.")

    # ---- git
    def git(self, *args):
        return subprocess.run(
            [
                "git",
                "-C",
                str(ROOT),
                "-c",
                "user.name=lab",
                "-c",
                "user.email=lab@infra.invalid",
                *args,
            ],
            text=True,
            capture_output=True,
            check=True,
        ).stdout

    def commit(self, title, body=()):
        self.git("add", "-A")
        if self.git("status", "--porcelain").strip():
            self.git(
                "commit",
                "-q",
                "-m",
                title,
                "-m",
                "\n".join(f"- {b}" for b in body) or "No details.",
            )

    def history(self, count=12):
        out = (
            self.git("log", f"-{count}", "--format=%ct%x1f%s%x1f%b%x1e")
            if (ROOT / ".git").exists()
            else ""
        )
        rows = [r.strip("\n").split("\x1f") for r in out.split("\x1e") if r.strip()]
        return [
            {
                "at": int(a),
                "title": t,
                "lines": [l[2:] for l in b.splitlines() if l.startswith("- ")],
            }
            for a, t, b in rows
        ]

    # ---- jobs
    def context(self):
        return jobs.Context(ROOT, STATE, self.settings, self.secrets, self.facts(), self.poll)

    def jobs(self):
        return modules.jobs(self.settings, jobs.JOBS)

    def preview(self, job_id, values, by=""):
        job = self.jobs().get(job_id)
        if not job:
            raise jobs.Stop("There is no such job")
        self.blocked(by)
        with self.lock(wait=self.patience):
            for key in list(self.plans):
                self.drop(key)  # one preview at a time, so an old one can't be applied by mistake
            ctx = self.context()
            plan = job.plan(ctx, jobs.clean(job, values, ctx))
            key = random.token_urlsafe(16)
            self.plans[key] = (job, plan, now(), by)
        return key, plan

    # Previews can take longer than a web request may, so the page asks
    # for the result.
    def preview_later(self, job_id, values, by=""):
        ticket = random.token_urlsafe(12)
        self.previews = {ticket: {"state": "working", "by": by}}

        def go():
            try:
                key, p = self.preview(job_id, values, by)
                out = {
                    "state": "ready",
                    "key": key,
                    "lines": p.lines,
                    "steps": [{"label": s.label, "undo": bool(s.undo)} for s in p.steps],
                    "warning": p.warning,
                    "confirm": bool(p.confirm),
                    "alone": p.alone,
                    "detail": p.detail[:200000],
                }
            except Busy as e:
                out = {"state": "error", "error": str(e)}
            except Exception as e:
                out = {"state": "error", "error": self.reason(e)}
            if ticket in self.previews:
                self.previews[ticket] = {**out, "by": by}

        threading.Thread(target=go, daemon=True).start()
        return ticket

    def check_later(self):
        if self.checking:
            return
        self.checking = True

        def go():
            try:
                with self.lock(wait=60):
                    self.refresh("Check run from the page")
            except Exception as e:
                print(f"check did not finish: {self.reason(e)}", flush=True)
            finally:
                self.checking = False

        threading.Thread(target=go, daemon=True).start()

    def drop(self, key):
        found = self.plans.pop(key, None)
        if found and found[1].discard:
            found[1].discard()

    def runs(self):
        rows = [load(p, None) for p in sorted((STATE / "runs").glob("*.json"), reverse=True)[:30]]
        return [r for r in rows if r]

    def run(self, run_id):
        return next((r for r in self.runs() if r["id"] == run_id), None)

    def blocked(self, by=""):
        open_run = next(
            (r for r in self.runs() if r["state"] in ("failed", "undo failed", "interrupted")), None
        )
        if open_run and people.login_of(self, by)[0] != "manager" and open_run.get("by") != by:
            raise jobs.Stop("Another job did not finish. Whoever looks after this page has to look")
        if open_run:
            raise jobs.Stop(
                f"'{open_run['title']}' did not finish. Undo it or mark it as dealt with first"
            )

    def start(self, key, by=""):
        found = self.plans.get(key)
        if not found or found[2] < now() - 900 or found[3] != by:
            raise jobs.Stop(
                "That preview is more than 15 minutes old or was replaced. Preview it again"
            )
        self.blocked(by)
        lock = self.lock(wait=self.patience)
        lock.__enter__()  # held until the job ends, in its own thread
        try:
            job, plan, *_ = self.plans.pop(key)
            run = {
                "id": datetime.datetime.now().strftime("%Y%m%d-%H%M%S-") + random.token_hex(2),
                "job": job.id,
                "title": job.title,
                "by": by,
                "at": now(),
                "state": "running",
                "lines": plan.lines,
                "error": "",
                "after": plan.after,
                "can_undo": False,
                "steps": [{"label": s.label, "state": "waiting", "note": ""} for s in plan.steps],
            }
            self.save_run(run)
            threading.Thread(target=self.work, args=(run, plan, lock), daemon=True).start()
        except BaseException:
            lock.__exit__(None, None, None)
            raise
        return run["id"]

    def save_run(self, run):
        save(STATE / f"runs/{run['id']}.json", run)

    # The run stays 'running' until its checks are done, so the page
    # never offers Undo before it can work.
    def work(self, run, plan, lock):
        end = "done"
        try:
            for step, row in zip(plan.steps, run["steps"]):
                row["state"] = "running"
                self.save_run(run)
                try:
                    row["note"] = str(step.do() or "")
                    row["state"] = "done"
                except Exception as e:
                    row["state"], end, run["error"] = "failed", "failed", self.reason(e)
                    self.undos = {run["id"]: plan}
                    run["can_undo"] = any(
                        s.undo
                        for s, r in zip(plan.steps, run["steps"])
                        if r["state"] in ("done", "failed")
                    )
                    self.save_run(run)
                    break
            if (end == "failed" and (plan.confirm or plan.alone)) or (
                plan.confirm and not self.confirmed(run, plan)
            ):
                run["error"] = (
                    run["error"] or "Nobody said it still works, so everything was put back"
                )
                end = "undo failed" if self.put_back(run, plan) else "undone"
                if end == "undone":
                    self.undos.pop(run["id"], None)
                run["can_undo"] = end == "undo failed"
            self.after(
                run,
                run["title"] + {"done": "", "undone": " (put back)"}.get(end, " (stopped partway)"),
            )
            run["state"] = end
            self.save_run(run)
        finally:
            if plan.discard:
                plan.discard()
            lock.__exit__(None, None, None)

    # Like a screen resolution change: without a yes in two minutes it
    # goes back, because no yes may mean you lost contact.
    def confirmed(self, run, plan, seconds=120):
        yes = self.answers[run["id"]] = threading.Event()
        yes.keep = False
        run.update(ask=plan.confirm, ask_until=now() + seconds)
        self.save_run(run)
        yes.wait(seconds)
        del self.answers[run["id"]]
        run.update(ask="", ask_until=0)
        self.save_run(run)
        return yes.keep

    def answer(self, run_id, keep):
        waiting = self.answers.get(run_id)
        if not waiting:
            raise jobs.Stop("That job is no longer waiting for an answer")
        waiting.keep = keep
        waiting.set()

    def keep(self, run_id):
        self.answer(run_id, True)

    def revert(self, run_id):
        self.answer(run_id, False)

    def reason(self, e):
        return (
            str(e)
            if isinstance(e, (ApiError, jobs.Stop))
            else f"unexpected problem ({type(e).__name__}: {e})"
        )

    def after(self, run, title):
        try:
            self.refresh(title, body=run["lines"])
        except Exception as e:
            run["after"] = (
                run["after"] + f" The checks could not run afterwards: {self.reason(e)}"
            ).strip()
            self.save_run(run)
        if run["job"].startswith("update-"):
            mine = [r["id"] for r in updates.read(STATE)["rows"] if r["job"] == run["job"]]
            if len(mine) == 1 and not run["error"]:
                updates.settle(STATE, mine[0])
            self.look_later()

    def undo(self, run_id):
        run, plan = self.run(run_id), self.undos.get(run_id)
        if not run or run["state"] not in ("failed", "undo failed") or not plan:
            raise jobs.Stop("There is nothing saved to undo. This page may have restarted since")
        lock = self.lock(wait=5)
        lock.__enter__()
        run["state"], run["can_undo"] = "undoing", False
        self.save_run(run)
        threading.Thread(target=self.work_undo, args=(run, plan, lock), daemon=True).start()

    # Undo what was done, last step first. Returns the steps that could
    # not be undone.
    def put_back(self, run, plan):
        problems = []
        self.undos = {run["id"]: plan}
        for step, row in reversed(list(zip(plan.steps, run["steps"]))):
            if row["state"] not in ("done", "failed", "undo failed") or not step.undo:
                continue
            try:
                step.undo()
                row["state"] = "undone"
            except Exception as e:
                row["state"], row["note"] = "undo failed", self.reason(e)
                problems.append(row["label"])
            self.save_run(run)
        return problems

    def work_undo(self, run, plan, lock):
        try:
            problems = self.put_back(run, plan)
            run["state"] = "undo failed" if problems else "undone"
            run["can_undo"] = bool(problems)
            if not problems:
                self.undos.pop(run["id"], None)
            self.after(run, f"Undo: {run['title']}")
            self.save_run(run)
        finally:
            lock.__exit__(None, None, None)

    def dismiss(self, run_id):
        run = self.run(run_id)
        if not run or run["state"] not in ("failed", "undo failed", "interrupted"):
            raise jobs.Stop("That job is not waiting for anything")
        run["state"], run["can_undo"] = "dealt with", False
        self.undos.pop(run_id, None)
        self.save_run(run)
        (STATE / "building").unlink(missing_ok=True)

    # The containers that a rebuild left half done: number and name, one a line.
    # With clear, whoever asks has removed them, and nothing waits for an answer.
    def half_built(self, clear=False):
        note = STATE / "building"
        with self.lock(wait=1800):
            left = note.read_text().strip() if note.exists() else ""
            if clear:
                for r in self.runs():
                    if r["state"] in ("failed", "undo failed", "interrupted"):
                        self.dismiss(r["id"])
                note.unlink(missing_ok=True)
        return left

    # At start-up: a job that was running when the page stopped did not
    # finish.
    def recover(self):
        try:
            with self.lock():
                pass
        except Busy:
            return  # a job started from the command line is still going
        for run in self.runs():
            if run["state"] in ("running", "undoing", "failed", "undo failed"):
                if run["state"] in ("running", "undoing"):
                    run["error"] = (
                        "The page stopped while this was running, so it may be half done. Check "
                        "the steps below by hand"
                    )
                    run["state"] = "interrupted"
                run["can_undo"] = False
                self.save_run(run)

    # Take back 'allow for one hour' when the hour is up. Safe to call
    # often.
    def end_allowances(self):
        allowed = load(ROOT / "opnsense/allowed.json", {})
        due = [d for d, a in allowed.items() if a["until"] and a["until"] <= now()]
        if due:
            with self.lock():
                ctx = self.context()
                jobs.allow_plan(ctx, {d: a for d, a in allowed.items() if d not in due}).apply()
                self.commit("Allowed hour ended", [f"{d} is blocked again" for d in due])
        return due
