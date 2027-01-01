# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   test_lab.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-26
#   Updated:   2026-12-27
#
#   Purpose:   Checks that need nothing but Python: the house rules, what is
#              kept from each system, the host helper, the jobs and the page.
#
#   Usage:     python3 -m unittest discover tests
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import contextlib, copy, datetime, hashlib, http.client, http.server, importlib.machinery
import importlib.util, io, json, lzma, os, pathlib, re, shutil, socket
import ssl, subprocess, sys, tarfile, tempfile, threading, time, unittest

HERE = pathlib.Path(__file__).resolve().parent
TMP = pathlib.Path(tempfile.mkdtemp())
unittest.addModuleCleanup(shutil.rmtree, TMP)
shutil.copytree(
    HERE.parent, TMP / "repo", ignore=shutil.ignore_patterns(".git", ".terraform", "local")
)
(TMP / "state").mkdir()
os.environ.update(
    LAB_ROOT=str(TMP / "repo"),
    LAB_STATE=str(TMP / "state"),
    LAB_SECRETS=str(TMP / "secrets.json"),
    CTROOT=str(TMP / "ct"),
    PATH=f"{HERE / 'stubs'}:{os.environ['PATH']}",
    PYTHONDONTWRITEBYTECODE="1",
)
sys.dont_write_bytecode = True
sys.path[:0] = [str(TMP / "repo/app"), str(HERE)]
from unittest import mock

# noqa: E402
import addons, adopt, house, boards, byhand, cli, clients, collect, containers, editor, firewall
import icon, jobs, logos, people, words
import lab as labs, lists, live, modules, netmap, page, push, rebuild, roadmap, rules, server, source
import speed, tailnet, updates, upgrade, watch, wifi
from fake_omada import GUEST, IOT, MAIN, FakeOmada  # noqa: E402

kellex = sys.modules["local_kellex"]
subprocess.run(["git", "init", "-q", "-b", "main", TMP / "repo"], check=True)
subprocess.run(
    [
        "git",
        "-C",
        TMP / "repo",
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "Start",
    ],
    check=True,
)
# every module on
(TMP / "repo/config/settings.json").write_text(
    json.dumps(
        {
            k: v
            for k, v in json.loads((TMP / "repo/config/settings.example.json").read_text()).items()
            if k != "modules"
        }
    )
)
SETTINGS = json.loads((TMP / "repo/config/settings.json").read_text())

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | simulator | ###
### ------------- ###
# The OPNsense simulator's config, without starting its server.
def simulator():
    source = (HERE / "mock_opnsense.py").read_text().rsplit("\n\nhttp.server", 1)[0]
    space = {"__name__": "mock"}
    exec(compile(source, "mock_opnsense", "exec"), space)
    return space

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | good | ###
### -------- ###
# Facts from a network where every check passes.
def good():
    ap = {"name": "Basement", "type": "ap", "mac": "a", "load_balancing": []}
    net = {
        "group": "Default",
        "enabled": True,
        "hidden": False,
        "bands": ["5"],
        "guest": False,
        "roaming_11r": False,
        "security": 3,
    }
    return {
        "opnsense": collect.opnsense(simulator()["config"]()),
        "omada": {
            "devices": [ap],
            "networks": [
                {**net, "name": "HomeWiFi", "vlan": None, "wpa": 4, "pmf": 2},
                {**net, "name": "HomeWiFi-IoT", "vlan": 20, "wpa": 2, "pmf": 3},
            ],
        },
        "proxmox": {
            "guests": [
                {"id": 104, "name": "dns", "kind": "LXC", "node": "pve", "running": True},
                {"id": 107, "name": "old", "kind": "LXC", "node": "pve", "running": False},
            ],
            "jobs": [{"id": "b", "enabled": True}],
            "not_backed_up": [107],
        },
        "npm": {
            "certificates": {
                "1": {"name": "One", "domains": ["a.example.net"], "expires": "2099-01-01"}
            },
            "sites": [{"names": ["a.example.net"], "certificate_id": 1, "enabled": True}],
        },
        "home_assistant": {
            "version": "1",
            "bridges": [{"title": "HASS Bridge", "state": "loaded"}],
            "updates": [],
        },
    }

real_served = rules.served
rules.served = lambda address, name: datetime.date(2099, 1, 1)  # no test asks a real site

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | outcome | ###
### ----------- ###
# The result of one check.
def outcome(facts, key):
    return next((r["outcome"], r["detail"]) for r in rules.run(facts, SETTINGS) if r["id"] == key)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Rules | ###
### --------- ###
# The house rules: each passes on a good network and fails for the right
# reason.
class Rules(unittest.TestCase):
    def test_all_pass_on_a_good_network(self):
        self.assertEqual(
            {r["name"]: r["detail"] for r in rules.run(good(), SETTINGS) if r["outcome"] != "pass"},
            {},
        )

    def test_each_rule_catches_its_problem(self):
        def rule(f, text):
            return next(r for r in f["opnsense"]["rules"] if r["description"] == text)

        def first(f, text):
            rule(f, text)["sequence"] = 0
            f["opnsense"]["rules"].sort(key=lambda r: r["sequence"])

        any_pass = {
            "id": "x",
            "enabled": True,
            "sequence": 0,
            "interfaces": ["opt3"],
            "not_interfaces": False,
            "action": "pass",
            "direction": "in",
            "quick": True,
            "version": "inet",
            "protocol": "any",
            "source": "any",
            "source_not": False,
            "source_port": "",
            "destination": "any",
            "destination_not": False,
            "destination_port": "",
            "description": "Test",
        }
        o, w = lambda f: f["opnsense"], lambda f: f["omada"]["networks"]
        cases = [
            ("radius", lambda f: o(f)["radius"]["users"][0].update(vlan="10")),
            ("radius", lambda f: o(f)["radius"].update(fallback_vlan="20")),
            ("radius", lambda f: o(f)["radius"].update(fallback=False)),
            ("radius", lambda f: o(f)["radius"].update(enabled=False)),
            ("main-wifi", lambda f: w(f)[0].update(vlan=10)),
            ("iot-wifi", lambda f: w(f)[1].update(wpa=4)),
            ("iot-wifi", lambda f: w(f)[1].update(pmf=2)),
            ("iot-wifi", lambda f: w(f)[1].update(vlan=None)),
            (
                "load-balancing",
                lambda f: f["omada"]["devices"][0].update(load_balancing=["maxClientsEnable2g"]),
            ),
            ("tvs", lambda f: rule(f, "Block TVs from Internet").update(enabled=False)),
            ("tvs", lambda f: first(f, "IoT cloud")),
            ("tvs", lambda f: o(f)["aliases"]["Home_TVs"].update(content=[])),
            ("minecraft", lambda f: rule(f, "Minecraft no direct internet").update(enabled=False)),
            ("minecraft", lambda f: first(f, "Default allow LAN")),
            (
                "minecraft",
                lambda f: rule(f, "Minecraft no direct internet").update(destination_not=False),
            ),
            ("tvs", lambda f: rule(f, "Block TVs from Internet").update(version="inet")),
            ("work", lambda f: o(f)["rules"].insert(0, any_pass)),
            ("work", lambda f: o(f)["rules"].insert(0, {**any_pass, "interfaces": []})),
            (
                "work",
                lambda f: o(f)["rules"].insert(0, {**any_pass, "interfaces": ["opt1", "opt3"]}),
            ),
            (
                "work",
                lambda f: [
                    r.update(enabled=False)
                    for r in o(f)["rules"]
                    if r["description"] == "Block Firewall Access"
                ],
            ),
            ("work", lambda f: o(f)["aliases"]["Internal_All"]["content"].remove("10.0.0.0/8")),
            ("guest", lambda f: rule(f, "Guest internet").update(destination_not=False)),
            (
                "open",
                lambda f: o(f)["port_forwards"].append(
                    {"description": "Game", "interfaces": ["wan"]}
                ),
            ),
            ("open", lambda f: o(f).update(upnp=True)),
            ("mdns", lambda f: o(f)["mdns_blocklist"].pop()),
            ("backups", lambda f: f["proxmox"].update(not_backed_up=[104])),
            ("backups", lambda f: f["proxmox"]["jobs"][0].update(enabled=False)),
            ("certificates", lambda f: f["npm"]["certificates"]["1"].update(expires="2020-01-01")),
            (
                "certificates",
                lambda f: f["npm"]["sites"].append(
                    {"names": ["b.x"], "certificate_id": 0, "enabled": True}
                ),
            ),
            ("bridges", lambda f: f["home_assistant"]["bridges"][0].update(state="setup_error")),
        ]
        for key, breaks in cases:
            with self.subTest(key):
                f = copy.deepcopy(good())
                breaks(f)
                self.assertEqual(outcome(f, key)[0], "fail", outcome(f, key))

    def test_old_rules_only_matter_when_they_are_on(self):
        xml = simulator()["config"]()
        self.assertEqual(collect.opnsense(xml)["old_rules"], 0)
        self.assertEqual(
            collect.opnsense(xml.replace(b"<disabled>1</disabled>", b""))["old_rules"], 1
        )

    def test_6_ghz_settings_do_not_touch_iot(self):
        f = good()
        f["omada"]["devices"][0]["load_balancing"] = ["rssiEnable6g"]
        self.assertEqual(outcome(f, "load-balancing")[0], "pass")

    def test_missing_or_odd_data_is_never_a_pass(self):
        for source in good():
            for r in rules.run({**good(), source: None}, SETTINGS):
                self.assertIn(r["outcome"], ("pass", "unknown"))
        self.assertEqual({r["outcome"] for r in rules.run({}, SETTINGS)}, {"unknown"})
        self.assertEqual(
            {r["outcome"] for r in rules.run({k: {} for k in good()}, SETTINGS)}, {"unknown"}
        )
        for change in (
            lambda f: f["opnsense"].update(old_rules=3),
            lambda f: f["opnsense"].update(rules=[]),
            lambda f: f["opnsense"]["interfaces"].clear(),
        ):
            f = good()
            change(f)
            self.assertEqual(outcome(f, "work")[0], "unknown")

    def test_wildcard_rule_waits_for_the_first_site_to_move(self):
        f = good()
        f["npm"]["certificates"]["2"] = {
            "name": "Wild",
            "domains": ["*.example.net"],
            "expires": "2099-01-01",
        }
        self.assertEqual(outcome(f, "certificates")[0], "pass")
        f["npm"]["sites"].append({"names": ["b.example.net"], "certificate_id": 2, "enabled": True})
        self.assertEqual(outcome(f, "certificates")[0], "fail")

    def test_a_renewed_certificate_that_is_not_live_is_caught(self):
        with mock.patch.object(rules, "served", lambda a, n: datetime.date(2098, 11, 2)):
            self.assertIn(
                "still serving an old certificate: a.example.net",
                outcome(good(), "certificates")[1],
            )
        with mock.patch.object(rules, "served", real_served):
            f = {**SETTINGS, "npm": {**SETTINGS["npm"], "https": "127.0.0.1:1"}}
            got = next(r for r in rules.run(good(), f) if r["id"] == "certificates")
            self.assertEqual(got["outcome"], "unknown")

    def test_names_the_wildcard_cannot_cover_keep_their_own(self):
        f = good()
        f["npm"]["certificates"]["2"] = {
            "name": "Wild",
            "domains": ["*.example.net"],
            "expires": "2099-01-01",
        }
        old = f["npm"]["sites"][0]["certificate_id"]
        f["npm"]["sites"] = [
            {"names": [n], "certificate_id": c, "enabled": True}
            for n, c in (("b.example.net", 2), ("example.net", old), ("x.y.example.net", old))
        ]
        self.assertEqual(outcome(f, "certificates")[0], "pass")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------- ###
### | Collector | ###
### ------------- ###
# What is kept from each system. Never a secret.
class Collector(unittest.TestCase):
    def test_no_secret_is_kept(self):
        raw = simulator()["config"]()
        self.assertIn(b"SECRET", raw)
        self.assertNotIn("SECRET", json.dumps(collect.opnsense(raw)))
        self.assertNotIn("password", " ".join(collect.opnsense(raw)["radius"]["users"][0]))

    def test_wifi_password_and_load_balancing(self):
        class Fake:
            site, answer = "/s", {"enable": True, "maxClients2g": 30}

            def get(self, path):
                if path.endswith("load-balance"):
                    return self.answer
                if path.endswith("wlans"):
                    return [{"wlanId": "w", "name": "Default"}]
                return {
                    "name": "HomeWiFi",
                    "broadcast": True,
                    "band": 3,
                    "guestNetEnable": False,
                    "vlanEnable": False,
                    "security": 3,
                    "pskSetting": {"versionPsk": 4, "securityKey": "hunter2hunter2"},
                }

            def pages(self, path):
                return (
                    [{"ssidId": "x"}]
                    if path.endswith("ssids")
                    else [{"name": "AP", "mac": "m", "type": "ap"}]
                )

        got = collect.omada(Fake())
        self.assertNotIn("hunter2", json.dumps(got))
        self.assertEqual(got["devices"][0]["load_balancing"], ["enable"])
        Fake.answer = {"maxClientsEnable2g": False, "rssiEnable2g": False}
        self.assertEqual(collect.omada(Fake())["devices"][0]["load_balancing"], [])
        Fake.answer = {"something": 1}
        self.assertRaises(clients.ApiError, collect.omada, Fake())

    def test_differences_read_plainly(self):
        a = good()["opnsense"]
        b = copy.deepcopy(a)
        b["rules"][1]["enabled"] = False
        b["radius"]["users"].pop()
        b["setting_names"]["radius"].append("new_option")
        self.assertEqual(
            collect.differences(a, b),
            [
                "radius › users: removed Kitchen Island",
                "rules › Default allow LAN › enabled: True → False",
                "setting_names › radius: added new_option",
            ],
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | Containers | ###
### -------------- ###
# Building and deleting containers.
class Containers(unittest.TestCase):
    def plan(self, address="", on=(), stopped="10.0.10.21"):
        guests = [
            {"vmid": 104, "name": "dns", "type": "lxc", "node": "pve"},
            {"vmid": 100, "name": "fw", "type": "qemu", "node": "pve"},
        ]
        answers = {
            "/cluster/resources?type=vm": guests,
            "/nodes": [{"node": "pve"}],
            "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
            "/nodes/pve/lxc/104/config": {
                "net0": f"name=eth0,gw=10.0.10.1,ip={stopped}/24,ip6=auto"
            },
            "/nodes/pve/storage/local/content?content=vztmpl": [
                {"volid": "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"}
            ],
        }
        net = {
            **good()["opnsense"],
            "reservations": [{"address": "10.0.10.22"}],
            "dns_names": [{"address": "10.0.10.23"}],
        }
        made = {}

        class Ctx:
            settings, proxmox, code, remote = (
                SETTINGS,
                mock.Mock(get=answers.get),
                mock.Mock(),
                mock.Mock(),
            )
            fresh = staticmethod(lambda source: net)

        Ctx.code.read = lambda p: {}
        Ctx.code.plan = lambda folder, files, only: made.update(
            files["proxmox/containers.json"]["app"]
        ) or mock.Mock(text="", apply=None)
        Ctx.remote.run = lambda where, command: "yes" if command.split()[1] in on else "no"
        containers.create_container(
            Ctx,
            {
                "name": "app",
                "install": "docker",
                "address": address,
                "cores": "1",
                "memory": "512",
                "disk": "8",
                "ssh_key": "",
            },
        )
        return made["address"]

    def test_picks_a_free_address(self):
        self.assertEqual(self.plan(), "10.0.10.24/24")
        self.assertEqual(self.plan(on=["10.0.10.24"]), "10.0.10.25/24")
        self.assertEqual(self.plan(stopped="10.0.10.99"), "10.0.10.200/24")

    def test_refuses_a_taken_address(self):
        for a, why in (
            ("10.0.10.21", "something else"),
            ("10.0.10.1", "something else"),
            ("10.0.10.22", "reserved"),
            ("10.0.10.23", "has a name"),
            ("10.0.10.150", "hands out"),
            ("10.0.20.9", "main network"),
        ):
            with self.subTest(a), self.assertRaisesRegex(jobs.Stop, why):
                self.plan(a)

    def test_one_with_source_code_starts_empty_the_first_time(self):
        answers = {
            "/cluster/resources?type=vm": [
                {"vmid": 101, "name": "omada", "type": "lxc", "node": "pve"}
            ],
            "/nodes": [{"node": "pve"}],
            "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
            "/nodes/pve/storage/local/content?content=vztmpl": [
                {"volid": "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"}
            ],
        }
        files, asked, busy = (
            {
                containers.FILE: {},
                rebuild.RECIPES: {
                    "diary": {
                        "about": "x",
                        "id": 209,
                        "address": "10.0.10.9",
                        "cores": 1,
                        "memory_mb": 512,
                        "disk_gb": 4,
                        "source": True,
                        "starts_empty": True,
                    }
                },
                "rebuild/diary.sh": "script",
            },
            [],
            ["no"],
        )
        root = pathlib.Path(tempfile.mkdtemp(dir=TMP))
        (root / "rebuild").mkdir()
        (root / "rebuild/diary.sh").write_text("")
        ctx = mock.Mock(
            root=root,
            settings=SETTINGS,
            state=TMP / "nothing",
            code=mock.Mock(read=lambda f: copy.deepcopy(files[f])),
        )
        ctx.proxmox.get = lambda path: answers.get(path, {})
        ctx.remote.run = lambda where, command, stdin="", timeout=0: asked.append(command) or (
            busy[0] if "in-use" in command else ""
        )
        plan = rebuild.rebuild(ctx, {"container": "diary"})
        for s in plan.steps[1:]:
            s.do()
        self.assertEqual(
            asked[1:],
            [
                "setup-debian 209",
                "source 209 diary",
                "recipe 209 install",
                "recipe 209 start real",
                "recipe 209 check",
            ],
        )
        self.assertIn("starts empty", plan.warning)
        busy[0] = "yes"
        self.assertRaisesRegex(
            jobs.Stop, "Stop that one first", rebuild.rebuild, ctx, {"container": "diary"}
        )

    # Plan a rebuild of the dns container with everything around it made
    # up.
    def rebuild(self, gone=False, made="", age=0, code={}):
        guests = (
            [{"vmid": 101, "name": "omada", "type": "lxc", "node": "pve"}]
            + [{"vmid": 104, "name": "dns", "type": "lxc", "node": "pve"}] * (not gone)
            + [{"vmid": 300, "name": made, "type": "lxc", "node": "pve"}] * bool(made)
        )
        answers = {
            "/cluster/resources?type=vm": guests,
            "/nodes": [{"node": "pve"}],
            "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
            "/nodes/pve/storage/local/content?content=vztmpl": [
                {"volid": "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"}
            ],
        }
        asked, files = [], {
            containers.FILE: dict(code),
            **{f: json.loads((TMP / "repo" / f).read_text()) for f in (rebuild.RECIPES,)},
            "rebuild/dns.sh": "script",
        }
        self.address = files[rebuild.RECIPES]["dns"]["address"]

        def run(where, command, stdin="", timeout=0):
            asked.append(command)
            return (
                "no"
                if "in-use" in command
                else (
                    "files\t/a\nfiles\t/b"
                    if command == "contents 104"
                    else (
                        "files\t/a"
                        if "contents" in command
                        else "fine" if "check" in command else ""
                    )
                )
            )

        ctx = mock.Mock(
            root=TMP / "repo",
            settings=SETTINGS,
            state=TMP / "state",
            fresh=lambda s: good()["opnsense"],
            code=mock.Mock(read=lambda f: copy.deepcopy(files[f]), write=files.__setitem__),
        )
        ctx.proxmox.get = lambda path: answers.get(path, {})
        ctx.remote.run = run
        ctx.code.plan.side_effect = lambda part, edits, expect=None, only=None: mock.Mock(
            text="", apply=lambda: files.update(edits), undo=None, expect=expect
        )
        kept = TMP / "state/data/dns.tgz.enc"
        kept.parent.mkdir(exist_ok=True)
        kept.touch()
        os.utime(kept, (time.time() - age,) * 2)
        self.addCleanup(kept.unlink, missing_ok=True)
        plan = rebuild.rebuild(ctx, {"container": "dns"})
        return (
            plan,
            [s.do() for s in plan.steps],
            asked,
            files[containers.FILE],
            ctx.code.plan.call_args_list,
        )

    def test_a_rebuild_is_tried_on_a_copy(self):
        plan, notes, asked, left, plans = self.rebuild()
        self.assertEqual((left, len(plans), plan.warning), ({}, 2, ""))
        self.assertEqual(
            [a for a in asked if "in-use" not in a],
            [
                "setup-debian 208",
                "recipe 208 install",
                "restore 208 dns",
                "recipe 208 start test",
                "recipe 208 check",
                "contents 104",
                "contents 208",
            ],
        )
        self.assertIn("Only the real one has: files: /b", notes[5])
        self.assertIn("more than two days", self.rebuild(age=3 * 86400)[0].warning)
        with mock.patch.object(rebuild, "TUN", ("dns",)):  # a VPN, before its recipe needs it
            asked = [a for a in self.rebuild()[2] if "in-use" not in a]
        self.assertEqual(asked[:3], ["setup-debian 208", "tun 208", "recipe 208 install"])
        with mock.patch.object(rebuild, "RADIO", ("dns",)):  # there is one radio, not for a copy
            self.assertNotIn("radio 208", self.rebuild()[2])
            asked = [a for a in self.rebuild(gone=True)[2] if "in-use" not in a]
        self.assertEqual(asked[:3], ["setup-debian 104", "radio 104", "recipe 104 install"])

    def test_a_missing_container_is_built_for_real(self):
        half = TMP / "state/building"  # another one could not be cleaned up
        half.write_text("101 omada\n")
        self.addCleanup(half.unlink, missing_ok=True)
        plan, _, asked, left, plans = self.rebuild(
            gone=True,
            code={
                "photos": {"id": 209, "node": "old"},
            },
        )
        self.assertEqual({c["node"] for c in left.values()}, {"pve"})  # the host's name now
        self.assertEqual((left["dns"]["id"], left["dns"]["address"]), (104, self.address + "/24"))
        self.assertIn("recipe 104 start real", asked)
        self.assertEqual(half.read_text(), "101 omada\n")
        half.unlink()
        self.rebuild(gone=True)
        self.assertFalse(half.exists())
        # the other one that is gone waits for its own turn, or it would come back empty
        address = containers.address("dns")
        self.assertEqual(plans[0].args[2:], ({address: "create"}, address))

    def test_two_hosts(self):
        guests = [{"vmid": 209, "name": "app", "type": "lxc", "node": "two"}]
        memory = {"one": 6, "two": 20}
        nodes = [{"node": n, "status": "online"} for n in ("one", "two")] + [
            {"node": "off", "status": "offline"}
        ]

        def get(path):
            if path == "/nodes":
                return nodes
            if "resources" in path:
                return guests
            return {"memory": {"used": 0, "total": memory[path.split("/")[2]] * 2**30}}

        row = lambda i, node: {"id": i, "node": node}
        code = {"app": row(209, "one"), "lost": row(210, "gone"), "kept": row(211, "one")}
        ctx = mock.Mock(settings=SETTINGS, facts={"proxmox": {"hosts": ["one", "two"]}})
        ctx.proxmox.get, ctx.code.read = get, lambda f: copy.deepcopy(code)
        self.assertEqual(containers.Room(ctx, 512).node, "two")  # the most free memory
        self.assertEqual(containers.Room(ctx, 512, "one").node, "one")
        self.assertRaisesRegex(jobs.Stop, "take one to", containers.Room, ctx, 9000, "one")
        # 92% of it is too much for something new or a copy, and fine for what was lost.
        for number in (None, 209):
            with self.assertRaisesRegex(jobs.Stop, "limit is 85%"):
                containers.Room(ctx, 5632, "one", back=number)
        self.assertEqual(containers.Room(ctx, 5632, "one", back=300).node, "one")
        containers.follow(ctx)
        ctx.code.move.assert_called_once_with({209: "two", 210: "two"})  # moved, and lost
        hosts = {k: c["node"] for k, c in ctx.code.write.call_args[0][1].items()}
        self.assertEqual(hosts, {"app": "two", "lost": "two", "kept": "one"})
        # After a host was replaced: what was on it goes there, what still runs stays.
        containers.follow(ctx, {211: "two", 209: "one"})
        hosts = {k: c["node"] for k, c in ctx.code.write.call_args[0][1].items()}
        self.assertEqual(hosts, {"app": "two", "lost": "two", "kept": "two"})
        field = next(f for f in containers.JOBS[0].fields if f.name == "host")
        self.assertEqual([v for v, _ in field.choices(ctx)], ["", "one", "two"])
        ctx.settings = {**SETTINGS, "proxmox": {**SETTINGS["proxmox"], "node": "one"}}
        self.assertEqual([v for v, _ in field.choices(ctx)], ["one", "two"])
        self.assertEqual((field.default(ctx), containers.Room(ctx, 512).node), ("one", "one"))
        ctx.facts = {"proxmox": {"hosts": ["one"]}}
        self.assertEqual(field.choices(ctx), [])

    def test_the_firewall_is_rebuilt_on_the_host(self):
        kept = TMP / "state/data/opnsense.tgz.enc"
        kept.parent.mkdir(exist_ok=True)
        ctx, asked = mock.Mock(settings=SETTINGS, state=TMP / "state", root=TMP / "repo"), []
        ctx.facts = good()
        ctx.remote.run = lambda where, command, **k: asked.append(command) or "ok"
        vm = json.loads((TMP / "repo/rebuild/opnsense.json").read_text())

        def plan(*ids):
            answers = {
                "/cluster/resources?type=vm": [
                    {"vmid": i, "name": "x", "type": "qemu", "node": "pve"} for i in ids
                ],
                "/nodes": [{"node": "pve"}],
                "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
            }
            ctx.proxmox.get = answers.get
            return rebuild.rebuild(ctx, {"container": "opnsense"})

        self.assertRaisesRegex(jobs.Stop, "no copy of OPNsense", plan, vm["id"])
        kept.touch()
        self.addCleanup(kept.unlink)
        for s in plan(vm["id"]).steps:
            s.do()
        self.assertEqual(
            asked, ["opnsense new test", "opnsense check test", "opnsense delete test"]
        )
        asked.clear()
        for s in plan().steps:
            s.do()
        self.assertEqual(asked, ["opnsense new real", "opnsense check real"])
        self.assertRaisesRegex(jobs.Stop, "earlier try", plan, vm["id"], vm["test_id"])

    def test_home_assistant_is_written_down_and_rebuilt(self):
        self.addCleanup(shutil.rmtree, TMP / "state/data", ignore_errors=True)
        config = {
            "name": "ha",
            "cores": 2,
            "bios": "ovmf",
            "net0": "virtio=02:00:00:00:00:A3,bridge=vmbr0",
            "scsi0": "local-lvm:vm-102-disk-1,discard=on,size=32G",
            "efidisk0": "x",
            "smbios1": "uuid=1",
        }
        files, asked = {"rebuild/recipes.json": {}}, []
        ctx = mock.Mock(settings=SETTINGS, state=TMP / "state", root=TMP / "repo", secrets={})
        ctx.code.read = ctx.code.maybe = files.get
        ctx.code.write = files.__setitem__
        ctx.facts = good()
        ctx.remote.run = lambda where, command, **k: asked.append(command) or "ok"

        def have(*ids):
            ctx.proxmox.get = {
                "/cluster/resources?type=vm": [
                    {"vmid": i, "name": "ha", "type": "qemu", "node": "pve"} for i in ids
                ],
                "/nodes": [{"node": "pve"}],
                "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
                "/nodes/pve/qemu/102/config": config,
            }.get

        have(102)
        go = lambda: rebuild.rebuild(ctx, {"container": "homeassistant"})
        self.assertRaisesRegex(jobs.Stop, "backup key is missing", rebuild.describe, ctx, {})
        ctx.secrets["ha_backup_key"] = "made-up"
        p = rebuild.describe(ctx, {})
        p.steps[0].do()
        vm = files["rebuild/homeassistant.json"]
        self.assertEqual((vm["id"], vm["storage"], vm["disk_gb"]), (102, "local-lvm", 32))
        self.assertEqual(set(vm["settings"]), {"name", "cores", "net0"})
        self.assertRaisesRegex(jobs.Stop, "already has every", rebuild.describe, ctx, {})
        self.assertIn("homeassistant", dict(rebuild.choices(ctx)))
        self.assertRaisesRegex(jobs.Stop, "network settings", go)
        (TMP / "state/data").mkdir(parents=True, exist_ok=True)
        (TMP / "state/data/homeassistant.tgz.enc").touch()
        for ids, mode, more in (((102,), "test", ["delete"]), ((), "real", [])):
            have(*ids)
            asked.clear()
            for s in go().steps:
                s.do()
            self.assertEqual(asked, [f"homeassistant {x} {mode}" for x in ("new", "check", *more)])
        self.assertEqual(adopt.lost(ctx), ["homeassistant"])
        have(102, 901)
        self.assertRaisesRegex(jobs.Stop, "earlier try", go)
        self.assertEqual(adopt.lost(ctx), [])

    def test_the_host_only_takes_plain_vm_settings(self):
        spec = importlib.util.spec_from_file_location(
            "ha_vm", TMP / "repo/rebuild/homeassistant.py"
        )
        ha = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ha)
        vm = {"id": 102, "storage": "local-lvm", "disk_gb": 32, "settings": {"name": "ha"}}
        ask = lambda **more: mock.patch.object(
            ha, "page", lambda *a: json.dumps({**vm, "settings": more}).encode()
        )
        with ask(net0="virtio=02:00:00:00:00:A3,bridge=vmbr0,tag=20", memory=2048):
            self.assertEqual(ha.wanted()["id"], 102)
        for bad in ({"args": "-x"}, {"hookscript": "local:x"}, {"name": "a;b"}, {"net0": "$(id)"}):
            with ask(**bad):
                self.assertRaisesRegex(SystemExit, "not allowed", ha.wanted)

        # The version Home Assistant recommends, and only a file that arrived whole.
        packed = lzma.compress(b"disk")
        name = "haos_ova-18.4.qcow2.xz"
        asset = {"name": name, "size": 1, "browser_download_url": "file"}
        web = {
            ha.STABLE: json.dumps({"hassos": {"ova": "18.4"}}).encode(),
            "file": packed,
        }
        fetch = lambda url, timeout: io.BytesIO(web[url])
        for digest, whole in ((hashlib.sha256(packed).hexdigest(), True), ("0", False)):
            release = {"tag_name": "18.4", "assets": [{**asset, "digest": f"sha256:{digest}"}]}
            web[ha.RELEASE + "18.4"] = json.dumps(release).encode()
            with (
                tempfile.TemporaryDirectory() as d,
                mock.patch.object(ha.urllib.request, "urlopen", fetch),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                if whole:
                    disk, version = ha.image(pathlib.Path(d))
                    self.assertEqual((disk.read_bytes(), version), (b"disk", "18.4"))
                else:
                    self.assertRaisesRegex(SystemExit, "damaged", ha.image, pathlib.Path(d))

        # The copy gets no card with the real one's MAC, and nothing else of the house.
        done = []
        with (
            mock.patch.object(ha, "image", lambda folder: ("disk", "1.0")),
            mock.patch.object(ha, "run", lambda *cmd, **k: done.append(cmd) or ""),
        ):
            settings = {
                "name": "ha",
                "net0": "virtio=02:00:00:00:00:A3,bridge=vmbr0",
                "net1": "virtio=02:00:00:00:00:A4,bridge=vmbr0,tag=20",
                "usb0": "host=1:2",
                "onboot": 1,
            }
            ha.create(901, {**vm, "settings": settings}, False)
            made = " ".join(done[0])
            self.assertIn("--net0 virtio,bridge=vmbr0", made)
            self.assertIn("--name ha-test", made)
            self.assertNotRegex(made, "02:00|net1|usb0|onboot")
            ha.create(102, {**vm, "settings": settings}, True)
            self.assertIn("02:00:00:00:00:A4", " ".join(done[3]))

    def test_a_rebuild_stops_early(self):
        self.assertRaisesRegex(jobs.Stop, "still a dns-test", self.rebuild, made="dns-test")
        self.assertRaisesRegex(jobs.Stop, "disagrees", self.rebuild, gone=True, made="dns")
        kept = mock.Mock(
            root=TMP / "repo", state=TMP / "nothing", code=mock.Mock(read=lambda f: {"dns": {}})
        )
        self.assertRaisesRegex(jobs.Stop, "no backup", rebuild.rebuild, kept, {"container": "dns"})

    def test_every_recipe_has_a_script_and_a_backup(self):
        backup = (TMP / "repo/bootstrap/infra-backup.sh").read_text()
        backup = backup.replace('"$SYNCTHING_CTID"', "204")
        for name, r in json.loads((TMP / "repo" / rebuild.RECIPES).read_text()).items():
            with self.subTest(name):
                self.assertEqual(
                    subprocess.run(["bash", "-n", TMP / f"repo/rebuild/{name}.sh"]).returncode, 0
                )
                self.assertRegex(backup, rf"(?m)^ *(data|live|also) {name} {r['id']} /")

    def test_shell_link(self):
        g = {"id": 104, "name": "a&b", "kind": "LXC", "node": "pve", "running": True}
        self.assertIn(
            f'href="{SETTINGS["urls"]["proxmox"]}/?console=lxc&amp;xtermjs=1&amp;vmid=104&amp;vmname=a%26b&amp;node=pve&amp;cmd="',
            page.shell(g, SETTINGS),
        )
        self.assertEqual(page.shell({**g, "running": False}, SETTINGS), "—")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Adopt | ###
### --------- ###
# Copying settings into the code, and putting everything back.
class Adopt(unittest.TestCase):
    MADE = (
        '# __generated__ by OpenTofu\nresource "x" "b" {\n  a = null # sensitive\n  tag = 2\n}\n\n'
        '# __generated__ by OpenTofu\nresource "x" "a" {\n  tag = 1\n}\n'
    )

    def test_names_stay_and_are_never_the_same(self):
        there = {"1": "Guest", "2": "Guest", "3": "10.0.10.0/24", "4": "", "5": "Renamed"}
        self.assertEqual(
            adopt.names(there, {"5": "old", "9": "gone"}),
            {"5": "old", "4": "unnamed", "3": "_10_0_10_0_24", "1": "guest", "2": "guest_2"},
        )
        text = adopt.tidy(self.MADE)
        self.assertLess(text.index('"a"'), text.index('"b"'))
        self.assertNotIn("null", text)
        self.assertNotIn("#", text)
        self.assertEqual(text.count("prevent_destroy = true"), 2)

    def copy(self, changes, known={}, fails=()):
        code, calls = mock.Mock(), []

        def written(part, imports):
            if any(f in imports for f in fails):
                raise clients.ApiError("not allowed")
            return self.MADE

        def plan(part, edits):
            calls.append(edits)
            return mock.Mock(changes=changes.pop(0), edits=edits)

        code.named.return_value, code.maybe.return_value = known, None
        code.written, code.plan, code.neat = written, plan, lambda part, text: text
        get = lambda p: ([{"id": "job"}] if "backup" in p else [{"storage": "s" + p[-3:]}])
        ctx = mock.Mock(code=code, proxmox=mock.Mock(get=get))
        return adopt.copy_settings(ctx, {"system": "proxmox"}), calls

    def test_only_a_perfect_copy_goes_in(self):
        plan, calls = self.copy([{}], fails=("lvmthin",))
        self.assertEqual(len(calls), 1)
        self.assertIn("Not copied: disk storage. not allowed", plan.lines)
        self.assertIn("proxmox_backup_job.job", calls[0]["proxmox/adopt-settings.tf"])
        plan, calls = self.copy([{"proxmox_backup_job.job": "update"}, {}])
        self.assertNotIn("proxmox_backup_job", calls[1]["proxmox/adopt-settings.tf"])
        self.assertRaisesRegex(
            jobs.Stop,
            "not the same as the code yet",
            self.copy,
            [{'module.container["a"].x': "update"}],
        )
        # what is in the code already must not drop out of it because of an error
        known = {"proxmox_storage_lvmthin": {"sthin": "a"}}
        self.assertRaisesRegex(
            jobs.Stop, "nothing was changed", self.copy, [{}], known, ("lvmthin",)
        )

    def test_what_a_list_has_is_not_copied_again(self):
        plan, calls = self.copy([{}], {"listed": {"job"}})
        self.assertNotIn("proxmox_backup_job", calls[0]["proxmox/adopt-settings.tf"])
        self.assertIn("proxmox_storage_lvmthin", calls[0]["proxmox/adopt-settings.tf"])
        code = jobs.Code(TMP / "repo", TMP / "state", SETTINGS, {})
        rows = [
            {"type": "x", "name": "a", "values": {"id": "1"}},
            {"type": "x", "name": "device", "index": "m", "values": {"id": "2"}},
        ]
        shown = json.dumps({"values": {"root_module": {"resources": rows}}})
        with mock.patch.object(code, "tofu", return_value=mock.Mock(stdout=shown)):
            self.assertEqual(code.named("opnsense"), {"x": {"1": "a"}, "listed": {"2"}})

    def test_a_file_with_windows_line_endings_stays_the_same(self):
        code = jobs.Code(TMP / "repo", TMP / "state", SETTINGS, {})
        self.addCleanup(shutil.rmtree, TMP / "repo/windows")
        code.write("windows/packages/fan.yaml", "a: 1\r\nb: 2\n")
        self.assertEqual(code.under("windows"), {"packages/fan.yaml": "a: 1\r\nb: 2\n"})

    def test_what_opentofu_writes_and_then_refuses(self):
        code = jobs.Code(TMP / "repo", TMP / "state", SETTINGS, {})
        runs, text = [], 'a = {\n  ip   = ""\n  port = ""\n}\n'

        def tofu(part, *args, folder):
            runs.append(args[-1].split("=")[0])
            if "generate" in args[-1]:
                (folder / "made.tf").write_text(text)
                raise clients.ApiError("port must be a number")

        lock = TMP / "repo/opnsense/.terraform.lock.hcl"
        lock.touch()
        self.addCleanup(lock.unlink)
        with mock.patch.object(code, "tofu", tofu):
            self.assertEqual(code.written("opnsense", ""), 'a = {\n  ip   = ""\n}\n')
            self.assertEqual(runs, ["-generate-config-out", "-no-color"])
            text = 'a = "x"\n'  # nothing to leave out, so the message stays
            self.assertRaisesRegex(clients.ApiError, "a number", code.written, "opnsense", "")

    def test_a_dns_name_is_called_after_its_host(self):
        row = {
            "uuid": "a" * 36,
            "hostname": "photos",
            "domain": "example.com",
            "description": "NAS",
        }
        ctx = mock.Mock()
        ctx.opnsense.call.return_value = {"rows": [row]}
        found = lambda kind: list(adopt.found(ctx, "opnsense", kind, "x").values())
        self.assertEqual(found("opnsense_unbound_host_override"), ["photos"])
        self.assertEqual(found("opnsense_kea_dhcpv4_reservation"), ["NAS"])

    def test_a_port_forward_needs_a_version(self):
        row = {"uuid": "a" * 36, "descr": "Force DNS", "ipprotocol": ""}
        ctx = mock.Mock()
        own = {"uuid": "lockout_1", "descr": "Anti-lockout", "ipprotocol": ""}
        ctx.opnsense.call.return_value = {"rows": [own, row]}
        kind, _, where = adopt.KINDS["opnsense"][-1]
        self.assertRaisesRegex(
            clients.ApiError, "IPv6 for: Force DNS$", adopt.found, ctx, "opnsense", kind, where
        )
        row["ipprotocol"] = "inet"
        self.assertEqual(adopt.found(ctx, "opnsense", kind, where), {"a" * 36: "Force DNS"})

    def test_containers_are_written_down_as_they_are(self):
        guests = [
            {
                "vmid": i,
                "name": n,
                "type": t,
                "node": "pve",
                "maxdisk": 8 * 2**30,
                "status": "running",
            }
            for i, n, t in ((7, "dns", "lxc"), (301, "omada", "lxc"), (9, "mine", "lxc"))
        ]
        net = ["name=eth0,bridge=vmbr0,ip=10.0.10.33/24,gw=10.0.10.1", "10.0.10.44/24"]

        def get(path):
            if "resources" in path:
                return guests
            if "interfaces" in path:
                return [{"name": "lo", "inet": "127.0.0.1/8"}, {"name": "eth0", "inet": net[1]}]
            return {"net0": net[0], "memory": "3072", "cores": 2}

        ctx = mock.Mock(root=TMP / "repo", settings=SETTINGS)
        ctx.proxmox.get, ctx.code.read = get, lambda f: {"dns": {"id": 7}}
        plan = adopt.copy_settings(ctx, {"system": "containers"})
        plan.steps[0].do()
        saved = ctx.code.write.call_args[0][1]
        self.assertEqual(saved["dns"], {"id": 7})  # your own numbers stay
        row = {"id": 301, "address": "10.0.10.33", "cores": 2, "memory_mb": 3072, "disk_gb": 8}
        self.assertEqual(saved["omada"], {"about": rebuild.ABOUT["omada"], **row})
        # from the router: only an address it always gets
        net[0] = "name=eth0,ip=dhcp"
        ctx.fresh = lambda part: {"reservations": [{"address": "10.0.10.44"}]}
        adopt.copy_settings(ctx, {"system": "containers"}).steps[0].do()
        self.assertEqual(ctx.code.write.call_args[0][1]["omada"]["address"], "10.0.10.44")
        net[1] = "10.0.10.45/24"
        self.assertRaisesRegex(
            jobs.Stop, "address can change", adopt.copy_settings, ctx, {"system": "containers"}
        )

    def test_a_container_keeps_its_address(self):
        guest = {"vmid": 9, "name": "app", "type": "lxc", "node": "pve", "status": "running"}
        fixed = {**guest, "vmid": 8, "name": "fixed"}
        mac, now = "02:00:00:00:00:09", [{"name": "eth0", "inet": "10.0.10.44/24"}]
        ctx = mock.Mock(settings=SETTINGS, facts={})
        ctx.proxmox.get = lambda path: (
            {
                "/cluster/resources?type=vm": [guest, fixed],
                "/nodes": [{"node": "pve"}],
                "/nodes/pve/status": {"memory": {"used": 9, "total": 10}},  # too full for a new one
            }[path]
            if "/lxc/" not in path
            else (
                now
                if "interfaces" in path
                else {
                    "net0": f"hwaddr={mac.upper()},ip={'dhcp' if '/9/' in path else '10.0.10.8/24'}"
                }
            )
        )
        ctx.code.read = lambda f: {}
        net = {"subnets": {"s1": "10.0.10.0/24"}, "reservations": [], "dns_names": [], "pools": []}
        ctx.fresh = lambda part: net
        containers.keep_address(ctx, {"container": "9", "address": ""})
        _, edits, expect = ctx.code.plan.call_args[0]
        row = {"address": "10.0.10.44", "name": "app", "subnet": "s1"}
        self.assertEqual(edits, {"opnsense/reservations.json": {mac: {**row, "host": "app"}}})
        self.assertEqual({*expect.values()}, {"create"})
        self.assertEqual(len(expect), 2)
        # a website already has the name
        full = f"app.{SETTINGS['domain']}"
        net["dns_names"] = [{"name": full, "address": "10.0.10.13"}]
        plan = containers.keep_address(ctx, {"container": "9", "address": ""})
        self.assertIn("stays as it is", plan.lines[1])
        self.assertEqual(ctx.code.plan.call_args[0][1], {"opnsense/reservations.json": {mac: row}})
        # the router can hand its address to others, so it gets the next free one, or yours
        net["pools"], ctx.remote.run = ["10.0.10.40-10.0.10.99"], lambda where, command: "no"
        for wanted, gets in (("", "10.0.10.9"), ("10.0.10.30", "10.0.10.30"), ("10.0.10.44",) * 2):
            plan = containers.keep_address(ctx, {"container": "9", "address": wanted})
            edits = ctx.code.plan.call_args[0][1]
            self.assertEqual(edits["opnsense/reservations.json"][mac]["address"], gets)
            self.assertEqual("moves to" in plan.warning, gets != "10.0.10.44")
        self.assertRaisesRegex(
            jobs.Stop,
            "hands out",
            containers.keep_address,
            ctx,
            {"container": "9", "address": "10.0.10.50"},
        )
        now.clear()
        self.assertRaisesRegex(
            jobs.Stop,
            "Start it first",
            containers.keep_address,
            ctx,
            {"container": "9", "address": ""},
        )
        # reserved by hand: that stays as it is, and only the name is new
        now[:] = [{"name": "eth0", "inet": "10.0.10.44/24"}]
        net["dns_names"] = []
        net["reservations"] = [{"mac": mac, "address": "10.0.10.19", "name": "By hand"}]
        plan = containers.keep_address(ctx, {"container": "9", "address": ""})
        _, edits, expect = ctx.code.plan.call_args[0]
        row = {"address": "10.0.10.19", "name": "app", "host": "app"}
        self.assertEqual(edits["opnsense/reservations.json"], {mac: row})
        self.assertEqual([*expect], ['opnsense_unbound_host_override.device["app"]'])
        self.assertIn("reserved for app already", plan.lines[0])
        self.assertRaisesRegex(
            jobs.Stop,
            "Change it in OPNsense",
            containers.keep_address,
            ctx,
            {"container": "9", "address": "10.0.10.30"},
        )
        net["dns_names"] = [{"name": full, "address": "10.0.10.19"}]
        self.assertRaisesRegex(
            jobs.Stop,
            "Nothing to do",
            containers.keep_address,
            ctx,
            {"container": "9", "address": ""},
        )
        # a website in NPM leads to it, so it gets no name of its own
        site = {"names": ["app.example.net"], "target": "http://10.0.10.44:80", "enabled": True}
        net["dns_names"], net["reservations"], ctx.facts = [], [], {"npm": {"sites": [site]}}
        plan = containers.keep_address(ctx, {"container": "9", "address": "10.0.10.44"})
        self.assertNotIn("host", ctx.code.plan.call_args[0][1]["opnsense/reservations.json"][mac])
        self.assertIn("app.example.net reaches it through NPM", plan.lines[1])
        ctx.facts = {}
        # one that is set in Proxmox: the same address, and it stays there
        net["dns_names"], net["pools"] = [], ["10.0.10.1-10.0.10.99"]
        containers.keep_address(ctx, {"container": "8", "address": ""})
        row = ctx.code.plan.call_args[0][1]["opnsense/reservations.json"][mac]
        self.assertEqual((row["address"], row["host"]), ("10.0.10.8", "fixed"))
        self.assertRaisesRegex(
            jobs.Stop,
            "set in Proxmox",
            containers.keep_address,
            ctx,
            {"container": "8", "address": "10.0.10.30"},
        )

    def test_the_address_list_says_what_keeps_each_one(self):
        cards = {
            1: "name=eth0,hwaddr=02:00:00:00:00:01,ip=10.0.10.9/24",
            2: "name=eth0,hwaddr=02:00:00:00:00:02,ip=dhcp",
            3: "name=eth0,hwaddr=02:00:00:00:00:03,ip=dhcp",
            4: "virtio=02:00:00:00:00:04,bridge=vmbr0",
        }
        kinds = ((1, "set", "lxc"), (2, "loose", "lxc"), (3, "kept", "lxc"), (4, "vm", "qemu"))

        def get(path):
            i = int(path.split("/")[4])
            if path.endswith("config"):
                return {"net0": cards[i]}
            return [{"name": "eth0", "inet": f"10.0.10.{100 + i}/24"}]

        api = mock.Mock(get=get)
        about = {"node": "pve", "status": "running"}
        held = (("10.0.10.22", 3, "kept"), ("10.0.10.20", 4, "vm"), ("10.0.20.5", 5, "Lamp"))
        facts = {
            "opnsense": {
                "reservations": [
                    {"address": a, "mac": f"02:00:00:00:00:0{i}", "name": n} for a, i, n in held
                ],
                "dns_names": [{"name": "set.example.net", "address": "10.0.10.9"}],
            },
            "proxmox": {
                "guests": [
                    {
                        "id": i,
                        "name": n,
                        "kind": "VM" if t == "qemu" else "LXC",
                        **collect.card(api, {"vmid": i, "type": t, **about}),
                    }
                    for i, n, t in kinds
                ]
            },
        }
        rows = page.reservations(facts, SETTINGS).split("<tr>")[2:]
        expected = (
            ("10.0.10.9<", "set.example.net", "Set in Proxmox", 'data-keep="1"'),
            ("10.0.10.20<", "vm", "Reserved"),
            ("10.0.10.22<", "Now 10.0.10.103, until it restarts", ">Add a DNS name<"),
            ("10.0.10.102<", "Can change", 'data-keep="2"'),
            ("10.0.20.5<", "Lamp", "Reserved"),
        )
        for row, has in zip(rows, expected, strict=True):
            for part in has:
                self.assertIn(part, row)
        self.assertEqual("".join(rows).count("data-keep"), 3)
        # a website in NPM leads to one, and one has many names
        site = {"names": ["app.example.net"], "target": "http://10.0.10.22:80", "enabled": True}
        facts["npm"] = {"sites": [site, {**site, "names": ["off.example.net"], "enabled": False}]}
        facts["opnsense"]["dns_names"] += [
            {"name": f"s{i}.example.net", "address": "10.0.10.20"} for i in range(14)
        ]
        shown = page.reservations(facts, SETTINGS)
        self.assertEqual(shown.count("data-keep"), 2)
        self.assertIn("Through NPM: ", shown)
        self.assertNotIn("off.example.net", shown)
        self.assertIn("<summary>14 names</summary>", shown)
        self.assertIn("s13.example.net", shown)
        api.get = mock.Mock(side_effect=clients.ApiError("moving"))
        self.assertEqual(collect.card(api, {"vmid": 1, "type": "lxc", **about}), {})
        # facts from before the update
        facts["proxmox"]["guests"] = [{"id": 1, "name": "set", "kind": "LXC"}]
        self.assertNotIn("data-keep", page.reservations(facts, SETTINGS))

    def test_nothing_made_by_hand_is_deleted(self):
        code = jobs.Code(TMP / "repo", TMP / "state", SETTINGS, {})
        for address, stops in (("opnsense_interfaces_vlan.iot", True), ('m.c["a"].this', False)):
            row = {"address": address, "change": {"actions": ["delete"], "before": {}}}
            out = mock.Mock(stdout=json.dumps({"resource_changes": [row]}))
            with self.subTest(address), mock.patch.object(code, "tofu", return_value=out):
                if stops:
                    self.assertRaisesRegex(clients.ApiError, "made by hand", code.plan, "opnsense")
                else:
                    plan = code.plan("opnsense")
                    self.assertEqual(plan.changes, {address: "delete"})
                    plan.discard()
        self.assertEqual([*(TMP / "state/plans").iterdir()], [])

    def match(self, plans, lost=(), wifi_says="Omada already matches the code"):
        ctx = mock.Mock(settings=SETTINGS)
        app = {"app": {"id": 209, "node": "one"}}
        ctx.code.read = lambda f: copy.deepcopy(app) if f == containers.FILE else {}
        ctx.proxmox.get = lambda path: [{"vmid": 209, "node": "two"}]

        def plan(part):
            if part == "proxmox":  # one that was moved by hand must not look gone
                ctx.code.move.assert_called_with({209: "two"})
            changes = plans[part].pop(0)
            if isinstance(changes, Exception):
                raise changes
            return mock.Mock(changes=changes, text=part, apply=lambda: f"applied {part}")

        ctx.code.plan = plan
        same = lambda c, v: (_ for _ in ()).throw(jobs.Stop("Tailscale already matches the code"))
        air = lambda c, v: (_ for _ in ()).throw(jobs.Stop(wifi_says))
        with (
            mock.patch.object(adopt, "lost", lambda c: list(lost)),
            mock.patch.object(tailnet, "match_policy", same),
            mock.patch.object(wifi, "match_wifi", air),
            mock.patch.object(
                house, "match_house", mock.Mock(side_effect=jobs.Stop("It already matches"))
            ),
        ):
            return adopt.match_all(ctx, {})

    def test_everything_is_checked_and_put_back(self):
        self.assertRaisesRegex(
            jobs.Stop, "Everything matches", self.match, {"opnsense": [{}], "proxmox": [{}]}
        )
        vlan = {"opnsense_interfaces_vlan.iot": "create"}
        plan = self.match({"opnsense": [vlan, vlan], "proxmox": [clients.ApiError("off")]})
        self.assertEqual(plan.lines, ["OPNsense: create VLAN iot", "Proxmox was not checked: off"])
        self.assertEqual(plan.steps[0].do(), "applied opnsense")
        more = {**vlan, "opnsense_kea_dhcpv4_subnet.x": "update"}
        plan = self.match({"opnsense": [vlan, more], "proxmox": [{}]})
        self.assertRaisesRegex(jobs.Stop, "after the preview", plan.steps[0].do)
        # a lost container is rebuilt with its data, not only created
        gone = {containers.address("dns"): "create"}
        plan = self.match({"opnsense": [{}], "proxmox": [gone]}, ["dns"])
        self.assertEqual(
            [s.label for s in plan.steps], ["Rebuild dns", "Check that every container is back"]
        )

    def test_one_failed_rebuild_does_not_stop_the_rest(self):
        plan, did = self.match({"opnsense": [{}], "proxmox": [{}]}, ["dns", "omada"]), []

        def whole(ctx, name):
            if name == "dns":
                raise clients.ApiError("no internet")
            did.append(name)

        with mock.patch.object(adopt, "whole", whole):
            for step in plan.steps[:-1]:
                step.do()
        self.assertEqual(did, ["omada"])
        self.assertRaisesRegex(jobs.Stop, "dns is not back: no internet", plan.steps[-1].do)

    def test_a_rebuild_that_fails_cleans_up(self):
        did = []

        def fail():
            raise clients.ApiError("no internet")

        steps = [
            jobs.Step("Create it", lambda: did.append("made"), lambda: did.append("removed")),
            jobs.Step("Follow the recipe", fail),
        ]
        with mock.patch.object(rebuild, "rebuild", lambda c, v: jobs.Plan([], steps)):
            self.assertRaisesRegex(clients.ApiError, "no internet", adopt.whole, None, "dns")
        self.assertEqual(did, ["made", "removed"])
        with self.assertRaisesRegex(jobs.Stop, "no internet. Cleaning up .* too: no internet"):
            jobs.together([jobs.Step("Keep it", lambda: None, fail), *steps])
        self.assertEqual(did, ["made", "removed"] * 2)  # one that can't go back keeps none of them

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Helper | ###
### ---------- ###
# The helper on the Proxmox host.
class Helper(unittest.TestCase):
    def ask(self, command, stdin="", fails=False):
        r = subprocess.run(
            [TMP / "repo/remote/lab-remote"],
            input=stdin,
            text=True,
            capture_output=True,
            env={**os.environ, "SSH_ORIGINAL_COMMAND": command},
        )
        self.assertEqual(bool(r.returncode), fails, r.stderr)
        return r.stdout

    def setUp(self):
        shutil.rmtree(TMP / "ct", ignore_errors=True)
        for ct in ("104", "105", "106", "206"):
            (TMP / "ct" / ct).mkdir(parents=True)
            (TMP / "ct" / ct / "data").write_text("old")
        self.names, self.tiles = (
            TMP / "ct/104/etc/dns-sync/names.ini",
            TMP / "ct/206/opt/homepage/config/services.yaml",
        )
        for p in (self.names, self.tiles):
            p.parent.mkdir(parents=True)
        self.names.write_text("# keep\n02:00:00:00:00:01 = A | One")
        self.tiles.write_text("- Mine:\n    - X:\n        href: y\n")

    def test_refuses_anything_else(self):
        for c in (
            "",
            "bash",
            "dns name-get x",
            "proxmox snapshot 206; reboot",
            "proxmox snapshot 206\nreboot",
            "proxmox status 106 ",
            "proxmox in-use $(id)",
            "homepage tiles a b",
            "homekit add zzzz",
            "proxmox start update main",
            "proxmox start reboot",
            "proxmox ended ../x",
        ):
            self.ask(c, fails=True)
        self.ask("proxmox upgrade 106", fails=True)
        self.ask("proxmox upgrade 100", fails=True)

    def test_set_up_only_reaches_containers_the_page_built(self):
        self.ask("proxmox setup-debian 104", fails=True)
        (TMP / "ct/208").mkdir()
        (TMP / "ct/208/pool").touch()
        (TMP / "ct/208/data").write_text("old")
        self.ask("proxmox setup-debian 208")
        self.assertNotIn("docker", (TMP / "ct/log").read_text())
        self.assertIn("2.26.1", self.ask("proxmox setup-docker 208"))
        self.assertIn("ran check", self.ask("proxmox recipe 208 check", "echo ran $1"))
        for c in (
            "proxmox recipe 104 install",
            "proxmox restore 104 dns",
            "proxmox recipe 208 other",
            "proxmox source 104 dns",
            "proxmox source 208 ../x",
            "proxmox restore 208 ../x",
            "proxmox contents 208; id",
        ):
            self.ask(c, "echo ran > " + str(TMP / "bad"), fails=True)
        self.assertFalse((TMP / "bad").exists())

    def test_the_files_people_write_in_home_assistant(self):
        top = TMP / "ct/config"
        (top / "packages").mkdir(parents=True)
        text = "a: 1\r\n# Küche – “x”\nb: '$(id) \\n %s'"  # and no new line at the end
        for name in ("configuration.yaml", "secrets.yaml", "hk_pin.py"):
            (top / name).write_text(name)
        self.ask("house put packages/tv.yaml", text)
        want = {
            "configuration.yaml": "configuration.yaml",
            "hk_pin.py": "hk_pin.py",
            "packages/tv.yaml": text,
        }
        for letters in ("latin-1", "utf-8"):
            with mock.patch.dict(os.environ, QMSAYS=letters):
                self.assertEqual(json.loads(self.ask("house files")), want)
        self.ask("house drop packages/tv.yaml")
        self.assertEqual(os.listdir(top / "packages"), [])
        for c in ("put secrets.yaml", "put packages/../x.yaml", "drop ../x.py", "put /etc/x.py"):
            self.ask("house " + c, "x", fails=True)

    def test_the_only_vms_it_may_snapshot(self):
        for vm in ("100", "102", "107"):
            (TMP / "ct/vm" / vm).mkdir(parents=True)
            (TMP / "ct/vm" / vm / "data").write_text("old")
        for vm in ("100", "102"):  # the firewall and Home Assistant
            here = TMP / "ct/vm" / vm
            self.ask(f"proxmox snapshot {vm}")
            (here / "data").write_text("broken")
            self.ask(f"proxmox rollback {vm}")
            self.assertEqual(
                (
                    (here / "data").read_text(),
                    (here / "snap").exists(),
                    (here / "down").exists(),
                ),
                ("old", False, False),
            )
        for c in (
            "snapshot 107",
            "rollback 107",
            "keep 107",
            "upgrade 100",
            "upgrade 102",
            "app-update 100",
            "opnsense new",
            "opnsense new real; id",
            "app 101 ../x",
        ):
            self.ask("proxmox " + c, fails=True)

    def test_starts_an_update_or_a_backup_and_nothing_else(self):
        with tempfile.TemporaryDirectory() as logs, mock.patch.dict(os.environ, LAB_LOGS=logs):
            self.assertEqual(self.ask("proxmox ended update"), "")
            self.ask("proxmox start update")
            self.assertEqual(self.ask("proxmox ended update"), "ran update\nexit 0\n")
            asked = (TMP / "ct/unit").read_text().splitlines()
            self.assertIn("--unit=lab-update", asked)
            self.assertIn("--setenv=CTID=106", asked)
            with mock.patch.dict(os.environ, FAKE_EXIT="1"):
                self.ask("proxmox start backup")
            self.assertEqual(self.ask("proxmox ended backup"), "ran backup\nexit 1\n")
            self.ask("proxmox start stick make usb-Stick_1-0:0")
            args = ["make", "/dev/disk/by-id/usb-Stick_1-0:0", "yes"]
            self.assertEqual((TMP / "ct/unit").read_text().splitlines()[-4:], ["stick", *args])
            self.ask("proxmox start stick refresh")
            for c in ("make /dev/sda", "make ata-Disk_1", "make usb-../../sda", "make usb-a yes"):
                self.ask(f"proxmox start stick {c}", fails=True)
            (TMP / "ct/busy").touch()
            self.ask("proxmox start update", fails=True)

    def test_runs_where_the_guest_is(self):
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bin", "real", "pve"):
            (d / folder).mkdir()
        for name in ("pct", "on-host"):
            (d / "bin" / name).symlink_to(TMP / "repo/remote/any-host")
        for name in ("pct", "ssh"):  # both only say how they were called
            (d / "real" / name).write_text(f'#!/bin/sh\necho "{name} $*"\nexit 3\n')
            (d / "real" / name).chmod(0o755)
        here = socket.gethostname().split(".")[0]
        ids = {"104": {"node": here}, "106": {"node": "two"}}
        (d / "pve/.vmlist").write_text(json.dumps({"ids": ids}))
        (d / "pve/.members").write_text(json.dumps({"nodelist": {"two": {"ip": "10.0.10.6"}}}))

        def ask(name, *args):
            env = {**os.environ, "LAB_PVE": str(d / "pve")}
            env["PATH"] = f"{d}/bin:{d}/real:{os.environ['PATH']}"
            r = subprocess.run([d / "bin" / name, *args], env=env, text=True, capture_output=True)
            return r.returncode, r.stdout.strip() or r.stderr.strip()

        self.assertEqual(ask("pct", "exec", "104", "--", "a b"), (3, "pct exec 104 -- a b"))
        self.assertEqual(ask("pct", "status", "999"), (3, "pct status 999"))
        code, said = ask("pct", "exec", "106", "--", "sh", "-c", "a; b 'c'")
        self.assertEqual((code, said.startswith("ssh -T")), (3, True))
        end = """root@10.0.10.6 pct exec 106 -- sh -c 'a; b '"'"'c'"'"''"""
        self.assertTrue(said.endswith(end), said)
        self.assertTrue(ask("on-host", "two", "uname", "-r")[1].endswith("root@10.0.10.6 uname -r"))
        self.assertEqual(ask("on-host", "three", "uname"), (1, "Proxmox has no host named three"))

    # A new server asks which hosts of the last backup still answer.
    def test_knows_which_hosts_are_gone(self):
        spec = importlib.util.spec_from_file_location("hosts", TMP / "repo/rebuild/hosts.py")
        hosts = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hosts)
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.dict(os.environ, {"STATE_PASSPHRASE": "made-up"}))
        both = "nodelist {\n  node {\n    name: one\n    nodeid: 1\n    quorum_votes: 2\n  }\n"
        both += "  node {\n    name: two\n    nodeid: 2\n    quorum_votes: 1\n  }\n}\n"

        def host(name, age, last, wan=False, cluster=""):
            nets = "auto lo\niface lo inet loopback\n\nauto vmbr0\niface vmbr0 inet static\n"
            nets += f"\taddress 10.0.10.{last}/24\n\tgateway 10.0.10.1\n"
            nets += "\niface vmbr1 inet manual\n\tbridge-ports enp2s0\n" if wan else ""
            files = {"etc/network/interfaces": nets, "etc/pve/corosync.conf": cluster}
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode="w:gz") as tar:
                for n, text in files.items():
                    if text:
                        info = tarfile.TarInfo(n)
                        info.size = len(text)
                        tar.addfile(info, io.BytesIO(text.encode()))
            path = d / f"proxmox-{name}.tgz.enc"
            cipher = ["-aes-256-cbc", "-pbkdf2", "-iter", "600000", "-pass", "env:STATE_PASSPHRASE"]
            subprocess.run(
                ["openssl", "enc", *cipher, "-out", path], input=out.getvalue(), check=True
            )
            os.utime(path, (1000 - age, 1000 - age))

        known = lambda: hosts.known(d, "vmbr0", "vmbr1")
        self.assertEqual(known(), [])
        host("one", 5, 5, wan=True)
        one = ("one", "10.0.10.5/24", "10.0.10.1", "yes")
        self.assertEqual(known(), [(*one, 1)])
        # A host that left keeps its file, but the newest one says who belongs.
        host("former", 90, 9)
        self.assertEqual(known(), [(*one, 1)])
        host("one", 1, 5, wan=True, cluster=both)
        host("two", 40, 6, cluster=both)
        self.assertEqual(known(), [(*one, 2), ("two", "10.0.10.6/24", "10.0.10.1", "no", 1)])

        # Only a real answer counts: not a question, and not one from this server itself.
        me, other = b"\2\0\0\0\0\1", b"\2\0\0\0\0\2"
        frame = lambda op, mac, last: (
            b"\0" * 12 + b"\x08\x06" + b"\0" * 6 + bytes([0, op]) + mac + bytes([10, 0, 10, last])
        )
        port = mock.MagicMock()
        port.__enter__.return_value = port
        port.getsockname.return_value = ("eth0", 0, 0, 0, me)
        frames = [frame(1, other, 6), frame(2, me, 6), b"short", frame(2, other, 5)]
        port.recv.side_effect = lambda n: frames.pop(0) if frames else time.sleep(0.01) or b""
        fake = mock.Mock(wraps=socket, AF_PACKET=17, SOCK_RAW=3, TimeoutError=TimeoutError)
        fake.socket = lambda *a: port
        with mock.patch.object(hosts, "socket", fake):
            self.assertEqual(hosts.answers("eth0", ["10.0.10.5", "10.0.10.6"], 0.2), {"10.0.10.5"})
        self.assertEqual(len(port.send.call_args_list[0][0][0]), 42)

    def test_asks_every_place_restic_backs_up_to(self):
        d = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = d / ".local/share/backrest"
        data.mkdir(parents=True)
        (data / "restic-0.18").write_text("""#!/bin/sh
case "$RESTIC_REPOSITORY $RESTIC_PASSWORD $EXTRA $*" in
    "rclone:cloud:x it's; one "*" --limit-upload 9 snapshots "*)
        echo '[{"id":"a","time":"2026-12-28T02:00:00.123456789Z","paths":["/srv/syncthing"]},' \
            '{"id":"b","time":"2026-12-28T03:00:00Z","paths":["/other"]}]' ;;
    *" ls a /srv/syncthing/InfraBackup") echo '{"struct_type":"snapshot"}'
        echo '{"name":"infra-backup.tgz","mtime":"2026-12-28T01:30:00Z"}' ;;
    "/mnt/usb "*) echo "Fatal: no such disk" >&2; exit 1 ;;
    *) echo "[]" ;;
esac
""")
        (data / "restic-0.18").chmod(0o755)
        first = {"id": "onedrive", "uri": "rclone:cloud:x", "password": "it's; one"}
        first |= {"env": ["EXTRA=yes"], "flags": ["--limit-upload 9"]}
        rest = [{"id": "usb", "uri": "/mnt/usb"}, {"id": "new", "uri": "s3:x"}]
        config = json.dumps({"repos": [first, *rest]})
        loader = importlib.machinery.SourceFileLoader("remote", str(TMP / "repo/remote/lab-remote"))
        remote = importlib.util.module_from_spec(importlib.util.spec_from_loader("remote", loader))
        loader.exec_module(remote)
        asked = []

        def inside(ct, *cmd, stdin=None):
            asked.append(" ".join(cmd))
            if cmd[:2] == ("sh", "-c"):
                return f"HOME={d}\0PATH={os.environ['PATH']}\0"
            return config if cmd[0] == "cat" else remote.run(*cmd, stdin=stdin)

        out = io.StringIO()
        with mock.patch.object(remote, "inside", inside), contextlib.redirect_stdout(out):
            remote.offsite()
        self.assertEqual(
            [json.loads(line) for line in out.getvalue().splitlines()],
            [
                {"id": "onedrive", "at": 1798426800, "code": 1798421400, "error": ""},
                {"id": "usb", "at": 0, "code": 0, "error": "Fatal: no such disk"},
                {"id": "new", "at": 0, "code": 0, "error": ""},
            ],
        )
        self.assertIn(f"cat {d}/.config/backrest/config.json", asked)
        self.assertNotIn("it's", "".join(asked))  # no password on a command line

    def test_copy_into_a_container(self):
        d = pathlib.Path(tempfile.mkdtemp())
        (d / "from").mkdir()
        (d / "from/file").write_text("x")
        (d / "to").mkdir()
        (d / "pct").write_text('#!/bin/sh\nshift 3\nexec "$@"\n')
        (d / "pct").chmod(0o755)
        loader = importlib.machinery.SourceFileLoader("remote", str(TMP / "repo/remote/lab-remote"))
        remote = importlib.util.module_from_spec(importlib.util.spec_from_loader("remote", loader))
        loader.exec_module(remote)
        # So much padding that the sender fails if nobody reads it.
        send = ["tar", "-b", "400", "-C", str(d / "from"), "-cf", "-", "file"]
        with mock.patch.dict(os.environ, {"PATH": f"{d}:{os.environ['PATH']}"}):
            self.assertEqual(remote.stream(send, "1", "tar", "-C", d / "to", "-xvf", "-"), "file\n")
            for bad, get in ((["false"], "cat"), (send, "false"), (["echo", "x"], "tar")):
                with self.assertRaises(SystemExit):
                    remote.stream(bad, "1", get, *(["-xf", "-"] if get == "tar" else []))
        self.assertEqual((d / "to/file").read_text(), "x")

    def test_the_usb_sticks_of_a_host(self):
        loader = importlib.machinery.SourceFileLoader("remote", str(TMP / "repo/remote/lab-remote"))
        remote = importlib.util.module_from_spec(importlib.util.spec_from_loader("remote", loader))
        loader.exec_module(remote)
        disk = {
            "type": "disk",
            "size": " 8G",
            "model": "Stick ",
            "label": "PVE",
            "mountpoint": None,
        }
        part = {"type": "part", "size": "6G", "model": None, "label": "LAB", "mountpoint": None}
        # As lsblk prints it without names: the partitions are beside the disk, not in it.
        found = {
            "usb-Done": [disk, part],
            "usb-Empty": [disk],
            "usb-In_use": [disk, part | {"mountpoint": "/mnt"}],
        }
        run = lambda *cmd: json.dumps({"blockdevices": found[cmd[-1].rsplit("/", 1)[1]]})
        with (
            mock.patch.object(remote, "run", run),
            mock.patch.object(remote.os.path, "isdir", return_value=True),
            mock.patch.object(
                remote.os, "listdir", return_value=[*found, "usb-Done-part1", "ata-x"]
            ),
            contextlib.redirect_stdout(io.StringIO()) as out,
        ):
            remote.sticks()
        self.assertEqual(
            [(r["id"], r["title"], r["ready"]) for r in json.loads(out.getvalue())],
            [("usb-Done", "Stick, 8G", True), ("usb-Empty", "Stick, 8G", False)],
        )

    def test_syncthings_folders_come_back_once(self):
        loader = importlib.machinery.SourceFileLoader("remote", str(TMP / "repo/remote/lab-remote"))
        remote = importlib.util.module_from_spec(importlib.util.spec_from_loader("remote", loader))
        loader.exec_module(remote)
        note, asked, broken = [None], [], [True]
        since = "1798426800"  # 2026-12-28 03:00
        made = lambda i, t: {"id": i, "time": f"2026-12-{t}:00:00Z", "paths": ["/srv/syncthing"]}

        def inside(ct, *cmd, stdin=None):
            if cmd[0] == "cat":
                return note[0]
            if cmd[0] == "rm":
                note[0] = None
            elif stdin is not None:
                note[0] = stdin
            return since if note[0] is not None else ""

        def restic(env, repo, *args, limit=150):
            asked.append(args)
            if args[0] == "snapshots":
                return json.dumps(
                    [made("old", "27T02"), made("last", "28T02"), made("half", "29T02")]
                )
            if broken[0]:
                sys.exit("connection lost")

        def refill():
            asked.clear()
            with contextlib.redirect_stdout(io.StringIO()) as out:
                remote.refill()
            return out.getvalue()

        patches = {"inside": inside, "restic": restic, "places": lambda: ({}, [{"id": "cloud"}])}
        with mock.patch.multiple(remote, **patches):
            self.assertIn("there already", refill())  # in use: nothing is touched
            self.assertEqual(asked, [])
            note[0] = ""
            self.assertRaisesRegex(SystemExit, "connection lost", refill)
            self.assertEqual(note[0], "cloud last")  # not the one made while it was empty
            broken[0] = False
            self.assertIn("back from cloud", refill())
            self.assertEqual({a[1] for a in asked}, {"last:/srv/syncthing"})
            self.assertEqual([a[4] for a in asked], ["--exclude", "--include"])  # markers last
            self.assertIn("there already", refill())

    def test_only_one_key_gets_into_the_host(self):
        line = next(
            l.strip().removesuffix(')"')
            for l in (HERE.parent / "bootstrap/install.sh").read_text().splitlines()
            if "awk '$1 == \"ssh-ed25519" in l
        )
        key = "ssh-ed25519 AAAAC3Nz+/abc="
        for text in (f"{key} lab@infra\n", f"{key}\nssh-ed25519 BBBB evil\n", f"x\n{key}\n"):
            r = subprocess.run(["bash", "-c", line], input=text, text=True, capture_output=True)
            self.assertEqual(r.stdout, key + "\n")

    def test_names(self):
        self.ask("dns name-set", "02:00:00:00:00:02 = B | Two\n")
        self.ask("dns name-set", "02:00:00:00:00:01 = A | Uno ; one.a\n")
        self.assertEqual(
            self.names.read_text(),
            "# keep\n02:00:00:00:00:01 = A | Uno ; one.a\n02:00:00:00:00:02 = B | Two\n",
        )
        self.assertEqual(
            self.ask("dns name-get 02:00:00:00:00:01").strip(),
            "02:00:00:00:00:01 = A | Uno ; one.a",
        )
        self.ask("dns name-remove 02:00:00:00:00:02")
        self.assertNotIn("Two", self.names.read_text())
        for bad in ("junk\n", "02:00:00:00:00:02 = Two\n", "02:00:00:00:00:02 = B | T#wo\n", ""):
            self.ask("dns name-set", bad, fails=True)

    def test_tiles(self):
        before = self.tiles.read_text()
        self.ask("homepage tiles example.net", '"photos"\t"Photos & \\"more\\""\t"Pictures"\n')
        import yaml

        self.assertEqual(
            yaml.safe_load(self.tiles.read_text())[1],
            {
                "Lab sites": [
                    {
                        'Photos & "more"': {
                            "href": "https://photos.example.net",
                            "description": "Pictures",
                        }
                    }
                ]
            },
        )
        self.ask("homepage tiles example.net", "")
        self.assertEqual(self.tiles.read_text(), before)
        self.ask("homepage tiles example.net", '"x"\t"a\n- evil: 1"\t"b"\n', fails=True)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Page | ###
### -------- ###
# Signing in, and what the page gives away before that.
class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = copy.deepcopy(SETTINGS)
        s["page"].update(allow_from=["127.0.0.1"])
        (TMP / "repo/config/settings.json").write_text(json.dumps(s))
        (TMP / "secrets.json").write_text(
            json.dumps({"page_password": people.hash_password("correct horse battery")})
        )
        for k, v in good().items():
            (TMP / f"repo/facts/{k}.json").parent.mkdir(exist_ok=True)
        (TMP / "repo/facts/opnsense.json").write_text(json.dumps(good()["opnsense"]))
        server.Handler.lab = labs.Lab(poll=0.01)
        server.Handler.log_message = lambda *a: None
        cls.http = server.http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.http.server_close)
        cls.addClassCleanup(cls.http.shutdown)

    def call(self, method, path, body=None, host="lab.example.net", **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request(
            method,
            path,
            json.dumps(body) if body is not None else None,
            {
                "Host": host,
                **({"Content-Type": "application/json"} if body is not None else {}),
                **headers,
            },
        )
        r = c.getresponse()
        return r.status, r.read().decode(), r.headers

    def sign_in(self):
        people.failures.clear()
        cookie = self.call("POST", "/api/login", {"password": "correct horse battery"})[2][
            "Set-Cookie"
        ]
        for part in ("HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(part, cookie)
        cookie = cookie.split(";")[0]
        csrf = (
            self.call("GET", "/", Cookie=cookie)[1].split('name="csrf" content="')[1].split('"')[0]
        )
        return {"Cookie": cookie, "X-Csrf": csrf}

    def test_nothing_without_signing_in(self):
        self.assertNotIn("10.0", self.call("GET", "/")[1])
        for path in (
            "/api/state",
            "/api/live",
            "/api/push",
            "/api/runs/x",
            "/app/server.py",
            "/static/../server.py",
            "/static/%2e%2e/server.py",
        ):
            self.assertEqual(self.call("GET", path)[0], 401, path)
        self.assertEqual(json.loads(self.call("GET", "/app.json")[1])["display"], "standalone")
        self.assertIn("javascript", self.call("GET", "/sw.js")[2]["Content-Type"])
        for path in ("/api/check", "/api/push", "/api/apply", "/api/jobs/update-ha", "/api/logout"):
            self.assertEqual(self.call("POST", path, {})[0], 401, path)

    def test_only_through_its_own_address(self):
        self.assertEqual(self.call("GET", "/", host="evil.example")[0], 403)
        settings = labs.load(TMP / "repo/config/settings.json", {})
        blocked = copy.deepcopy(settings)
        blocked["page"]["allow_from"] = ["10.0.10.13"]
        labs.save(TMP / "repo/config/settings.json", blocked)
        self.addCleanup(labs.save, TMP / "repo/config/settings.json", settings)
        self.assertEqual(self.call("GET", "/")[0], 403)

    def test_other_sites_cannot_start_a_job(self):
        ok = self.sign_in()
        self.assertEqual(self.call("POST", "/api/check", {}, Cookie=ok["Cookie"])[0], 403)
        self.assertEqual(self.call("POST", "/api/check", {}, **{**ok, "X-Csrf": "x"})[0], 403)
        self.assertEqual(
            self.call("POST", "/api/check", {}, **{**ok, "Content-Type": "text/plain"})[0], 400
        )
        self.assertEqual(self.call("POST", "/api/apply", {"key": "guess"}, **ok)[0], 409)

    def test_lockout_and_sign_out(self):
        ok = self.sign_in()
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 200)
        for _ in range(5):
            self.assertEqual(
                self.call("POST", "/api/login", {"password": "wrong"})[1],
                '{"error": "Wrong password"}',
            )
        self.assertIn(
            "five minutes",
            self.call("POST", "/api/login", {"password": "correct horse battery"})[1],
        )
        self.call("POST", "/api/logout", {}, **ok)
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 401)

    # Someone with a login of their own, and signed in with it.
    def person(self, name, kind):
        lab = server.Handler.lab
        self.addCleanup(people.write, lab.state, people.read(lab.state))
        ctx, job = lab.context(), jobs.JOBS["set-person"]
        v = {"person": name, "kind": kind, "password": f"{name} has a password"}
        for step in job.plan(ctx, jobs.clean(job, v, ctx)).steps:
            step.do()
        people.failures.clear()
        said = self.call("POST", "/api/login", {"name": name.upper(), "password": v["password"]})
        cookie = said[2]["Set-Cookie"].split(";")[0]
        page = self.call("GET", "/", Cookie=cookie)[1]
        return {
            "Cookie": cookie,
            "X-Csrf": page.split('name="csrf" content="')[1].split('"')[0],
        }, page

    def test_family_gets_nothing_but_its_own_list(self):
        ok, page = self.person("Anna", "family")
        for hidden in ("10.0", "job-list", "set-up", "Settings", "more.js"):
            self.assertNotIn(hidden, page)
        source = (HERE.parent / "app/server.py").read_text()
        every = set(re.findall(r'"(/api/[a-z/]+)"', source))
        self.assertGreater(len(every), 20)
        may = {"/api/state", "/api/live", "/api/previews/", "/api/runs/"}
        for path in every - may | {"/api/dashboards/x", "/api/nothing"}:
            self.assertEqual(self.call("GET", path, **ok)[0], 403, path)
        may = {"/api/login", "/api/logout", "/api/password", "/api/lights/off", "/api/apply"}
        for path in every - may | {"/api/dashboards/x", "/api/runs/x/undo"}:
            self.assertEqual(self.call("POST", path, {}, **ok)[0], 403, path)
        self.assertEqual(self.call("POST", "/api/apply", {"key": "guess"}, **ok)[0], 409)
        for job in jobs.JOBS.keys() - people.JOBS.keys():
            self.assertEqual(self.call("POST", f"/api/jobs/{job}", {}, **ok)[0], 403, job)
        state = json.loads(self.call("GET", "/api/state", **ok)[1])
        self.assertEqual(set(state), {"jobs", "runs", "extra"})
        self.assertLessEqual({j["id"] for j in state["jobs"]}, set(people.JOBS))
        unblock = next(j for j in state["jobs"] if j["id"] == "unblock")
        self.assertEqual([f["name"] for f in unblock["fields"]], ["domain"])
        lab, asked = server.Handler.lab, []
        with mock.patch.object(lab, "preview_later", lambda *a: asked.append(a) or "t"):
            v = {"domain": "a.example.com", "how_long": "good"}
            self.assertEqual(self.call("POST", "/api/jobs/unblock", v, **ok)[0], 200)
        self.assertEqual(asked, [("unblock", {**v, "how_long": "hour"}, "Anna")])

    def test_family_sees_only_its_own_jobs(self):
        ok, _ = self.person("Anna", "family")
        lab = server.Handler.lab
        run = {"title": "x", "at": 1, "state": "failed", "lines": [], "steps": [], "job": "x"}
        for i, by in (("20260101-000000-aa", "Anna"), ("20260101-000000-bb", "")):
            lab.save_run({**run, "id": i, "by": by})
            self.addCleanup((lab.state / f"runs/{i}.json").unlink)
        self.assertEqual(self.call("GET", "/api/runs/20260101-000000-aa", **ok)[0], 200)
        self.assertEqual(self.call("GET", "/api/runs/20260101-000000-bb", **ok)[0], 404)
        self.assertEqual(
            self.call("POST", "/api/runs/20260101-000000-bb/dismiss", {}, **ok)[0], 403
        )
        state = json.loads(self.call("GET", "/api/state", **ok)[1])
        self.assertEqual([r["by"] for r in state["runs"]], ["Anna"])
        lab.previews = {"mine": {"state": "ready", "by": "Anna", "detail": "all of it"}}
        self.assertEqual(json.loads(self.call("GET", "/api/previews/mine", **ok)[1])["detail"], "")
        lab.previews = {"other": {"state": "ready", "by": ""}}
        self.assertIn("replaced", self.call("GET", "/api/previews/other", **ok)[1])
        lab.plans["k"] = (mock.Mock(), mock.Mock(), labs.now(), "")
        self.addCleanup(lab.plans.clear)
        self.assertIn("replaced", self.call("POST", "/api/apply", {"key": "k"}, **ok)[1])

    def test_a_removed_or_changed_login_ends_at_once(self):
        ok, page = self.person("Ben", "manager")
        self.assertIn('id="setup"', page)
        self.assertEqual(json.loads(self.call("GET", "/api/people", **ok)[1])[-1]["name"], "Ben")
        self.assertNotIn("password", self.call("GET", "/api/people", **ok)[1])
        ctx = server.Handler.lab.context()
        plan = people.set_person(ctx, {"person": "ben", "kind": "family", "password": ""})
        self.assertEqual(plan.lines[0], "Change the login of Ben")
        plan.steps[0].do()
        self.assertEqual(self.call("GET", "/api/people", **ok)[0], 403)  # without signing in again
        new = {"person": "Ben", "kind": "family", "password": "another password"}
        change = people.set_person(ctx, new).steps[0]
        change.do()
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 401)
        change.undo()
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 200)
        people.remove_person(ctx, {"person": "Ben"}).steps[0].do()
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 401)
        file = server.Handler.lab.state / "people.json"
        self.assertEqual(file.stat().st_mode & 0o777, 0o600)
        for name in ("lab", "Manager"):
            self.assertRaises(jobs.Stop, people.set_person, ctx, {**new, "person": name})
        self.assertRaises(jobs.Stop, people.set_person, ctx, {**new, "password": ""})

    def test_someone_changes_their_own_password(self):
        ok, page = self.person("Anna", "family")
        self.assertIn('id="own-password"', page)
        old, new = "Anna has a password", "something longer"
        log_in = lambda p: self.call("POST", "/api/login", {"name": "anna", "password": p})
        other = {"Cookie": log_in(old)[2]["Set-Cookie"].split(";")[0]}
        change = lambda a, b, who=ok: self.call(
            "POST", "/api/password", {"old": a, "new": b}, **who
        )
        self.assertIn("10 characters", change(old, "short")[1])
        self.assertIn("not right", change("guess", new)[1])
        self.assertEqual(log_in(old)[0], 200)
        self.assertEqual(change(old, new)[0], 200)
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 200)
        self.assertEqual(self.call("GET", "/api/state", **other)[0], 401)
        self.assertEqual((log_in(old)[0], log_in(new)[0]), (409, 200))
        self.assertEqual(people.read(server.Handler.lab.state)["Anna"]["kind"], "family")
        for _ in range(5):
            change("guess", new)
        self.assertIn("five minutes", change(new, old)[1])
        main = self.sign_in()
        self.assertNotIn('id="own-password"', self.call("GET", "/", **main)[1])
        self.assertIn("lab setup", change("correct horse battery", new, main)[1])

    def test_wrong_guesses_for_one_name_do_not_lock_the_others(self):
        self.person("Anna", "family")
        for name in ("Anna", "Nobody"):
            for _ in range(5):
                said = self.call("POST", "/api/login", {"name": name, "password": "wrong"})[1]
                self.assertIn("Wrong name or password", said)
            said = self.call("POST", "/api/login", {"name": name, "password": "x"})[1]
            self.assertIn("five minutes", said)
        said = self.call("POST", "/api/login", {"name": "", "password": "correct horse battery"})
        self.assertEqual(said[0], 200)

    def test_the_family_numbers_have_no_secrets(self):
        parts = {
            "internet": {"data": {"ms": 9}},
            "firewall": {"error": "secret reason"},
            "wifi": {
                "data": {
                    **dict.fromkeys(("wireless", "wired", "six"), 1),
                    "clients": ["secret"],
                    "load": ["secret"],
                    "devices": [{"name": "Attic", "up": True, "mac": "secret"}],
                }
            },
            "house": {"data": {"lights": [], "printers": [], "doors": ["secret"], "silent": []}},
            "minecraft": {"data": {"worlds": [], "detail": True, "url": "secret"}},
            "apps": {"data": [{"title": "secret", "up": False}, {"title": "secret", "up": True}]},
            "server": {"data": "secret"},
            "map": {"data": "secret"},
            "backups": {"data": "secret"},
        }
        got = people.only_family(parts)
        self.assertNotIn("secret", json.dumps(got))
        self.assertEqual(got["sites"], {"data": {"down": 1}})
        self.assertEqual(got["wifi"]["data"]["devices"], [{"name": "Attic", "up": True}])
        self.assertEqual(people.only_family({"wifi": {"off": True}})["wifi"], {"off": True})

    def test_names_from_devices_cannot_become_code(self):
        f = good()["opnsense"]
        f["radius"]["users"][0]["name"] = "<script>alert(1)</script>"
        f["rules"][0]["description"] = '"><img src=x onerror=alert(1)>'
        labs.save(TMP / "repo/facts/opnsense.json", f)
        out = self.call("GET", "/", **self.sign_in())[1]
        self.assertIn("&lt;script&gt;alert(1)", out)
        self.assertNotIn("<script>alert", out)
        self.assertNotIn("<img src=x", out)

    def test_bad_requests(self):
        self.assertEqual(self.call("POST", "/api/login", [1])[0], 400)
        self.assertEqual(self.call("POST", "/api/login", {"password": "x" * 70000})[0], 400)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Live | ###
### -------- ###
# The live numbers on Home.
class Live(unittest.TestCase):
    def read(self, states, up=lambda host, port: True):
        keys = dict.fromkeys(
            (
                "opnsense_jobs_key",
                "opnsense_jobs_secret",
                "omada_id",
                "omada_client_id",
                "omada_client_secret",
                "proxmox_view_token",
                "ha_token",
            ),
            "x",
        )

        def request(name, method, url, *a, **k):
            if name == "Home Assistant":
                return states
            if name == "OPNsense":
                return {"total": 3}
            raise clients.ApiError(f"{name} could not be reached: refused")

        registry = [
            {"entity_id": "light.hidden", "hidden_by": "user"},
            {"entity_id": "switch.firmware", "entity_category": "config", "device_id": "d"},
            {"entity_id": "switch.plug", "device_id": "d"},
            {"entity_id": "sensor.plug", "device_id": "d"},
            {"entity_id": "light.a", "device_id": "l"},
            {"entity_id": "cover.copy", "platform": "meross_lan"},
            {"entity_id": "switch.half", "device_id": "h"},
            {"entity_id": "sensor.half", "device_id": "h"},
        ]
        live._cache["at"] = live._registry["at"] = 0
        facts = {
            "npm": {
                "sites": [
                    {"names": [n + ".example.net"], "target": f"http://10.0.0.1:{p}", "enabled": on}
                    for n, p, on in (
                        ("lab", 1, True),
                        ("ha", 2, True),
                        ("my-photos", 3, True),
                        ("gone", 4, False),
                        ("crafty", 5, True),
                    )
                ]
            }
        }
        with (
            mock.patch.object(clients, "request", request),
            mock.patch.object(
                clients.HomeAssistant,
                "ws",
                lambda *a: [
                    registry,
                    [
                        {"id": "d", "name": "Plug", "name_by_user": "Lamp plug"},
                        {"id": "l", "name": "Lamp", "area_id": "den"},
                        {"id": "h", "name": "Half"},
                    ],
                    [{"area_id": "den", "name": "Den"}],
                ],
            ),
            mock.patch.object(live, "answers", lambda h, p, s=3: 5 if up(h, p) else None),
        ):
            return live.read(
                {
                    **SETTINGS,
                    "hidden_apps": ["crafty"],
                    "dashboard": {"show": ["sensor.water", "sensor.typo"], "hide": ["cover.spare"]},
                },
                keys,
                facts,
            )

    def test_home_shows_what_is_there_and_what_is_not(self):
        def s(i, state, **a):
            return {"entity_id": i, "state": state, "attributes": a}

        got = self.read(
            [
                s("cover.a", "open", device_class="garage", friendly_name="Left"),
                s("cover.spare", "unavailable", device_class="garage"),
                s("cover.blind", "open"),
                s("light.a", "on", friendly_name="Lamp Dimmer Switch"),
                s("light.all", "on", entity_id=["light.a"]),
                s("cover.copy", "open", device_class="garage"),
                s("switch.half", "on"),
                s("sensor.half", "unavailable"),
                s("automation.old", "unavailable", friendly_name="Old", restored=True),
                s("light.b", "off"),
                s("light.hidden", "on"),
                s("switch.firmware", "unavailable"),
                s("switch.plug", "unavailable"),
                s("sensor.plug", "unavailable"),
                s("sensor.loose", "unavailable", friendly_name="Loose"),
                s("sensor.water", "85", friendly_name="Water", unit_of_measurement="%"),
            ],
            lambda h, p: p != 3,
        )
        house = got["house"]["data"]
        self.assertEqual(
            (house["doors"], house["lights"]),
            (
                [{"name": "Left", "state": "open"}],
                [{"id": "light.a", "name": "Lamp", "room": "Den", "since": ""}],
            ),
        )
        self.assertEqual(
            [(d["name"], d["left_over"]) for d in house["silent"]],
            [("Lamp plug", False), ("Loose", False), ("Old", True)],
        )
        self.assertEqual(house["silent"][2]["entities"], ["automation.old"])
        with mock.patch.object(clients.HomeAssistant, "service") as service:
            live.lights_off(SETTINGS, {"ha_token": "x"}, ["light.a", "light.b", "lock.front"])
            service.assert_called_once_with("light/turn_off", {"entity_id": ["light.a"]})
            for bad in (["lock.front"], [], "light.a", None, [{}]):
                self.assertRaises(
                    clients.ApiError, live.lights_off, SETTINGS, {"ha_token": "x"}, bad
                )
        self.assertEqual(
            house["show"],
            [
                {"name": "Water", "value": "85%"},
                {"name": "sensor.typo", "value": "not in Home Assistant"},
            ],
        )
        self.assertEqual(
            [(a["title"], a["up"]) for a in got["apps"]["data"]],
            [("Home Assistant", True), ("My photos", False)],
        )
        self.assertEqual(got["firewall"], {"data": {"leases": 3}})
        for part, who in (("server", "Proxmox"), ("wifi", "Omada")):
            self.assertIn(who + " could not be reached", got[part]["error"])

    def test_no_internet_is_reported(self):
        self.assertEqual(
            self.read([], lambda h, p: p != 443)["internet"],
            {"error": "nothing on the internet answers"},
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Upgrade | ###
### ----------- ###
# The page's updater, against real git repositories.
class Upgrade(unittest.TestCase):
    FORMAT = "sha1"

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = pathlib.Path(d.name)
        self.public, self.root, state = self.dir / "public", self.dir / "own", self.dir / "state"
        state.mkdir()
        for folder in (self.public / "lab", self.root):
            shutil.copytree(
                TMP / "repo",
                folder,
                ignore=shutil.ignore_patterns(
                    ".git", ".terraform", "facts", "local", "settings.json"
                ),
            )
        (self.root / "config/settings.json").write_text(
            json.dumps({**SETTINGS, "code": {"repo": str(self.public)}})
        )
        (self.root / "roadmap.json").write_text("[]")
        (self.root / "opnsense/.terraform.lock.hcl").write_text("# made here")
        (self.root / "local").mkdir()
        (self.root / "local/own.py").write_text("COMMON = ['x']\n")
        for folder in (self.public, self.root):
            self.git(
                folder,
                "init",
                "-q",
                "-b",
                "main",
                f"--object-format={self.FORMAT if folder == self.public else 'sha1'}",
            )
            self.save(folder, "Start")
        self.ctx = mock.Mock(
            root=self.root,
            state=state,
            settings=json.loads((self.root / "config/settings.json").read_text()),
        )

    def git(self, folder, *args):
        return subprocess.run(
            ["git", "-C", folder, "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def save(self, folder, title):
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-qm", title)

    def run_job(self, plan, title):
        self.addCleanup(plan.discard)
        for s in plan.steps:
            s.do()
        self.save(self.root, title)

    def test_there_and_back(self):
        self.assertRaisesRegex(jobs.Stop, "newest", upgrade.update, self.ctx, {})
        self.assertRaisesRegex(jobs.Stop, "not updated itself", upgrade.go_back, self.ctx, {})
        self.assertEqual(upgrade.row(self.ctx)["latest"], "")
        lab, old = self.public / "lab", (self.root / "app/speed.py").read_text()
        (lab / "app/speed.py").write_text(old + "# newer\n")
        (lab / "app/fresh.py").write_text("x = 1\n")
        (lab / "app/static/theme.js").unlink()
        (lab / "bin/more").write_text("#!/bin/sh\n")
        (lab / "bin/more").chmod(0o755)
        (lab / "roadmap.json").write_text('[{"theirs": 1}]')
        (lab / "guides.json").write_text("{}")
        (lab / "opnsense/brand-new.json").write_text("{}")
        self.save(self.public, "Say something new")
        self.assertIn("the version of 20", upgrade.row(self.ctx)["latest"])
        with mock.patch.dict(upgrade._news, {"at": time.time(), "row": {"latest": ""}}):
            self.assertEqual(upgrade.news(self.ctx)["latest"], "")
            got = upgrade.news(self.ctx, now=True)
            self.assertIn("the version of 20", got["latest"])
            self.assertEqual((got["root"], upgrade.news(self.ctx)), (False, got))
        plan = upgrade.update(self.ctx, {})
        self.assertEqual((plan.lines[0], plan.warning), ("Say something new", ""))
        self.assertIn("+# newer", plan.detail)
        self.assertNotIn("theirs", plan.detail)
        guides = (self.root / "guides.json").read_text()
        with mock.patch.object(upgrade, "try_out"):
            self.run_job(plan, upgrade.TITLE)
        self.assertTrue((self.root / "app/speed.py").read_text().endswith("# newer\n"))
        self.assertFalse((self.root / "app/static/theme.js").exists())
        self.assertTrue(
            os.access(self.root / "bin/more", os.X_OK)
            and (self.root / "opnsense/brand-new.json").exists()
        )
        self.assertEqual(
            ((self.root / "roadmap.json").read_text(), (self.root / "guides.json").read_text()),
            ("[]", guides),
        )
        self.assertTrue(
            (self.root / "local/own.py").exists()
            and (self.root / "opnsense/.terraform.lock.hcl").exists()
        )
        self.assertRaisesRegex(jobs.Stop, "newest", upgrade.update, self.ctx, {})
        with mock.patch.object(upgrade, "try_out"):
            self.run_job(upgrade.go_back(self.ctx, {}), "Go back to the version before")
        self.assertEqual((self.root / "app/speed.py").read_text(), old)
        self.assertTrue((self.root / "app/static/theme.js").exists())
        self.assertFalse((self.root / "app/fresh.py").exists())
        self.assertRaisesRegex(jobs.Stop, "already went back", upgrade.go_back, self.ctx, {})

    def test_what_it_refuses(self):
        lab = self.public / "lab"
        (self.root / "app/speed.py").write_text("# my own change\n")
        self.save(self.root, "By hand")
        plan = upgrade.update(self.ctx, {})
        self.addCleanup(plan.discard)
        self.assertIn("by hand", plan.warning)
        self.assertIn("-# my own change", plan.detail)
        (self.root / "app/speed.py").write_text("# changed again\n")
        self.assertRaisesRegex(clients.ApiError, "Preview it again", plan.steps[1].do)
        (lab / "remote/lab-remote").write_text("#!/bin/sh\n")
        self.save(self.public, "The part that runs as root")
        self.assertRaisesRegex(jobs.Stop, "infra-update", upgrade.update, self.ctx, {})  # a fork
        self.assertTrue(upgrade.row(self.ctx)["root"])
        (lab / "app/link.py").symlink_to("/etc/passwd")
        self.save(self.public, "A link")
        self.assertRaisesRegex(clients.ApiError, "not a normal file", upgrade.update, self.ctx, {})
        with mock.patch.dict(upgrade._news):
            self.assertIn("not a normal file", upgrade.news(self.ctx, now=True)["error"])

    def test_the_host_installs_what_runs_as_root(self):
        (self.public / "lab/remote/lab-remote").write_text("#!/bin/sh\n")
        self.save(self.public, "The part that runs as root")
        self.ctx.settings.pop("code")
        source = {**upgrade.SOURCE, "repo": str(self.public)}
        run = self.ctx.remote.run
        with mock.patch.object(upgrade, "SOURCE", source):
            run.side_effect = clients.ApiError("that command is not allowed")  # an older host
            self.assertRaisesRegex(jobs.Stop, "infra-update", upgrade.update, self.ctx, {})
            run.side_effect, run.return_value = None, "no space left\nexit 1\n"
            plan = upgrade.update(self.ctx, {})
        self.addCleanup(plan.discard)
        self.assertIn("no space left", plan.warning)
        before = (self.root / "remote/lab-remote").read_bytes()
        plan.steps[1].do()
        run.assert_called_with("proxmox", "start update")
        self.assertEqual((self.root / "remote/lab-remote").read_bytes(), before)
        # the page waits for this step by its name
        self.assertIn(f"'{upgrade.BY_HOST}'", (HERE.parent / "app/static/lab.js").read_text())
        run.return_value = "fine\nexit 0\n"
        self.assertEqual(upgrade.back_up(self.ctx, {}).warning, "")

    def test_the_emergency_stick(self):
        run = self.ctx.remote.run
        row = {"id": "usb-Stick_1-0:0", "title": "Stick, 32G", "ready": True}
        run.side_effect = clients.ApiError("that command is not allowed")  # an older host
        self.assertEqual(upgrade.sticks(self.ctx), [])
        run.side_effect = lambda _, c, **kw: json.dumps([row]) if c == "sticks" else ""
        choices = dict(upgrade.sticks(self.ctx))
        self.assertEqual(list(choices), ["refresh", row["id"]])
        plan = upgrade.emergency_stick(self.ctx, {"stick": row["id"]})
        self.assertIn("erased", plan.warning)
        plan.steps[0].do()
        run.assert_called_with("proxmox", f"start stick make {row['id']}")
        plan = upgrade.emergency_stick(self.ctx, {"stick": "refresh"})
        self.assertEqual(plan.warning, "")
        plan.steps[0].do()
        run.assert_called_with("proxmox", "start stick refresh")
        row["ready"] = False
        self.assertRaisesRegex(
            jobs.Stop, "not in the server", upgrade.emergency_stick, self.ctx, {"stick": "refresh"}
        )

    def test_a_version_that_does_not_start_changes_nothing(self):
        upgrade.try_out(self.root)
        for file, text in (
            ("app/jobs.py", "import nothing_like_this\n"),
            ("app/page.py", "raise SystemExit(3)\n"),
            ("local/own.py", "import nothing_like_this\n"),
        ):
            good = (self.root / file).read_text()
            (self.root / file).write_text(text)
            self.assertRaisesRegex(
                clients.ApiError, "nothing was changed", upgrade.try_out, self.root
            )
            (self.root / file).write_text(good)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------------------------- ###
### | UpgradeFromTheOtherFormat | ###
### ----------------------------- ###
# The same, from a repository that uses SHA-256.
class UpgradeFromTheOtherFormat(Upgrade):
    FORMAT = "sha256"

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Modules | ###
### ----------- ###
# Turning parts of the page off.
class Modules(unittest.TestCase):
    ALL_OFF = {**SETTINGS, "modules": {k: False for k in modules.MODULES}}

    def test_every_module_names_things_that_exist(self):
        areas, checks = {j.area for j in jobs.JOBS.values()}, {r[0] for r in rules.RULES} | {
            "wifi-code",
            "tailscale",
            *watch.IDS,
        }
        shown = page.HOME + (HERE.parent / "app/template/as-built.html").read_text()
        for name, m in modules.MODULES.items():
            self.assertLessEqual(set(m.areas) - {"Minecraft"}, areas, name)
            self.assertLessEqual(set(m.jobs), set(jobs.JOBS), name)
            self.assertLessEqual(set(m.checks), checks, name)
            self.assertLessEqual(set(m.live), set(live.PARTS), name)
            for x in m.show:
                self.assertIn(f'id="{x}"', shown)

    def test_off_means_gone_and_never_asked(self):
        self.assertEqual(
            set(collect.sources(self.ALL_OFF, {"tailscale_client_id": "x"})),
            {"opnsense", "proxmox"},
        )
        self.assertEqual(
            set(collect.sources(SETTINGS, {"tailscale_client_id": "x"})),
            {"opnsense", "proxmox", "omada", "npm", "home_assistant", "tailscale"},
        )
        left = modules.jobs(self.ALL_OFF, jobs.JOBS)
        self.assertEqual(
            {j.area for j in left.values()},
            {"DNS", "Firewall", "Containers", "Updates", "This page"},
        )
        self.assertEqual(modules.jobs({**SETTINGS, "kellex": {}}, jobs.JOBS), jobs.JOBS)
        self.assertNotIn("update-kellex", modules.jobs(SETTINGS, jobs.JOBS))  # not asked for yet
        self.assertFalse(
            {"main-wifi", "bridges", "certificates"}
            & {r["id"] for r in rules.run(good(), self.ALL_OFF)}
        )
        self.assertTrue(
            modules.asks(self.ALL_OFF, "opnsense_view_key") and modules.asks(SETTINGS, "omada_id")
        )
        self.assertFalse(
            modules.asks(self.ALL_OFF, "omada_jobs_client_id")
            or modules.asks(self.ALL_OFF, "ha_token")
        )
        asked = []
        ask = lambda name: lambda *a: asked.append(name) or {}
        with (
            mock.patch.object(live, "PARTS", {n: ask(n) for n in live.PARTS}),
            mock.patch.dict(live._cache, at=0),
            mock.patch.object(live.netmap, "build", return_value={}),
        ):
            got = live.read(self.ALL_OFF, {}, {})
            live._cache.update(at=0)
        self.assertEqual(set(asked), {"internet", "firewall", "server", "backups"})
        self.assertEqual(got["wifi"], {"off": True})

    def test_the_page_without_them(self):
        lab = mock.Mock(
            settings=self.ALL_OFF,
            facts=lambda: {**good(), "omada": None, "npm": None, "home_assistant": None},
            status=lambda: {"sources": {}, "results": []},
            history=lambda: [],
        )
        text, whole = ((HERE.parent / "app/template/as-built.html").read_text()), None
        out = page.build(text, lab, "x")
        lab.settings = SETTINGS
        whole = page.build(text, lab, "x")
        for shown in (whole, page.login(lab.settings)):
            self.assertIn('rel="apple-touch-icon" href="/icon.png"', shown)
        for name, short in (("Smith Lab", "Smith Lab"), ("The Smith Family", "Homelab")):
            self.assertIn(f'app-title" content="{short}"', page.phone({"title": name}))
        names = ("Miller Family", "42 été", "家")
        self.assertEqual([icon.letter(n) for n in names], ["M", "E", "H"])
        self.assertEqual(sorted(icon.LETTERS), sorted("ABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        self.assertTrue(icon.png("M").startswith(b"\x89PNG"))
        script = (labs.ROOT / "app/static/lab.js").read_text()
        for tab, _, _ in page.TABS:  # each has a section, or is one the script knows has none
            self.assertTrue(f'id="{tab}"' in whole or f"VIEWS = ['{tab}'" in script, tab)
        for x in (
            "wifi",
            "services",
            "smarthome",
            "tailscale",
            "dashboards",
            "worlds",
            "apps",
            "house",
            "printer",
            "speed",
            "load",
        ):
            self.assertNotIn(f'id="{x}"', out)
            self.assertIn(f'id="{x}"', whole)
        for x in (
            "firewall",
            "dns",
            "backups",
            "server",
            "updates",
            "saved",
            "common",
            "roadmap",
            "guides",
            "code",
            "dialog",
        ):
            self.assertIn(f'id="{x}"', out)
        self.assertNotIn('<a href="#dashboards"', out)
        for t in (out, whole):
            self.assertEqual(
                (t.count("<section"), t.count("<div")), (t.count("</section>"), t.count("</div>"))
            )

    def test_set_up_page(self):
        kept = {"config/settings.json": copy.deepcopy(SETTINGS)}
        ctx = mock.Mock(
            settings=SETTINGS,
            code=mock.Mock(read=lambda f: kept[f], write=lambda f, d: kept.update({f: d})),
        )
        job, now = jobs.JOBS["set-up-page"], {
            "title": SETTINGS["title"],
            **{
                k: "on" if modules.on(SETTINGS, k) else "off"
                for k, m in modules.MODULES.items()
                if not m.under
            },
            "minecraft_with": "crafty",
        }
        self.assertRaisesRegex(
            jobs.Stop, "Nothing is different", job.plan, ctx, jobs.clean(job, now, ctx)
        )
        self.assertRaisesRegex(
            jobs.Stop, "pick one", jobs.clean, job, {**now, "omada": "maybe"}, ctx
        )
        plan = job.plan(
            ctx, jobs.clean(job, {**now, "title": "Smith Family Dashboard", "omada": "off"}, ctx)
        )
        self.assertEqual(
            plan.lines, ["Call this page Smith Family Dashboard", "Turn off: Wi-Fi and switches"]
        )
        self.assertNotIn("lab setup", plan.after)
        plan.steps[0].do()
        saved = kept["config/settings.json"]
        self.assertEqual(
            (saved["title"], saved["modules"]["omada"], saved["modules"]["npm"], saved["domain"]),
            ("Smith Family Dashboard", False, True, SETTINGS["domain"]),
        )
        self.assertIn("lab setup", job.plan(ctx, {**now, "title": saved["title"]}).after)

    def test_minecraft_works_with_one_of_them(self):
        job = jobs.JOBS["set-up-page"]
        names = [f.name for f in job.fields]
        self.assertEqual(names[names.index("minecraft") + 1], "minecraft_with")
        self.assertFalse({"kellex", "crafty"} & set(names))
        both = {**SETTINGS, "kellex": {}, "modules": {"kellex": True, "crafty": True}}
        v = {f.name: "on" for f in job.fields} | {"title": SETTINGS["title"]}

        def turn(old, **change):
            kept = {"config/settings.json": copy.deepcopy(old)}
            ctx = mock.Mock(
                settings=old,
                code=mock.Mock(read=lambda f: kept[f], write=lambda f, d: kept.update({f: d})),
            )
            field = next(f for f in job.fields if f.name == "minecraft_with")
            answers = {**v, "minecraft_with": field.default(ctx), **change}
            plan = job.plan(ctx, jobs.clean(job, answers, ctx))
            plan.steps[0].do()
            new = kept["config/settings.json"]
            return new, {k for k in ("minecraft", "kellex", "crafty") if modules.on(new, k)}, plan

        one, on, plan = turn(both)
        self.assertEqual(on, {"minecraft", "kellex"})
        self.assertIn("Turn off: Crafty", plan.lines)
        self.assertEqual(turn(one, minecraft_with="none")[1], {"minecraft"})
        self.assertEqual(turn(one, minecraft_with="crafty")[1], {"minecraft", "crafty"})
        gone, on, _ = turn(one, minecraft="off")
        self.assertEqual(on, set())
        self.assertFalse(modules.asks(gone, "kellex_key"))

    def test_crafty_and_homepage_are_only_there_when_asked_for(self):
        plain = {k: v for k, v in SETTINGS.items() if k != "crafty"}
        for name, old in (("crafty", "https://c"), ("homepage", True)):
            self.assertFalse(modules.on(plain, name))
            self.assertTrue(modules.on({**plain, name: old}, name))  # set before they were modules
            self.assertFalse(modules.on({**plain, name: old, "modules": {name: False}}, name))
            self.assertTrue(modules.on({**plain, "modules": {name: True}}, name))
        self.assertFalse(modules.on({**plain, "homepage": False}, "homepage"))
        off = {**SETTINGS, "crafty": "https://c", "modules": {"crafty": False}}
        self.assertFalse(modules.asks(off, "crafty_token"))
        with (
            mock.patch.object(live, "Crafty", side_effect=AssertionError("it was asked")),
            mock.patch.object(live, "answers", return_value=1),
        ):
            got = live.minecraft(off, {"crafty_token": "x"}, {})
        self.assertEqual((got["url"], got["worlds"][0]["up"]), ("", True))
        for on in (True, False):
            ctx = mock.Mock(settings={**plain, "modules": {"homepage": on}})
            self.assertEqual(len(jobs.tile_step(ctx, "Add", {}, {})), on)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Watch | ###
### --------- ###
# The checks that run all day, and who hears about them.
class Watch(unittest.TestCase):
    def setUp(self):
        self.parts = {
            "backups": [{"name": "Photos", "ok": True, "note": ""}],
            "server": {"name": "pve", "disks": [{"name": "local", "used": 89, "of": 100}]},
            "apps": [{"title": "Docs", "up": True}],
            "wifi": {"devices": [{"name": "Attic", "up": True}]},
        }
        self.disk = {"model": "SSD", "devpath": "/dev/sda", "health": "PASSED", "wearout": 97}
        self.usb = {"devpath": "/dev/sdb", "health": "UNKNOWN", "wearout": "N/A"}
        self.boot, sent = {"onboot": 1}, mock.Mock()
        guest = lambda i, status: {
            "vmid": i,
            "name": f"n{i}",
            "node": "pve",
            "type": "lxc",
            "status": status,
        }
        self.guests = [guest(104, "running")]
        self.late = guest(107, "stopped")

        def get(api, path):
            if path.endswith("/config"):
                return self.boot
            return self.guests if "resources" in path else [self.disk, self.usb]

        self.sent = sent
        home = {**SETTINGS["home_assistant"], "notify": "mobile_app_me"}
        for x in (
            mock.patch.object(live, "shown", lambda name, *a: self.parts[name]),
            mock.patch.object(clients.Proxmox, "get", get),
            mock.patch.object(clients.HomeAssistant, "service", sent),
            mock.patch.object(labs.Lab, "secrets", {"ha_token": "x", "proxmox_view_token": "x"}),
            mock.patch.object(labs.Lab, "settings", {**SETTINGS, "home_assistant": home}),
            mock.patch.object(labs.Lab, "facts", lambda lab: good()),
        ):
            x.start()
            self.addCleanup(x.stop)
        self.lab = labs.Lab()
        old = {"id": "guest", "name": "Guest", "outcome": "fail", "detail": "open"}
        labs.save(TMP / "state/status.json", {"at": 1, "results": [old], "told": ["guest:fail"]})
        self.addCleanup((TMP / "state/status.json").unlink)

    def problems(self):
        rows = rules.run(good(), SETTINGS, watch.checks({"proxmox_view_token": "x"}), watch.IDS)
        self.assertEqual({r["id"] for r in rows}, watch.IDS)
        return {r["id"]: r["detail"] for r in rows if r["outcome"] != "pass"}

    def test_each_check_catches_its_problem(self):
        self.assertEqual(self.problems(), {})
        self.guests.append(self.late)
        self.disk.update(health="FAILED!", wearout=3)
        self.parts["server"]["disks"][0]["used"] = 90
        self.parts["backups"][0].update(ok=False, note="nothing new for two days")
        self.parts["apps"][0]["up"] = self.parts["wifi"]["devices"][0]["up"] = False
        self.assertEqual(
            self.problems(),
            {
                "fresh-backups": "not recent: Photos (nothing new for two days)",
                "disks": "look at these: local is 90% full, SSD reports FAILED!, "
                "SSD has 3% of its life left",
                "started": "stopped: 107 n107",
                "websites": "no answer from: Docs",
                "wifi-up": "disconnected: Attic",
            },
        )
        unread = rules.run({**good(), "proxmox": None}, SETTINGS, watch.checks({}), watch.IDS)
        self.assertEqual(unread[0]["outcome"], "unknown")  # not "no backup found"
        self.boot = {}  # it was never meant to start by itself
        self.assertNotIn("started", self.problems())

    def test_the_second_host_is_watched_too(self):
        two = {"name": "two", "up": True, "disks": [{"name": "local", "used": 95, "of": 100}]}
        self.parts["server"]["others"] = [two]
        self.disk["health"] = "FAILED!"
        self.assertEqual(
            self.problems(),
            {
                "disks": "look at these: SSD on pve reports FAILED!, local on two is 95% full, "
                "SSD on two reports FAILED!"
            },
        )
        self.disk["health"] = "PASSED"
        two["up"] = False
        self.guests.append({**self.late, "node": "two", "status": "unknown"})
        self.assertEqual(self.problems(), {"started": "stopped: the whole host two"})

    def test_one_alert_when_it_breaks_and_one_when_it_works(self):
        self.lab.look_again()
        self.parts["apps"][0]["up"] = False
        self.lab.look_again()
        self.sent.assert_not_called()  # it may only be restarting
        self.lab.look_again()
        self.lab.look_again()
        self.sent.assert_called_once()
        self.assertEqual(self.sent.call_args[0][0], "notify/mobile_app_me")
        self.assertIn("no answer from: Docs", self.sent.call_args[0][1]["message"])
        shown = {r["id"]: r["outcome"] for r in self.lab.status()["results"]}
        self.assertEqual((shown["websites"], shown["guest"]), ("fail", "fail"))
        self.parts["apps"][0]["up"] = True
        self.lab.look_again()
        self.assertEqual(self.sent.call_count, 2)
        self.assertNotIn("Docs", self.sent.call_args[0][1]["message"])

    def test_a_phone_gets_it_with_or_without_home_assistant(self):
        host = SETTINGS["page"]["host"]
        with mock.patch.object(push, "request") as sent:
            push.add(self.lab.state, host, Push.GIVEN, "Mozilla/5.0 (iPhone; CPU)")
            self.addCleanup((self.lab.state / "push.json").unlink)
            self.sent.side_effect = clients.ApiError("down")
            status = {**self.lab.status(), "told": []}
            self.assertEqual(self.lab.tell(status), ["guest:fail"])  # one of the two is enough
            off = {**self.lab.settings, "modules": {"home_assistant": False}}
            self.sent.reset_mock()
            with mock.patch.object(labs.Lab, "settings", off):
                self.assertEqual(self.lab.tell(status), ["guest:fail"])
            self.sent.assert_not_called()
            self.assertEqual(sent.call_count, 3)
            sent.side_effect = clients.ApiError("down")
            self.assertEqual(self.lab.tell(status), [])  # so the next look tries again

    def test_an_alert_that_did_not_arrive_is_sent_again(self):
        self.parts["apps"][0]["up"] = False
        self.sent.side_effect = clients.ApiError("down")
        for _ in range(3):
            self.lab.look_again()
        self.assertEqual(self.sent.call_count, 2)
        self.sent.side_effect = None
        self.lab.look_again()
        self.lab.look_again()
        self.assertEqual(self.sent.call_count, 3)

    def test_choosing_a_phone(self):
        kept = {"config/settings.json": copy.deepcopy(SETTINGS)}
        ctx = mock.Mock(
            settings=SETTINGS,
            facts={"home_assistant": {"phones": ["mobile_app_my_phone"]}},
            code=mock.Mock(read=lambda f: kept[f], write=lambda f, d: kept.update({f: d})),
        )
        job = jobs.JOBS["phone-alerts"]
        self.assertRaisesRegex(jobs.Stop, "pick one", jobs.clean, job, {"phone": "x/y"}, ctx)
        plan = job.plan(ctx, jobs.clean(job, {"phone": "mobile_app_my_phone"}, ctx))
        self.assertEqual(plan.lines, ["Send it a test message", "Send alerts to: My phone"])
        for step in plan.steps:
            step.do()
        self.assertEqual(ctx.ha.service.call_args[0][0], "notify/mobile_app_my_phone")
        saved = kept["config/settings.json"]["home_assistant"]
        self.assertEqual(saved, {**SETTINGS["home_assistant"], "notify": "mobile_app_my_phone"})
        ctx.settings = kept["config/settings.json"]
        job.plan(ctx, {"phone": "off"}).steps[0].do()
        self.assertEqual(kept["config/settings.json"]["home_assistant"]["notify"], "")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Push | ###
### -------- ###
# Notifications from the page itself.
class Push(unittest.TestCase):
    # The phone in the example of RFC 8291, appendix A.
    KEYS = {
        "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkN"
        "toIAiw4",
        "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    }
    GIVEN = {"endpoint": "https://web.push.apple.com/abc", "keys": KEYS}

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.state = pathlib.Path(d.name)

    def test_encrypts_like_the_standard(self):
        private = push.unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
        der = (bytes.fromhex(h) for h in ("30310201010420", "a00a06082a8648ce3d030107"))
        (self.state / "key").write_bytes(private.join(der))
        got = push.encrypt(
            b"When I grow up, I want to be a watermelon",
            push.unb64(self.KEYS["p256dh"]),
            push.unb64(self.KEYS["auth"]),
            str(self.state / "key"),
            push.unb64("DGv6ra1nlYgDCS1FRnbzlw"),
        )
        self.assertEqual(
            push.b64(got),
            "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocI"
            "nmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWG"
            "NWQexSgSxsj_Qulcy4a-fN",
        )

    def test_signs_with_its_own_key(self):
        key = push.own(self.state)
        self.assertEqual((key.stat().st_mode & 0o777, push.own(self.state)), (0o600, key))
        for _ in range(8):  # the numbers in it differ in length
            text, _, proof = push.signed(key, "https://x.example", "lab.example.net").rpartition(
                "."
            )
            r, s = (push.unb64(proof)[i : i + 32].lstrip(b"\0") for i in (0, 32))
            r, s = ((b"\0" if n[0] > 127 else b"") + n for n in (r, s))
            both = b"".join(b"\2" + bytes([len(n)]) + n for n in (r, s))
            (self.state / "sig").write_bytes(b"0" + bytes([len(both)]) + both)
            push.openssl(
                *("dgst", "-sha256", "-prverify", str(key), "-signature", f"{self.state}/sig"),
                data=text.encode(),
            )
            about = json.loads(push.unb64(text.split(".")[1]))
            self.assertEqual(about["aud"], "https://x.example")

    def test_only_sends_to_the_services_it_knows(self):
        with mock.patch.object(push, "request") as sent:
            for endpoint in (
                "http://web.push.apple.com/a",
                "https://10.0.10.1/a",
                "https://web.push.apple.com.evil.example/a",
                "https://evilfcm.googleapis.com/a",
                "https://me@web.push.apple.com/a",
                "https://web.push.apple.com:8443/a",
                None,
            ):
                bad = {**self.GIVEN, "endpoint": endpoint}
                self.assertRaises(clients.ApiError, push.add, self.state, "x", bad, "")
            for keys in ({}, None, {**self.KEYS, "auth": "AAAA"}):
                bad = {**self.GIVEN, "keys": keys}
                self.assertRaises(clients.ApiError, push.add, self.state, "x", bad, "")
            sent.assert_not_called()
            sent.side_effect = clients.ApiError("refused")
            self.assertRaises(clients.ApiError, push.add, self.state, "x", self.GIVEN, "")
        self.assertEqual(push.devices(self.state), [])  # one that gets nothing is not kept

    def test_forgets_a_phone_that_turned_it_off(self):
        gone = clients.ApiError("gone")
        gone.code = 410
        other = {**self.GIVEN, "endpoint": "https://fcm.googleapis.com/b"}
        with mock.patch.object(push, "request") as sent:
            for given, browser in ((self.GIVEN, "iPhone"), (other, "x (Windows NT)")):
                push.add(self.state, "x", given, browser)
                push.add(self.state, "x", given, browser)  # twice is still one
            self.assertEqual([d["name"] for d in push.devices(self.state)], ["iPhone", "Windows"])
            self.assertEqual((self.state / "push.json").stat().st_mode & 0o777, 0o600)
            sent.side_effect = [gone, None]
            push.send_all(self.state, "x", "a", "b")
        self.assertEqual([d["name"] for d in push.devices(self.state)], ["Windows"])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Source | ###
### ---------- ###
# The Code tab.
class Source(unittest.TestCase):
    def test_only_files_in_git_and_who_they_belong_to(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            for folder in ("opnsense", "proxmox", "tailscale", "bootstrap"):
                shutil.copytree(
                    TMP / "repo" / folder,
                    root / folder,
                    ignore=shutil.ignore_patterns(".terraform"),
                )
            for args in (("init", "-q"), ("add", "-A")):
                subprocess.run(["git", "-C", d, *args], check=True)
            (root / "opnsense/secret.tfstate").write_text("not in git")
            got = {f["path"]: f for f in source.files(root)["files"]}
            self.assertEqual(
                [
                    got[p]["local"]
                    for p in (
                        "opnsense/main.tf",
                        "proxmox/container/main.tf",
                        "opnsense/rules.json",
                        "tailscale/policy.hujson",
                    )
                ],
                [False, False, True, True],
            )
            self.assertNotIn("opnsense/secret.tfstate", got)
            self.assertIn("resource", got["opnsense/main.tf"]["text"])
            self.assertEqual([p for p, f in got.items() if not f["about"]], [])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Logos | ###
### --------- ###
# The picture of a container goes by its name.
class Logos(unittest.TestCase):
    def test_the_name_decides(self):
        for name, want in (
            ("nginxproxymanager", "nginxproxymanager"),
            ("ha", "homeassistant"),
            ("Home Assistant", "homeassistant"),
            ("homekit-provisioner", "house-plug"),
            ("dns", "signpost"),
            ("dns-test", "signpost"),
            ("infra", "opentofu"),
            ("chalkboard", "calendar-days"),  # has "ha" in it, but not as a word
            ("something", "box"),
            (None, "box"),
        ):
            self.assertEqual(logos.logo(name), want, name)
        with mock.patch.object(logos.addons, "merged", return_value={"207": "local/x"}):
            self.assertEqual(logos.logo("dns", 207), "local/x")
        self.assertIn('href="/local/icons.svg#x"', page.picture("local/x"))

    def test_every_picture_exists(self):
        drawn = (HERE.parent / "app/static/icons.svg").read_text()
        for _, name in logos.LOGOS:
            self.assertIn(f'<symbol id="{name}"', drawn)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Words | ###
### --------- ###
# What the editor under Code fills in.
class Words(unittest.TestCase):
    NET = {
        "interfaces": {
            "lan": {"name": "LAN", "vlan": 0, "subnet": "10.0.10.0/24"},
            "opt1": {"name": "IoT", "vlan": 20, "subnet": "10.0.20.0/24"},
        },
        "aliases": {"TVs": {"type": "mac"}, "Web": {"type": "port"}},
        "subnets": {"id-20": "10.0.20.0/24"},
    }

    def show(self, file, text, **ctx):
        return words.show(mock.Mock(facts={"opnsense": self.NET}, **ctx), file, text)

    def test_a_new_rule_is_off_and_the_values_are_from_this_house(self):
        x = self.show("opnsense/rules.json", '{"a": {"sequence": 7, "filter": {"log": true}}}')
        new = json.loads("{" + x["entries"][0]["text"] + "}")
        ((name, rule),) = new.items()
        self.assertRegex(name, "^rule-")
        self.assertEqual((rule["enabled"], rule["sequence"]), (False, 17))
        self.assertIn(["TVs", "List: TVs"], x["values"]["net"])
        self.assertEqual(x["values"]["port"], [["Web", "List of ports"]])
        self.assertEqual(x["values"]["log"], [[True, ""]])
        self.assertIn("action", x["keys"]["filter"])
        self.assertNotIn("sequence", x["values"])  # different in every rule

    def test_every_new_entry_is_right_json(self):
        for name in ("rules", "lists", "reservations", "sites", "allowed"):
            text = self.show(f"opnsense/{name}.json", "{}")["entries"][0]["text"]
            self.assertEqual(text.count(words.HERE), 1, name)
            self.assertEqual(len(json.loads("{" + text + "}")), 1)
        self.assertEqual(self.show("opnsense/blocklists.json", "{}")["entries"], [])
        subnet = self.show("opnsense/reservations.json", "{}")["values"]["subnet"]
        self.assertEqual(subnet, [["id-20", "IoT 10.0.20.0/24"]])

    def test_opentofu_and_home_assistant(self):
        x = self.show("opnsense/settings.tf", ByHand.TF)
        self.assertEqual([e["name"] for e in x["entries"]], ["DNS name, a copy of b"])
        self.assertIn('"$0" {', x["entries"][0]["text"])
        self.assertEqual(x["keys"][ByHand.NAME], ["description"])
        ha = mock.Mock()
        ha.get.side_effect = lambda path: (
            [{"entity_id": "light.den", "attributes": {"friendly_name": "Den"}}]
            if path == "/api/states"
            else [{"domain": "light", "services": {"turn_on": {}}}]
        )
        file, text = "homeassistant/scripts.yaml", "a:\n  alias: x\n"
        x = self.show(file, text, ha=ha)
        self.assertEqual(x["values"]["*"], [["light.den", "Den"], ["light.turn_on", "Action"]])
        ha.get.side_effect = clients.ApiError("off")
        self.assertEqual(self.show(file, text, ha=ha)["values"], {})

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_puts_it_in_the_right_place(self):
        known = {
            "by_name": True,
            "entries": [{"name": "New entry", "text": '  "n": {}'}],
            "keys": {"": ["filter"], "filter": ["action"], "kind": ["server"], "src": ["src"]},
            "values": {
                "action": [["block", "Stop it"], ["pass", ""]],
                "server": [['"10.0.10.13"', ""]],
                "*": [["light.den", "Den"]],
            },
        }
        block = 'resource "kind" "a" {\n'
        cases = (  # the file, before with | for the cursor, after
            ("a.json", '{"|}', '{"n": {}}'),
            ("a.json", '{"x": {}\n "|\n}', '{"x": {},\n "n": {}\n}'),
            ("a.json", '{"|\n "x": {}}', '{"n": {},\n "x": {}}'),
            ("a.json", '{"x": {"fi|}}', '{"x": {"filter": }}'),
            (
                "a.json",
                '{"x": {"filter": {"action": "|"}}}',
                '{"x": {"filter": {"action": "block"}}}',
            ),
            (
                "a.json",
                '{"x": {"filter": {"action": "pa|"}}}',
                '{"x": {"filter": {"action": "pass"}}}',
            ),
            ("a.json", '{"x": {"filter": {"act|": 1}}}', '{"x": {"filter": {"action": 1}}}'),
            ("a.json", '{"x": "a, {b|"}', None),
            ("a.hujson", '{ // "f|\n}', None),
            ("a.tf", block + "  se|\n}", block + "  server = \n}"),
            ("a.tf", block + '  server = "10|"\n}', block + '  server = "10.0.10.13"\n}'),
            ("a.tf", block + "  # se|\n}", None),
            ("a.yaml", "- entity_id: light.d|", "- entity_id: light.den"),
        )
        code = (HERE.parent / "app/static/suggest.js").read_text() + """
            const [known, cases] = JSON.parse(require('fs').readFileSync(0, 'utf8'));
            console.log(JSON.stringify(cases.map(([file, s]) => {
              const text = s.replace('|', ''), r = offered(file, text, s.indexOf('|'), known)[0];
              if (!r) return null;
              const p = fill(text, r);
              return text.slice(0, p.from) + p.text + text.slice(p.to);
            })));"""
        done = subprocess.run(
            ["node", "-e", code], input=json.dumps([known, cases]), capture_output=True, text=True
        )
        self.assertEqual(done.stderr, "")
        for (file, before, after), got in zip(cases, json.loads(done.stdout)):
            self.assertEqual(got, after, before)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | ByHand | ###
### ---------- ###
# Changes made outside the code, and files edited on the page.
class ByHand(unittest.TestCase):
    NAME = "opnsense_unbound_host_override"
    TF = (
        f'# Mine\nresource "{NAME}" "a" {{\n  description = "A"\n}}\n\n'
        f'resource "{NAME}" "b" {{\n  description = "B"\n}}\n'
    )

    def ctx(self, **files):
        files = {f.replace("__", "/"): x for f, x in files.items()}
        code = mock.Mock(maybe=files.get, write=files.__setitem__, neat=lambda part, text: text)
        code.read = lambda f: copy.deepcopy(files[f])
        code.named.return_value = {self.NAME: {"1": "a", "2": "b"}, "listed": {"3"}}
        return mock.Mock(code=code, files=files)

    def tofu(self, changes, found=None, after=None):
        return mock.Mock(changes=changes, found=found or {}, after=after or {}, text="plan")

    def test_the_check_names_what_changed_and_what_is_new(self):
        ctx = self.ctx(**{lists.FILE: {}, firewall.FILE: {}})
        a = self.NAME + ".a"
        ctx.code.plan.return_value = self.tofu({a: "update", self.NAME + ".b": "create"})
        rows = [{"uuid": c * 36, "hostname": f"n{c}"} for c in "45"]
        ctx.opnsense.call.return_value = {"rows": rows}
        ctx.code.named.return_value = {self.NAME: {"4" * 36: "a"}, "listed": set()}
        items, unread = byhand.look(ctx, {})
        self.assertEqual(
            [(x["text"], x["how"]) for x in items],
            [
                ("OPNsense: DNS name a", "changed"),
                ("OPNsense: DNS name b", "gone"),
                ("OPNsense: DNS name n5", "new"),
            ],
        )
        self.assertEqual(unread, [])
        ctx.opnsense.call.side_effect = clients.ApiError("no answer")
        self.assertEqual(byhand.look(ctx, {})[1], ["OPNsense, DNS name: no answer"])
        with mock.patch.object(containers, "follow") as follow:
            byhand.look(ctx, {})
            follow.assert_not_called()  # the code has nothing of Proxmox
            ctx.code.maybe = {"proxmox/settings.tf": "x"}.get
            byhand.look(ctx, {})
            follow.assert_called_once_with(ctx)

    def test_keep_changes_one_block_and_leaves_the_rest(self):
        new = self.TF.replace('"A"', '"New"')
        ctx, a = self.ctx(**{"opnsense/settings.tf": self.TF, lists.FILE: {}, firewall.FILE: {}}), (
            self.NAME + ".a"
        )
        b = self.NAME + ".b"
        there = {a: {"id": "1", "description": "New"}}
        ctx.code.written.return_value = (
            f'resource "{self.NAME}" "a" {{\n  description = "New"\n}}\n'
        )
        ctx.code.plan.side_effect = [
            self.tofu({a: "update", b: "update"}, there, {a: {"description": "A"}}),
            self.tofu({b: "update"}),
        ]
        plan = byhand.keep(ctx, {"change": "opnsense|" + a})
        self.assertIn('description: "New" in OPNsense, "A" in the code', plan.lines)
        plan.steps[0].do()
        text = ctx.files["opnsense/settings.tf"]
        self.assertTrue(text.startswith("# Mine\n"))
        self.assertIn('"New"', text)
        self.assertNotIn('"A"', text)
        self.assertIn('  description = "B"', text)
        plan.steps[0].undo()
        self.assertEqual(ctx.files["opnsense/settings.tf"], self.TF)
        # not exactly the same in the code: nothing goes in
        ctx.code.plan.side_effect = [self.tofu({a: "update"}, there), self.tofu({a: "update"})]
        self.assertRaisesRegex(jobs.Stop, "exactly", byhand.keep, ctx, {"change": "opnsense|" + a})
        self.assertNotIn('"b"', byhand.swap(new, self.NAME, "b", ""))

    def test_keep_in_the_lists(self):
        mac = "02:00:00:00:00:77"
        lamp = {"address": "10.0.20.77", "name": "Lamp", "subnet": "s", "host": "lamp"}
        ctx = self.ctx(
            opnsense__x="",
            **{
                "opnsense/reservations.json": {mac: lamp},
                "opnsense/blocklists.json": {"p": {"type": ["b", "a"], "allowlists": []}},
                "opnsense/allowed.json": {"hour.example.com": {}},
            },
        )
        now = {"ip_address": "10.0.20.78", "description": "Lava", "subnet_id": "s"}
        self.assertEqual(
            byhand.row(ctx, "device", mac, now)[1][mac],
            {**lamp, "address": "10.0.20.78", "name": "Lava"},
        )
        self.assertEqual(byhand.row(ctx, "device", mac, None)[1], {})
        self.assertNotIn("host", byhand.row(ctx, "device", "lamp", None)[1][mac])
        now = {"type": ["a", "b"], "allowlists": ["ok.example.com", "hour.example.com"], "id": "p"}
        self.assertEqual(
            byhand.row(ctx, "policy", "p", now)[1]["p"],
            {"type": ["b", "a"], "allowlists": ["ok.example.com"]},
        )

    def test_put_back_touches_one_thing(self):
        ctx, a = self.ctx(**{lists.FILE: {}, firewall.FILE: {}}), self.NAME + ".a"
        ctx.code.plan.return_value = self.tofu({a: "update"})
        plan = byhand.put_back(ctx, {"change": "opnsense|" + a})
        self.assertEqual(ctx.code.plan.call_args.kwargs["only"], a)
        self.assertEqual(plan.lines, ["Put DNS name a back"])
        self.assertRaisesRegex(
            jobs.Stop, "delete it in OPNsense", byhand.put_back, ctx, {"change": "opnsense|+x|1"}
        )
        ctx.code.plan.return_value = self.tofu({})
        self.assertRaisesRegex(
            jobs.Stop, "as the code says again", byhand.put_back, ctx, {"change": "opnsense|" + a}
        )

    def test_settings_can_not_hold_a_program(self):
        editor.plain("opnsense", self.TF + "# a comment (with this) and var.x\n")
        editor.plain("opnsense", self.TF.replace('"A"', '"a (b) var.x # 1.5 $${x}"'))
        editor.plain("opnsense", self.TF.replace('"A"', '["a", "b"]\n  n = 1.5'))
        for bad in (
            "var.state_passphrase",
            '"${var.x}"',
            '"a%{ if true }b%{ endif }"',
            'file("/etc/x")',
            "(var #x\n.state_passphrase)",
            "(var/* */.x)",
            'var["x"]',
            "<<A\nx\nA",
            '"A"\n  provisioner "local-exec" {\n    command = "id"\n  }',
        ):
            with self.subTest(bad):
                self.assertRaises(jobs.Stop, editor.plain, "opnsense", self.TF.replace('"A"', bad))
        for block in (
            'resource "terraform_data" "x" {\n}\n',
            "locals {\n}\n",
            'data "x" "y" {\n}\n',
        ):
            self.assertRaises(jobs.Stop, editor.plain, "opnsense", self.TF + block)

    def test_the_check_while_typing_names_the_line(self):
        yaml_file = "homeassistant/config/packages/fan.yaml"
        names = (
            "opnsense/sites.json",
            "opnsense/settings.tf",
            "tailscale/policy.hujson",
            yaml_file,
        )
        ctx = self.ctx(**{"opnsense/sites.json": {}})
        shown = {"files": [{"path": f, "job": "edit-code", "text": ""} for f in names]}
        shown["files"].append({"path": "opnsense/main.tf", "job": ""})
        with mock.patch.object(editor, "files", return_value=shown):
            check = lambda file, text: editor.check(ctx, {"file": file, "text": text})
            for file, text, line, says in (
                (names[0], '{"a": 1}', 0, "^$"),
                (names[0], '{\n  "a": 1\n  "b": 2\n}', 3, "delimiter"),
                (names[0], '{"a": 1, "a": 2}', 0, '"a" is in there twice'),
                (names[0], "[]", 0, "same kind"),
                (names[1], self.TF, 0, "^$"),
                (names[1], self.TF.replace('"B"', 'file("x")'), 7, "plain settings"),
                (names[2], '{ // fine\n  "a": 1,\n}', 0, "^$"),
                (names[2], '{\n  "a" 1\n}', 2, "expected a :"),
                (names[3], "a: !include b.yaml\n", 0, "^$"),
                (names[3], "a:\n  - b\n c: d\n", 3, "expected"),
            ):
                with self.subTest(text):
                    x = check(file, text)
                    self.assertRegex(x["error"], says)
                    self.assertEqual(x["line"], line)
            ctx.code.neat = mock.Mock(
                side_effect=clients.ApiError(
                    "OpenTofu stopped: Error: Not closed on <stdin> line 9, x"
                )
            )
            self.assertEqual(check(names[1], "x"), {"error": "Line 9: Not closed", "line": 9})
            for file in ("opnsense/main.tf", "../secrets.json"):
                self.assertRaisesRegex(jobs.Stop, "can't be edited", check, file, "{}")

    def test_only_your_own_files_can_be_edited(self):
        self.assertEqual(editor.which("opnsense/settings.tf", True), "edit-code")
        self.assertEqual(editor.which("tailscale/policy.hujson", True), "edit-policy")
        self.assertEqual(editor.which("homeassistant/config/packages/fan.yaml", True), "edit-code")
        for path, local in (
            ("opnsense/main.tf", False),
            ("opnsense/rules.json", False),
            ("opnsense/adopt.json", True),
            ("opnsense/versions.tf", True),
            ("omada/settings.json", True),
        ):
            self.assertEqual(editor.which(path, local), "", path)

    def test_an_edit_shows_first_and_saves_after(self):
        root = TMP / "edit"
        (root / "opnsense").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, root)
        file = "opnsense/settings.tf"
        (root / file).write_text(self.TF)
        ctx = self.ctx(**{file: self.TF, lists.FILE: {}, firewall.FILE: {}})
        ctx.root = root
        go = lambda text, mark=editor.mark(self.TF): editor.edit(
            ctx, {"file": file, "mark": mark, "text": text}
        )
        self.assertRaisesRegex(jobs.Stop, "since you opened it", go, "x", "0" * 16)
        self.assertRaisesRegex(jobs.Stop, "Nothing is different", go, self.TF.strip())
        ctx.code.differs.return_value = True
        new = self.TF.replace('"A"', '"New"')
        self.assertRaisesRegex(jobs.Stop, "not as the code says yet", go, new)
        ctx.code.differs.return_value = False
        ctx.code.plan.return_value = self.tofu({self.NAME + ".a": "delete"})
        plan = go(new)
        self.assertIn("OPNsense: Delete DNS name a", plan.lines)
        self.assertIn("deleted", plan.warning)
        self.assertEqual(ctx.files[file], self.TF)
        ctx.code.plan.return_value = self.tofu({'module.container["x"].y': "delete"})
        self.assertRaisesRegex(jobs.Stop, "delete a container", go, new)
        ctx.code.plan.return_value = self.tofu({})
        plan = go(new)
        self.assertIn("Nothing in OPNsense changes", plan.lines)
        plan.steps[0].do()
        self.assertEqual(ctx.files[file], new)

    def test_a_file_of_our_own_jobs_is_only_there_while_it_is_read(self):
        ctx, seen = self.ctx(**{"omada/wifi.json": {"a": 1}}), []

        def job(ctx, v):
            seen.append(ctx.code.read("omada/wifi.json"))
            return jobs.Plan(["Change it"], [jobs.Step("Send", lambda: None)])

        plan = editor.other(ctx, job, {"omada/wifi.json": {"a": 2}}, ["Change omada/wifi.json"])
        self.assertEqual((seen, ctx.files["omada/wifi.json"]), ([{"a": 2}], {"a": 1}))
        self.assertEqual([s.label for s in plan.steps], ["Save it in the code", "Send"])
        for said, fails in (("Omada already matches the code", False), ("No such network", True)):
            job = mock.Mock(side_effect=jobs.Stop(said))
            go = lambda: editor.other(ctx, job, {"omada/wifi.json": {"a": 3}}, [])
            self.assertRaises(jobs.Stop, go) if fails else self.assertEqual(len(go().steps), 1)
            self.assertEqual(ctx.files["omada/wifi.json"], {"a": 1})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Addons | ###
### ---------- ###
# Your own additions in local/.
class Addons(unittest.TestCase):
    def test_they_add_and_a_broken_one_is_named(self):
        with (
            tempfile.TemporaryDirectory() as d,
            mock.patch.object(addons, "ROOT", pathlib.Path(d)),
            mock.patch.dict(addons.problems),
        ):
            mine = pathlib.Path(d) / "local"
            mine.mkdir()
            (mine / "a.py").write_text(
                "COMMON = ['x']\nPARTS = {'house': lambda s, k, f: s}\nJOB_ICONS = {'x': 'box'}\n"
                "ICONS = {'mine': 'local/mine'}\n"
            )
            (mine / "b.py").write_text("1 / 0\n")
            (mine / "test_a.py").write_text("raise SystemExit('a test is not an addition')\n")
            (mine / "recipes.json").write_text('{"mine": {"about": "x"}}')
            with (
                mock.patch.object(addons.traceback, "print_exc"),
                mock.patch.object(addons, "MODULES", addons.load()),
            ):
                self.assertEqual(
                    (addons.every("COMMON"), addons.merged("JOB_ICONS")["x"]),
                    (["allow-player", "x"], "box"),
                )
                site = {"names": ["mine.home.example.com"], "target": "http://127.0.0.1:1"}
                shown = live.apps(
                    {"domain": "home.example.com", "page": {"host": "lab"}},
                    {},
                    {"npm": {"sites": [{**site, "enabled": True}]}},
                )
                self.assertEqual(shown[0]["icon"], "local/mine")
                self.assertEqual(
                    (
                        live.shown("house", lambda *a: "page", 0, 0, 0),
                        live.shown("server", lambda *a: "page", 0, 0, 0),
                    ),
                    (0, "page"),
                )
                self.assertIn(
                    "local/b.py could not be loaded (ZeroDivisionError", addons.problems["b.py"]
                )
            ctx = mock.Mock(root=pathlib.Path(d))
            ctx.code.read, ctx.code.maybe = lambda f: {"dns": {"about": "names"}}, lambda f: None
            self.assertEqual([n for n, _ in rebuild.choices(ctx)], ["dns", "mine", "opnsense"])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | Map | ###
### ------- ###
# The network map.
class Map(unittest.TestCase):
    def draw(self, devices, clients=(), **mine):
        f = good()
        f["proxmox"]["guests"].append(
            {"id": 100, "name": "OPNsense", "running": True, "node": "box"}
        )
        return netmap.build(
            {**SETTINGS, "network": mine},
            f,
            {"devices": devices, "clients": list(clients)},
            {"name": "box"},
        )

    def shape(self, n):
        return {n["name"]: [self.shape(c) for c in n["children"]]}

    def test_what_plugs_into_what(self):
        def d(mac, kind, uplink=""):
            return {
                "name": mac,
                "mac": mac,
                "type": kind,
                "model": "m",
                "uplink": uplink,
                "up": True,
            }

        def c(name, ip, at, port=None):
            return {"name": name, "ip": ip, "at": at, "port": port}

        host = SETTINGS["proxmox_host"]
        got = self.draw(
            [d("switch", "switch"), d("wired", "ap"), d("mesh", "ap", "wired")],
            [
                c("box", host, "switch", 1),
                c("a guest", "10.0.10.77", "switch", 1),
                c("pc", "10.0.10.90", "switch", 5),
                c("plug", "10.0.20.9", "mesh"),
                c("odd", "", "gone"),
            ],
            provider="ISP",
            modem="Modem",
            modem_mode="bridge",
            extra=[{"name": "Garage switch", "under": "switch"}],
        )
        self.assertEqual(
            self.shape(got["root"]),
            {
                "Internet": [
                    {
                        "Modem": [
                            {
                                "OPNsense": [
                                    {
                                        "switch": [
                                            {"wired": [{"mesh": []}]},
                                            {"box": []},
                                            {"Garage switch": []},
                                        ]
                                    }
                                ]
                            }
                        ]
                    }
                ]
            },
        )
        router = got["root"]["children"][0]["children"][0]
        switch = router["children"][0]
        self.assertEqual(
            (
                [x["name"] for x in switch["clients"]],
                [x["name"] for x in router["clients"]],
                router["note"],
            ),
            (["pc"], ["odd"], "Runs on box"),
        )
        self.assertIn("joined by Wi-Fi", switch["children"][0]["children"][0]["note"])
        self.assertEqual(
            [(n["vlan"], n["devices"], n["wifi"]) for n in got["networks"][:2]],
            [(0, 3, [SETTINGS["wifi"]["main"]]), (20, 1, [SETTINGS["wifi"]["iot"]])],
        )

    def test_draws_what_it_can_when_systems_are_down(self):
        empty = dict.fromkeys(labs.SOURCES)
        self.assertEqual(
            self.shape(netmap.build(SETTINGS | {"network": {}}, empty, None, None)["root"]),
            {"Internet": [{"OPNsense": []}]},
        )

    def test_a_public_address_is_never_kept(self):
        import xml.etree.ElementTree as ET

        x = ET.fromstring(
            "<i><wan><ipaddr>10.1.1.5</ipaddr><subnet>24</subnet></wan><opt1><ipaddr>8.8.4.4"
            "</ipaddr><subnet>24</subnet></opt1><opt2><ipaddr>10.2.0.1</ipaddr><subnet>24"
            "</subnet></opt2></i>"
        )
        self.assertEqual([collect.subnet(n) for n in x], ["", "", "10.2.0.0/24"])

    def test_checks_can_be_left_out(self):
        self.assertNotIn(
            "minecraft",
            [r["id"] for r in rules.run(good(), {**SETTINGS, "skip_checks": ["minecraft"]})],
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Runner | ###
### ---------- ###
# Running, stopping and undoing jobs.
class Runner(unittest.TestCase):
    def setUp(self):
        self.lab = labs.Lab(poll=0.01)
        self.lab.refresh = lambda *a, **k: None
        for p in (TMP / "state/runs").glob("*"):
            p.unlink()
        self.log = []

    def run_steps(self, *steps):
        jobs.JOBS["test"] = jobs.Job(
            "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], list(steps))
        )
        self.addCleanup(jobs.JOBS.pop, "test", None)
        return self.wait(self.lab.start(self.lab.preview("test", {})[0]))

    def wait(self, run_id):
        while self.lab.run(run_id)["state"] in ("running", "undoing"):
            time.sleep(0.01)
        with self.lab.lock(wait=5):
            return self.lab.run(run_id)

    def step(self, name, fails=False, undo=True):
        def do():
            self.log.append(name)
            if fails:
                raise jobs.Stop("broke")

        return jobs.Step(name, do, (lambda: self.log.append("undo " + name)) if undo else None)

    # A restore from the command line must not skip a job because the nightly check runs.
    def test_the_command_line_waits_for_what_is_running(self):
        self.lab.patience = 0
        nightly = self.lab.lock()
        nightly.__enter__()
        self.assertRaises(labs.Busy, self.run_steps, self.step("a"))
        threading.Timer(1.5, nightly.__exit__, (None, None, None)).start()
        with (
            mock.patch.object(cli, "Lab", lambda: self.lab),
            mock.patch("builtins.input", return_value="yes"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            jobs.JOBS["test"] = jobs.Job(
                "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], [self.step("b")])
            )
            self.assertEqual(cli.main(["job", "test"]), 0)
        self.assertEqual(self.log, ["b"])

    def test_stops_at_a_failure_and_undoes_in_reverse(self):
        r = self.run_steps(
            self.step("a"), self.step("b", undo=False), self.step("c", fails=True), self.step("d")
        )
        self.assertEqual(
            (r["state"], [s["state"] for s in r["steps"]]),
            ("failed", ["done", "done", "failed", "waiting"]),
        )
        self.assertRaises(jobs.Stop, self.lab.preview, "test", {})
        self.lab.undo(r["id"])
        self.assertEqual(self.wait(r["id"])["state"], "undone")
        self.assertEqual(self.log, ["a", "b", "c", "undo c", "undo a"])
        self.lab.drop(self.lab.preview("test", {})[0])

    def test_a_rebuild_that_was_cut_off(self):
        r = self.run_steps(self.step("a"))
        r["state"] = "running"  # the power went here
        self.lab.save_run(r)
        (TMP / "state/building").write_text("206 photos\n")
        self.lab.recover()
        self.assertRaises(jobs.Stop, self.lab.blocked)
        self.assertEqual(self.lab.half_built(), "206 photos")
        self.assertEqual(self.lab.half_built(clear=True), "206 photos")
        self.lab.blocked()
        self.assertEqual(self.lab.half_built(), "")

    def test_a_plan_can_put_itself_back(self):
        steps = [self.step("a"), self.step("b", fails=True)]
        jobs.JOBS["test"] = jobs.Job(
            "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], steps, alone=True)
        )
        self.addCleanup(jobs.JOBS.pop, "test", None)
        r = self.wait(self.lab.start(self.lab.preview("test", {})[0]))
        self.assertEqual(
            (r["state"], r["error"], self.log), ("undone", "broke", ["a", "b", "undo b", "undo a"])
        )

    def test_undo_is_never_offered_while_checks_run(self):
        seen = []
        self.lab.refresh = lambda *a, **k: (
            time.sleep(0.1),
            seen.append(self.lab.runs()[0]["state"]),
        )
        jobs.JOBS["test"] = jobs.Job(
            "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], [self.step("a", fails=True)])
        )
        self.addCleanup(jobs.JOBS.pop, "test", None)
        run = self.lab.start(self.lab.preview("test", {})[0])
        while self.lab.run(run)["state"] == "running":
            time.sleep(0.01)
        self.assertEqual(seen, ["running"])
        self.lab.undo(run)  # straight away, as a quick click would
        self.assertEqual(self.wait(run)["state"], "undone")

    def test_a_preview_works_once(self):
        jobs.JOBS["test"] = jobs.Job(
            "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], [self.step("a")])
        )
        self.addCleanup(jobs.JOBS.pop, "test", None)
        key, _ = self.lab.preview("test", {})
        self.wait(self.lab.start(key))
        self.assertRaises(jobs.Stop, self.lab.start, key)
        self.assertEqual(self.log, ["a"])

    def confirmed(self, answer, *steps):
        self.lab.confirmed = lambda run, plan: labs.Lab.confirmed(self.lab, run, plan, 0.4)
        jobs.JOBS["test"] = jobs.Job(
            "test", "Test", "", "", lambda c, v: jobs.Plan(["x"], list(steps), confirm="Try it.")
        )
        self.addCleanup(jobs.JOBS.pop, "test", None)
        run = self.lab.start(self.lab.preview("test", {})[0])
        while answer and not self.lab.answers:
            time.sleep(0.005)
        if answer:
            answer(run)
        return self.wait(run)

    def test_a_change_goes_back_unless_someone_says_it_works(self):
        self.assertEqual(self.confirmed(self.lab.keep, self.step("a"))["state"], "done")
        for answer in (None, self.lab.revert):
            self.log.clear()
            r = self.confirmed(answer, self.step("a"), self.step("b", undo=False))
            self.assertEqual(
                (r["state"], r["can_undo"], self.log), ("undone", False, ["a", "b", "undo a"])
            )
        self.assertRaises(jobs.Stop, self.lab.keep, r["id"])
        self.log.clear()
        r = self.confirmed(None, self.step("a"), self.step("b", fails=True))
        self.assertEqual(
            (r["state"], r["error"], self.log), ("undone", "broke", ["a", "b", "undo b", "undo a"])
        )
        self.lab.drop(self.lab.preview("test", {})[0])  # nothing is left in the way

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------ ###
### | Firewall | ###
### ------------ ###
# Firewall rules in words, and changing them.
class Firewall(unittest.TestCase):
    def setUp(self):
        self.facts = good()["opnsense"]
        self.code = {
            r["id"]: {
                "enabled": r["enabled"],
                "sequence": r["sequence"],
                "description": r["description"],
                "interface": {"interface": r["interfaces"], "invert": r["not_interfaces"]},
                "filter": {
                    "action": r["action"],
                    "direction": r["direction"],
                    "quick": r["quick"],
                    "ip_protocol": r["version"],
                    "protocol": r["protocol"],
                    "source": {
                        "net": r["source"],
                        "invert": r["source_not"],
                        "port": r["source_port"],
                    },
                    "destination": {
                        "net": r["destination"],
                        "invert": r["destination_not"],
                        "port": r["destination_port"],
                    },
                },
            }
            for r in self.facts["rules"]
        }
        self.code = {k: firewall.compact(r) for k, r in self.code.items()}
        self.form = dict(
            description="Printer",
            network="opt3",
            action="pass",
            source="opt3",
            source_typed="",
            source_port="",
            destination="typed",
            destination_typed="10.0.0.9",
            protocol="TCP",
            port="631",
            version="inet",
        )

    def test_every_rule_survives_the_form(self):
        for k, r in self.code.items():
            self.assertEqual(
                firewall.built(firewall.form(firewall.as_fact(k, r), self.facts), self.facts, r), r
            )
            self.assertFalse(
                firewall.differs(
                    firewall.as_fact(k, r), next(x for x in self.facts["rules"] if x["id"] == k)
                )
            )

    def test_what_the_form_does_not_show_is_kept(self):
        old = {**next(iter(self.code.values())), "stateful_firewall": {"type": "sloppy", "max": 5}}
        self.assertEqual(
            firewall.built(
                {**firewall.form(firewall.as_fact("", old), self.facts), "description": "New"},
                self.facts,
                old,
            ),
            {**old, "description": "New"},
        )

    def test_mistakes_are_refused(self):
        for wrong in (
            {"version": "inet46"},
            {"destination_typed": "10.0.0.900"},
            {"destination_typed": ""},
            {"destination": "any"},
            {"port": "70000"},
            {"port": "20-10"},
            {"port": "Home_TVs"},
            {"protocol": "any"},
            {"network": ""},
        ):
            with self.subTest(wrong):
                self.assertRaises(jobs.Stop, firewall.built, {**self.form, **wrong}, self.facts)
        self.assertEqual(
            firewall.built(self.form, self.facts)["filter"]["destination"],
            {"net": "10.0.0.9", "port": "631"},
        )

    def ctx(self):
        code = mock.Mock()
        code.read.side_effect = lambda f: copy.deepcopy(self.code)
        code.ids.return_value = {k: k for k in self.code}
        return mock.Mock(
            facts={"opnsense": self.facts}, code=code, settings=SETTINGS, fresh=lambda s: self.facts
        )

    def test_house_rules_hold(self):
        key = lambda text: next(k for k, r in self.code.items() if r["description"] == text)
        ctx = self.ctx()
        for job, v in (
            (firewall.remove_rule, {"rule": key("Block TVs from Internet")}),
            (firewall.switch_rule, {"rule": key("Minecraft no direct internet")}),
            (firewall.move_rule, {"rule": key("Minecraft no direct internet"), "way": "down"}),
            (firewall.add_rule, {**self.form, "before": ""}),
        ):
            with (
                self.subTest(job.__name__),
                self.assertRaisesRegex(jobs.Stop, "would break a house rule"),
            ):
                job(ctx, v)
        open_door = {
            "x": {
                "filter": {"action": "pass", "direction": "in", "protocol": "any"},
                "interface": {"interface": ["wan"]},
            }
        }
        self.assertRaisesRegex(
            jobs.Stop,
            "let the internet in",
            firewall.change,
            ctx,
            self.code,
            {**self.code, **open_door},
            [],
        )
        ctx.code.plan.assert_not_called()

    def test_a_new_rule_lands_where_asked(self):
        ctx, tv = self.ctx(), next(
            k for k, r in self.code.items() if r["description"] == "Block TVs from Internet"
        )
        line = firewall.neighbours(self.code, "opt1")
        plan = firewall.add_rule(
            ctx, {**self.form, "network": "opt1", "source": "opt1", "before": tv}
        )
        (_, edits, expect), _ = ctx.code.plan.call_args
        after = firewall.neighbours(edits[firewall.FILE], "opt1")
        new = after[line.index(tv)]
        self.assertEqual([k for k in after if k != new], line)
        self.assertEqual(expect[f'opnsense_firewall_filter.rule["{new}"]'], "create")
        self.assertTrue(plan.confirm)

    def test_the_view_says_what_is_not_in_the_code(self):
        first, second, *_ = self.code
        gone = {**self.code, "gone": {**self.code[first], "description": "Gone"}}
        gone.pop(first)
        gone[second] = {**gone[second], "description": "Other"}
        rows = {
            r["key"]: r
            for n in firewall.view({"opnsense": self.facts}, gone, {})["networks"]
            for r in n["rules"]
        }
        self.assertEqual(
            (
                rows[first]["managed"],
                rows[second]["differs"],
                firewall.view({"opnsense": self.facts}, gone, {})["gone"],
            ),
            (False, True, ["Gone"]),
        )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Updates | ###
### ----------- ###
# Versions and updates.
class Updates(unittest.TestCase):
    # OPNsense answers from a list, the last one again and again. An
    # exception in it is raised.
    def ctx(self, answers, remote={}):
        self.asked = []

        def call(path, body=None, timeout=0):
            self.asked.append(path.rsplit("/", 1)[1])
            left = answers[self.asked[-1]]
            got = left.pop(0) if len(left) > 1 else left[0]
            if isinstance(got, Exception):
                raise got
            return got

        def run(where, command, **k):
            self.asked.append(command)
            return remote.get(command, "")

        ctx = jobs.Context(TMP / "repo", TMP / "state", SETTINGS, {}, good(), poll=0.001)
        ctx.remote = mock.Mock(run=run)
        for name, value in (
            ("opnsense", mock.Mock(call=call)),
            (
                "proxmox",
                mock.Mock(
                    get=lambda p: {
                        "/nodes": [{"node": "pve"}],
                        "/nodes/pve/status": {"pveversion": "pve-manager/9.2.3/abc"},
                        **{
                            f"/nodes/pve/lxc/{i}/feature?feature=snapshot": {"hasFeature": i != 103}
                            for i in range(101, 105)
                        },
                    }[p]
                ),
            ),
            (
                "ha",
                mock.Mock(
                    get=lambda p: {
                        "state": "on",
                        "attributes": {"installed_version": "1", "latest_version": "2"},
                    }
                ),
            ),
        ):
            p = mock.patch.object(jobs.Context, name, value)
            p.start()
            self.addCleanup(p.stop)
        return ctx

    WAITING = {
        "status": "update",
        "status_msg": "",
        "status_reboot": "1",
        "product": {"product_version": "26.7.11p3", "product_check": {}},
        "all_packages": {"opnsense": {"old": "26.7.11_3", "new": "26.7.12_1", "reason": "upgrade"}},
    }
    THERE = {"status": "none", "product": {"product_version": "26.7.12p1", "product_check": {}}}
    DOWN = clients.ApiError("no answer")

    def test_opnsense(self):
        for name, progress in (
            ("seen restarting", [{"status": "running"}, self.DOWN, {"status": "reboot"}]),
            ("restart missed", [{"status": "running"}, self.DOWN, {"status": "error"}]),
            ("no restart", [{"status": "error"}, {"status": "running"}, {"status": "done"}]),
        ):
            with self.subTest(name), mock.patch("live.internet", return_value={"ms": 9}):
                ctx = self.ctx(
                    {
                        "status": [
                            {
                                **self.WAITING,
                                "all_packages": {
                                    "opnsense": {
                                        "old": "26.7.11_3",
                                        "new": "26.7.12",
                                        "reason": "upgrade",
                                    }
                                },
                            },
                            self.WAITING,
                            self.WAITING,
                            self.DOWN,
                            {"status": "error", "status_msg": "aborted"},
                            self.THERE,
                        ],
                        "update": [{"status": "ok"}],
                        "upgradestatus": progress,
                    }
                )
                plan = updates.update_opnsense(ctx, {})
                self.assertIn("from 26.7.11p3 to 26.7.12", plan.lines[0])
                self.assertEqual(
                    [s.do() or None for s in plan.steps],
                    [None, "now 26.7.12p1", "the internet answers in 9 ms", None],
                )
                self.assertEqual(
                    [a for a in self.asked if "proxmox" in a or a[-3:] == "100"],
                    ["snapshot 100", "keep 100"],
                )
                self.assertTrue(plan.alone)

    def test_home_assistant_has_a_way_back(self):
        have, done, loaded = {"v": "1"}, [], {"state": "loaded"}
        state = lambda: {
            "state": "on",
            "attributes": {"installed_version": have["v"], "latest_version": "2"},
        }
        ha = mock.Mock()
        ha.get = lambda path: (
            state()
            if "/states/" in path
            else {"state": "RUNNING"} if path == "/api/config" else [{"title": "Lights", **loaded}]
        )
        ha.ws = lambda m: [{"last_completed_automatic_backup": f"2027-01-0{1 + len(done)}T01:00"}]

        def service(name, data, timeout=0):
            done.append(name)
            if name == "update/install":
                have["v"] = "2"

        ha.service = service
        ctx = jobs.Context(TMP / "repo", TMP / "state", SETTINGS, {}, good(), poll=0.001)
        ctx.remote = mock.Mock(run=lambda w, c, **k: done.append(c) or "")
        with mock.patch.object(jobs.Context, "ha", ha):
            plan = jobs.update_ha(ctx, {})
            for s in plan.steps:
                s.do()
            want = ["backup/create_automatic", "snapshot 102", "update/install", "pin", "keep 102"]
            self.assertEqual(done, want)
            have["v"] = "1"
            plan = jobs.update_ha(ctx, {})
            plan.steps[1].do()
            plan.steps[1].undo()
        self.assertEqual(done[-2:], ["snapshot 102", "rollback 102"])

    def test_goes_back_only_to_its_own_snapshot(self):
        ctx = mock.Mock()
        first, last = updates.snapshot(ctx, 100)
        ctx.remote.run.side_effect = jobs.Stop("there is already a snapshot")
        self.assertRaises(jobs.Stop, first.do)
        first.undo()
        self.assertIn("still there", last.do())  # and that does not fail the job
        self.assertNotIn("rollback 100", str(ctx.remote.run.mock_calls))
        ctx.remote.run.side_effect = None
        first.do(), first.undo()
        self.assertEqual(ctx.remote.run.mock_calls[-1].args[1], "rollback 100")

    def test_opnsense_leaves_the_rest_alone(self):
        for status, why in (
            (self.THERE, "up to date"),
            ({**self.WAITING, "status": "upgrade"}, "major version"),
            (
                {**self.WAITING, "status": "error", "status_msg": "No address record found"},
                "No address record",
            ),
        ):
            self.assertRaisesRegex(
                jobs.Stop, why, updates.update_opnsense, self.ctx({"status": [status]}), {}
            )
        busy = {
            "status": "none",
            "status_msg": "",
            "product": {"product_version": "26.7", "product_check": None},
        }
        self.assertRaisesRegex(
            jobs.Stop, "Look now", updates.update_opnsense, self.ctx({"status": [busy]}), {}
        )
        self.assertEqual(
            updates.opnsense_row(self.ctx({"status": [busy, busy, self.WAITING]}))["latest"],
            "26.7.12p1",
        )
        refused = clients.ApiError("OPNsense refused access")
        refused.code = 403
        self.assertRaisesRegex(
            clients.ApiError,
            "System: Firmware",
            updates.update_opnsense,
            self.ctx({"status": [refused]}),
            {},
        )

    def test_one_that_does_not_answer_does_not_hide_the_others(self):
        ctx = self.ctx({"status": [self.DOWN]}, {"host-pending": "a\nb\n", "pending 104": "x\n"})
        with mock.patch.object(upgrade, "row", return_value={"version": "2026-01-01"}):
            updates.look(ctx)
        self.addCleanup((TMP / "state/updates.json").unlink)
        rows = {r["id"]: r for r in updates.read(TMP / "state")["rows"]}
        self.assertEqual(
            {k: (r["version"], r["latest"], r["waiting"], r["error"]) for k, r in rows.items()},
            {
                "opnsense": ("", "", 0, "no answer"),
                "proxmox": ("9.2.3", "", 2, ""),
                "home_assistant": ("1", "2", 1, ""),
                "104": ("", "", 1, ""),
                "page": ("2026-01-01", "", 0, ""),
            },
        )

    def test_a_second_host_has_its_own_updates(self):
        ctx = self.ctx({}, {"host-pending two": "a\n", "host-upgrade two": "Installed"})
        ctx.facts["proxmox"]["hosts"] = ["one", "two"]
        plan = updates.update_proxmox(ctx, {"host": "two"})
        self.assertEqual(plan.steps[0].do(), "Installed")
        self.assertRaisesRegex(
            jobs.Stop, "no updates", updates.update_proxmox, ctx, {"host": "one"}
        )
        self.assertEqual(self.asked, ["host-pending two", "host-upgrade two", "host-pending"])

    def test_an_app_and_its_packages(self):
        page = (
            b'<a '
            b'href="https://static.tp-link.com/upload/software/2026/a/Omada_Network_Application_v6.4.0.53_linux_x64_1.deb">'
            b'<a '
            b'href="https://static.tp-link.com/upload/software/2026/b/Omada_Network_Application_v6.10.0.1_linux_x64_2.deb">'
        )
        with mock.patch("updates.request", return_value=page):
            self.assertEqual(updates.newest("omada"), "6.10.0.1")
            ctx = self.ctx({}, {"app 101 omada": "6.4.0.53\n", "status 101": "status: running"})
            ctx.facts["proxmox"]["guests"].append(
                {"id": 101, "name": "omada", "kind": "LXC", "running": True, "node": "pve"}
            )
            plan = jobs.update_container(ctx, {"container": "101"})
            self.assertEqual(
                [s.label for s in plan.steps],
                ["Take a snapshot", "Update the app", "Check it works", "Delete the snapshot"],
            )
            self.assertRaisesRegex(jobs.Stop, "still 6.4.0.53", plan.steps[1].do)
            self.assertIn("app-update 101", self.asked)
            same = self.ctx({}, {"app 101 omada": "6.10.0.1"})
            same.facts = ctx.facts
            self.assertRaisesRegex(
                jobs.Stop, "up to date", jobs.update_container, same, {"container": "101"}
            )
            old = self.ctx({}, {"app 101 omada": ""})
            old.facts = ctx.facts
            self.assertTrue(updates.container_row(old, 101, "omada")["unknown"])
            self.assertRaisesRegex(
                jobs.Stop, "can't be read here", jobs.update_container, old, {"container": "101"}
            )

    def test_a_look_after_an_update_is_not_lost(self):
        ctx, looked = self.ctx({}), []
        with mock.patch.object(
            updates, "save", lambda _, f: f.get("unfinished") and looked.append(1)
        ):
            updates.running.acquire()  # one is busy
            more = [threading.Thread(target=updates.look, args=(ctx,)) for _ in range(3)]
            for t in more:
                t.start()
            time.sleep(0.2)
            self.assertEqual(looked, [])
            updates.running.release()
            for t in more:
                t.join(20)
        self.assertEqual(looked, [1])  # one waited, and the others would only repeat it

    def test_a_look_that_is_cut_off_keeps_what_it_found(self):
        ctx = self.ctx({}, {"pending 104": "\n", "host-pending": "\n"})  # nothing: an empty line
        guest = lambda i, n: {"id": i, "name": n, "kind": "LXC", "running": True, "node": "pve"}
        ctx.facts["proxmox"]["guests"] = [guest(104, "dns"), guest(102, "y")]
        row = lambda i: {"id": i, "version": "1", "waiting": 2, "latest": "", "error": ""}
        updates.save(ctx.state, {"at": 1, "rows": [row("102"), row("104"), row("gone")]})
        ask = ctx.remote.run

        def run(where, command, **k):
            if command == "pending 102":
                raise SystemExit  # the page restarts
            return ask(where, command)

        ctx.remote.run = run
        self.assertRaises(SystemExit, updates.look, ctx)
        now = updates.read(ctx.state)
        rows = {r["id"]: r["waiting"] for r in now["rows"]}
        self.assertEqual((rows["104"], rows["102"], "gone" in rows), (0, 2, False))
        self.assertEqual(rows["proxmox"], 0)
        self.assertEqual((now["at"], now["unfinished"]), (1, True))
        ctx.remote.run = ask
        updates.look(ctx)
        now = updates.read(ctx.state)
        self.assertEqual([r["waiting"] for r in now["rows"] if r["id"] == "102"], [0])
        self.assertNotIn("unfinished", now)

    def test_all_containers_at_once(self):
        ctx = self.ctx(
            {},
            {
                "pending 104": "a/x\nb/x\n",
                "pending 101": "c/x\n",
                "status 101": "status: stopped",
                "status 104": "status: running",
            },
        )
        guest = lambda i, n: {"id": i, "name": n, "kind": "LXC", "running": True, "node": "pve"}
        ctx.facts["proxmox"]["guests"] = [guest(104, "dns"), guest(101, "x"), guest(102, "y")]
        ctx.settings = {**ctx.settings, "health": {}}
        row = lambda i: {"id": str(i), "version": "", "waiting": 2, "latest": "", "error": ""}
        updates.save(ctx.state, {"at": 1, "rows": [row(104), row(101), row(102)]})
        waits = lambda: [r["waiting"] for r in updates.read(ctx.state)["rows"]]
        plan = jobs.update_containers(ctx, {})
        self.assertEqual(waits(), [2, 2, 0])  # 102 turned out to be up to date
        self.assertEqual([s.label for s in plan.steps], ["Update 104 dns", "Update 101 x"])
        self.asked.clear()
        plan.steps[0].do()
        self.assertEqual(self.asked, ["snapshot 104", "upgrade 104", "status 104", "keep 104"])
        self.assertEqual(waits(), [0, 2, 0])
        self.asked.clear()
        self.assertRaisesRegex(jobs.Stop, "101 x was put back.*not running", plan.steps[1].do)
        self.assertEqual(self.asked, ["snapshot 101", "upgrade 101", "status 101", "rollback 101"])
        # One whose disk can't make snapshots is named, and doesn't stop the others.
        ctx.remote.run = lambda where, command, **k: "a/x\n"
        ctx.facts["proxmox"]["guests"] = [guest(103, "file"), guest(104, "dns")]
        plan = jobs.update_containers(ctx, {})
        self.assertEqual([s.label for s in plan.steps], ["Update 104 dns"])
        self.assertRegex(
            plan.lines[-1], "103 file is left out: .*may hold containers.*root disk to local"
        )
        # One that doesn't answer before its update can't be checked after it.
        with socket.create_server(("127.0.0.1", 0)) as door:
            ctx.settings["health"] = {"104": "127.0.0.1:%d" % door.getsockname()[1]}
            self.assertEqual(len(jobs.update_containers(ctx, {}).steps), 1)
        self.assertRaisesRegex(
            jobs.Stop, "104 dns is left out: .*does not answer now", jobs.update_containers, ctx, {}
        )
        ctx.remote.run = lambda where, command, **k: ""
        ctx.facts["proxmox"]["guests"] = [guest(102, "y")]
        self.assertRaisesRegex(jobs.Stop, "Every container", jobs.update_containers, ctx, {})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------- ###
### | Way | ###
### ------- ###
# Reaching Proxmox while Nginx Proxy Manager is gone.
class Way(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.dir = TMP / "way"
        cls.dir.mkdir()
        run = lambda *a: subprocess.run(
            ["openssl", *a], cwd=cls.dir, check=True, capture_output=True
        )
        # The way Proxmox makes them, without the key usage that older ones lack.
        (cls.dir / "old.cnf").write_text(
            "[req]\ndistinguished_name=d\nx509_extensions=x\n[d]\n[x]\n"
            "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid:always,issuer\n"
            "basicConstraints=CA:TRUE\n"
        )
        for ca in ("ca", "other"):
            run(
                "req",
                "-config",
                "old.cnf",
                "-batch",
                "-days",
                "30",
                "-new",
                "-x509",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-keyout",
                ca + ".key",
                "-out",
                ca + ".pem",
                "-subj",
                "/CN=Proxmox Virtual Environment/OU=x/O=PVE Cluster Manager CA/",
            )
        run(
            "req",
            "-batch",
            "-new",
            "-nodes",
            "-newkey",
            "rsa:2048",
            "-keyout",
            "ssl.key",
            "-out",
            "ssl.csr",
            "-subj",
            "/OU=PVE Cluster Node/CN=pve.home",
            "-addext",
            "basicConstraints=CA:FALSE",
            "-addext",
            "extendedKeyUsage=serverAuth",
            "-addext",
            "subjectAltName=IP:127.0.0.1,DNS:pve",
        )
        run(
            "x509",
            "-req",
            "-in",
            "ssl.csr",
            "-days",
            "30",
            "-out",
            "ssl.pem",
            "-CA",
            "ca.pem",
            "-CAkey",
            "ca.key",
            "-CAcreateserial",
            "-copy_extensions",
            "copyall",
        )

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                known = "Authorization" in self.headers
                self.send_response(404 if self.server.empty else 200 if known else 401)
                self.end_headers()
                self.wfile.write(b'{"data": "direct"}')

            def log_message(self, *a):
                pass

        def serve(port, tls):
            s = http.server.ThreadingHTTPServer(("127.0.0.1", port), Answer)
            s.empty = not tls
            if tls:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(cls.dir / "ssl.pem", cls.dir / "ssl.key")
                s.socket = context.wrap_socket(s.socket, server_side=True)
            threading.Thread(target=s.serve_forever, daemon=True).start()
            cls.addClassCleanup(s.server_close)
            cls.addClassCleanup(s.shutdown)
            return s

        serve(8006, True)
        cls.proxy = serve(0, False)
        cls.name = f"http://127.0.0.1:{cls.proxy.server_port}"

    def way(self, name, ca="ca"):
        clients._way.clear()
        self.settings = {
            **SETTINGS,
            "proxmox_host": "127.0.0.1",
            "urls": {**SETTINGS["urls"], "proxmox": name},
        }
        with mock.patch("clients.PROXMOX_CA", str(self.dir / (ca + ".pem"))):
            return clients.proxmox_way(self.settings)

    def test_home_assistant_over_https(self):
        trusting = ssl.create_default_context(cafile=self.dir / "ca.pem")
        trusting.verify_flags &= ~ssl.VERIFY_X509_STRICT
        ha = clients.HomeAssistant(
            {"urls": {"home_assistant": "https://127.0.0.1:8006"}}, {"ha_token": "x"}
        )
        # The server here has no live connection. Its answer shows the encryption worked.
        with mock.patch("clients.tls", lambda: trusting):
            with self.assertRaisesRegex(clients.ApiError, "refused the live connection"):
                ha.ws({"type": "x"})

    def test_the_name_first_then_the_ip(self):
        direct = ("https://127.0.0.1:8006", str(self.dir / "ca.pem"))
        self.addCleanup(setattr, self.proxy, "empty", True)
        self.assertEqual(self.way("https://127.0.0.1:1"), direct)
        self.assertEqual(
            clients.Proxmox(self.settings, {"proxmox_view_token": "x"}).get("/nodes"), "direct"
        )
        env = jobs.Code(
            TMP / "repo",
            TMP / "state",
            self.settings,
            {"proxmox_build_token": "x", "state_passphrase": "x"},
        ).env("proxmox")
        self.assertEqual((env["PROXMOX_VE_ENDPOINT"], env["SSL_CERT_FILE"]), direct)
        self.assertEqual(self.way(self.name), direct)  # a proxy that is back, but without its sites
        self.proxy.empty = False
        self.assertEqual(self.way(self.name), (self.name, None))
        env = jobs.Code(
            TMP / "repo",
            TMP / "state",
            self.settings,
            {"proxmox_build_token": "x", "state_passphrase": "x"},
        ).env("proxmox")
        self.assertEqual(
            (env["PROXMOX_VE_ENDPOINT"], "SSL_CERT_FILE" in env),
            (self.name, "SSL_CERT_FILE" in os.environ),
        )

    def test_the_address_the_installer_wrote_down(self):
        wrote = self.dir / "proxmox-direct"
        self.addCleanup(wrote.unlink)
        wrote.write_text("https://localhost:8006\n")  # not a name in this certificate
        self.assertEqual(self.way("https://127.0.0.1:1"), ("https://127.0.0.1:1", None))
        wrote.write_text("https://pve:8006\n")
        real = socket.getaddrinfo
        with mock.patch(
            "socket.getaddrinfo",
            lambda host, *a, **k: real("127.0.0.1" if host == "pve" else host, *a, **k),
        ):
            self.assertEqual(
                self.way("https://127.0.0.1:1"), ("https://pve:8006", str(self.dir / "ca.pem"))
            )

    def test_never_an_unknown_certificate(self):
        self.assertEqual(self.way("https://127.0.0.1:1", "other"), ("https://127.0.0.1:1", None))
        self.assertEqual(self.way("https://127.0.0.1:1", "none"), ("https://127.0.0.1:1", None))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Refused | ###
### ----------- ###
# What a refusal by OPNsense says.
class Refused(unittest.TestCase):
    def test_a_refusal_names_the_privileges(self):
        code = jobs.Code(
            TMP / "repo",
            TMP / "state",
            SETTINGS,
            {k: "x" for k in ("opnsense_jobs_key", "opnsense_jobs_secret", "state_passphrase")},
        )
        with mock.patch(
            "code_tools.subprocess.run",
            return_value=mock.Mock(
                returncode=1,
                stderr="Unable to read firewall filter, got error: status code non-200; status "
                "code 403",
            ),
        ):
            self.assertRaisesRegex(
                clients.ApiError, "Rules \\[new\\].*Alias: Edit", code.tofu, "opnsense", "plan"
            )

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | Lists | ###
### --------- ###
# The firewall's lists.
class Lists(unittest.TestCase):
    def setUp(self):
        self.facts = good()["opnsense"]
        self.code = {
            n: firewall.compact({"name": n, **a}) for n, a in self.facts["aliases"].items()
        }
        code = mock.Mock(read=lambda f: copy.deepcopy(self.code))
        self.ctx = mock.Mock(
            facts={"opnsense": self.facts}, code=code, settings=SETTINGS, fresh=lambda s: self.facts
        )

    def test_lines_are_checked(self):
        f = {"opnsense": self.facts}
        ok = {
            "host": "10.0.0.5, 10.0.0.9-10.0.0.12\nOmada_APs",
            "network": "10.0.0.0/24\n!10.0.0.9",
            "port": "443\n1000-2000\nCloud_Web_Access",
            "mac": "AA-BB-CC-DD-EE-FF",
        }
        self.assertEqual(
            [lists.content(t, k, f) for k, t in ok.items()],
            [
                ["10.0.0.5", "10.0.0.9-10.0.0.12", "Omada_APs"],
                ["!10.0.0.9", "10.0.0.0/24"],
                ["1000:2000", "443", "Cloud_Web_Access"],
                ["aa:bb:cc:dd:ee:ff"],
            ],
        )
        for kind, bad in (
            ("host", "10.0.0.0/24"),
            ("host", "10.0.0.9-10.0.0.1"),
            ("host", "10.0.0.9-fd00::1"),
            ("network", "office"),
            ("network", "Mine"),
            ("port", "0"),
            ("port", "70000"),
            ("port", "Home_TVs"),
            ("mac", "aa:bb"),
            ("mac", "Home_TVs"),
            ("host", " \n"),
        ):
            with self.subTest(bad):
                self.assertRaises(jobs.Stop, lists.content, bad, kind, f, "Mine")
        self.assertEqual(
            lists.content("printer.lan", "host", f, old=["printer.lan"]), ["printer.lan"]
        )

    def test_house_rules_and_uses_hold(self):
        tvs, inside = SETTINGS["aliases"]["tvs"], SETTINGS["aliases"]["internal"]
        with self.assertRaisesRegex(jobs.Stop, "would break a house rule"):
            lists.edit_list(self.ctx, {"list": inside, "content": "10.0.0.0/8", "description": ""})
        self.assertRaisesRegex(
            jobs.Stop, "still used by the rule", lists.remove_list, self.ctx, {"list": tvs}
        )
        self.ctx.code.plan.assert_not_called()
        plan = lists.edit_list(
            self.ctx, {"list": tvs, "content": "02:00:00:00:00:61", "description": "TVs"}
        )
        self.assertEqual(self.ctx.code.plan.call_args.args[2], {lists.address(tvs): "update"})
        self.assertTrue(plan.confirm)

    def test_the_view_says_what_differs(self):
        self.code.pop("Omada_APs")
        self.code["Home_TVs"]["content"] = []
        self.code["Old"] = {"name": "Old", "type": "host"}
        v = lists.view({"opnsense": self.facts}, self.code)
        self.assertEqual(
            (
                {a["name"] for a in v["aliases"] if a["missing"]},
                {a["name"] for a in v["aliases"] if a["differs"]},
                v["lists_gone"],
            ),
            ({"Omada_APs"}, {"Home_TVs"}, ["Old"]),
        )
        self.assertFalse(
            any(a["missing"] for a in lists.view({"opnsense": self.facts}, {})["aliases"])
        )

    def test_an_address_goes_in_and_out_once(self):
        self.assertTrue(lists.put(self.ctx, "Omada_APs", "10.0.0.8", True))
        self.assertIn(
            "10.0.0.8", self.ctx.code.plan.call_args.args[1][lists.FILE]["Omada_APs"]["content"]
        )
        self.ctx.code.plan.reset_mock()
        self.assertTrue(lists.put(self.ctx, "Omada_APs", "10.0.0.8", False))
        self.ctx.code.plan.assert_not_called()
        self.assertFalse(lists.put(self.ctx, "Nothing", "10.0.0.8", True))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------- ###
### | Wifi | ###
### -------- ###
# Wi-Fi networks, access points and switches.
class Wifi(unittest.TestCase):
    AP, SWITCH, NEW = "AA-00-00-00-00-02", "AA-00-00-00-00-01", "AA-00-00-00-00-09"

    def setUp(self):
        self.air, self.files, self.log = (
            FakeOmada(),
            {wifi.FILE: {}, lists.FILE: {}, "opnsense/reservations.json": {}},
            [],
        )
        net = good()["opnsense"]
        self.clients = {
            "u1": {
                "enabled": "1",
                "name": "Basement-AP",
                "secret": "SECRET-radius",
                "ip": "10.0.10.6",
                "require_ma": "1",
            }
        }

        def call(path, body=None, timeout=0):
            self.log.append((path, body))
            if "searchClient" in path:
                return {
                    "rows": [
                        {"uuid": u, **{k: c[k] for k in ("enabled", "name", "secret", "ip")}}
                        for u, c in self.clients.items()
                    ]
                }
            return (
                {"client": dict(self.clients[path.rsplit("/", 1)[1]])}
                if "getClient" in path
                else {"status": "done" if "alias" in path else "running"}
            )

        def save(path, body):
            self.log.append((path, body))
            if "addClient" in path:
                self.clients[f"u{len(self.clients) + 1}"] = body["client"]
            else:
                del self.clients[path.rsplit("/", 1)[1]]

        self.ctx = mock.Mock(
            omada=self.air,
            settings=SETTINGS,
            wait=self.wait,
            opnsense=mock.Mock(call=call, save=save),
        )
        self.ctx.facts = {"opnsense": net, "omada": collect.omada(self.air)}
        self.ctx.fresh = lambda source: collect.omada(self.air) if source == "omada" else net
        self.ctx.code.read.side_effect = lambda f: copy.deepcopy(self.files[f])
        self.ctx.code.maybe.side_effect = lambda f: copy.deepcopy(self.files.get(f))
        self.ctx.code.write.side_effect = self.files.__setitem__
        self.ctx.code.plan.side_effect = lambda *a: mock.Mock(
            text="plan",
            apply=lambda: self.log.append(("apply", a[1])),
            undo=lambda: self.log.append(("undo", a[1])),
        )
        self.go("copy-wifi")
        self.start, self.air.calls = copy.deepcopy(self.air.ssids), []

    def wait(self, what, check, minutes):
        return check() or self.fail(what)

    def plan(self, job, **v):
        return jobs.JOBS[job].plan(self.ctx, jobs.clean(jobs.JOBS[job], v, self.ctx))

    def go(self, job, **v):
        p = self.plan(job, **v)
        for s in p.steps:
            s.do()
        return p

    def back(self, p):
        for s in reversed(p.steps):
            if s.undo:
                s.undo()

    def edit(self, network, **v):
        return {**wifi.form(network, self.files[wifi.FILE][network]), **v}

    def key(self, name):
        return next(
            s["pskSetting"]["securityKey"] for s in self.air.ssids.values() if s["name"] == name
        )

    def stops(self, words, job, **v):
        self.assertRaisesRegex(jobs.Stop, words, self.plan, job, **v)

    def test_no_password_leaves_memory(self):
        p = self.plan("edit-wifi", **self.edit(GUEST, password="SECRET new password"))
        kept = json.dumps(
            [
                self.files,
                self.ctx.facts,
                wifi.view(self.ctx.facts, self.files[wifi.FILE], True),
                p.lines,
                p.warning,
                p.detail,
                [s.label for s in p.steps],
            ]
        )
        self.assertNotIn("SECRET", kept)
        self.assertEqual(sorted(self.files[wifi.FILE]), sorted((MAIN, IOT, GUEST)))

    def test_change_one_and_put_it_back(self):
        p = self.go(
            "edit-wifi",
            **self.edit(GUEST, name="Friends", vlan="40", bands="2.4", password="a new password"),
        )
        self.assertTrue(p.confirm)
        s = self.air.ssids["c"]
        self.assertEqual(
            (s["name"], s["vlanId"], s["band"], self.key("Friends")),
            ("Friends", 40, 1, "a new password"),
        )
        self.assertIn("Friends", self.files[wifi.FILE])
        self.assertNotIn(GUEST, self.files[wifi.FILE])
        self.back(p)
        self.assertEqual({k: s[k] for k in self.start["c"]}, self.start["c"])
        self.assertIn(GUEST, self.files[wifi.FILE])
        self.go("edit-wifi", **self.edit(GUEST, hidden="yes"))
        sent = self.air.calls[-1][2]
        self.assertEqual(
            (sent["pskSetting"]["securityKey"], sent["vlanSetting"], sent["vlanId"]),
            (self.start["c"]["pskSetting"]["securityKey"], self.start["c"]["vlanSetting"], 30),
        )
        self.stops("Nothing is different", "edit-wifi", **self.edit(GUEST))

    def test_house_rules_and_limits(self):
        self.stops("house rule", "edit-wifi", **self.edit(MAIN, vlan="20"))
        self.stops("house rule", "edit-wifi", **self.edit(MAIN, name="Other"))
        self.stops("house rule", "edit-wifi", **self.edit(IOT, security="wpa23"))
        self.stops("house rule", "remove-wifi", network=IOT)
        self.stops("runs the house", "switch-wifi", network=MAIN)
        self.stops(
            "6 GHz needs WPA3", "edit-wifi", **self.edit(GUEST, bands="5+6", security="wpa2")
        )
        self.stops("already has", "edit-wifi", **self.edit(GUEST, name=IOT))
        self.assertEqual(self.air.calls, [])

    def test_a_hidden_password_is_not_lost(self):
        self.air.ssids["c"]["pskSetting"]["securityKey"] = "********"
        self.stops("Type the password", "edit-wifi", **self.edit(GUEST, hidden="yes"))
        self.go("switch-wifi", network=GUEST)
        self.assertEqual([c[1].rsplit("/", 1)[1] for c in self.air.calls], ["enable"])
        self.assertFalse(self.files[wifi.FILE][GUEST]["enabled"])

    def test_success_that_was_not(self):
        self.air.ignore = ("vlanId",)
        p = self.plan("edit-wifi", **self.edit(GUEST, vlan="40"))
        p.steps[0].do()
        self.assertRaisesRegex(jobs.Stop, "did not take", p.steps[1].do)

    def test_add_and_delete(self):
        new = dict(
            name="Garage",
            bands="2.4+5",
            vlan="20",
            security="wpa2",
            password="long enough",
            guest="no",
            hidden="no",
        )
        p = self.go("add-wifi", **new)
        self.assertEqual(
            (self.files[wifi.FILE]["Garage"]["vlan"], self.key("Garage")), (20, "long enough")
        )
        self.stops("already has", "add-wifi", **new)
        self.back(p)
        self.assertNotIn("Garage", [s["name"] for s in self.air.ssids.values()])
        self.assertNotIn("Garage", self.files[wifi.FILE])
        self.stops("Password", "add-wifi", **{**new, "password": "short"})
        p = self.go("remove-wifi", network=GUEST)
        self.assertIn("MAC filter", p.warning)
        self.assertNotIn(GUEST, self.files[wifi.FILE])
        self.back(p)
        self.assertEqual(
            (self.key(GUEST), collect.omada(self.air)["networks"]),
            (self.start["c"]["pskSetting"]["securityKey"], self.ctx.facts["omada"]["networks"]),
        )

    def test_drift(self):
        self.air.ssids["c"].update(vlanId=20, vlanSetting=None)
        view = wifi.view(
            {**self.ctx.facts, "omada": collect.omada(self.air)}, self.files[wifi.FILE], True
        )
        self.assertEqual([n["name"] for n in view["networks"] if n["differs"]], [GUEST])
        self.stops("outside this page", "edit-wifi", **self.edit(GUEST, hidden="yes"))
        self.go("match-wifi")
        self.assertEqual(self.air.ssids["c"]["vlanId"], 30)
        self.stops("already matches", "match-wifi")

    def test_a_new_access_point_can_ask_radius(self):
        self.assertEqual([d["mac"] for d in self.ctx.facts["omada"]["pending"]], [self.NEW])
        self.assertNotIn(self.NEW, [d["mac"] for d in self.ctx.facts["omada"]["devices"]])
        v = dict(device=self.NEW, name="Upstairs hall")
        self.stops("fixed address", "add-omada-device", **v)
        self.stops("in use by Phone", "add-omada-device", **v, address="10.0.10.60")
        self.stops("not in the network", "add-omada-device", **v, address="10.0.20.8")
        self.stops(
            "both the user name", "add-omada-device", **v, address="10.0.10.8", username="admin"
        )
        self.air.next_address = "10.0.10.8"
        p = self.go("add-omada-device", **v, address="10.0.10.8")
        self.assertEqual(
            self.clients["u2"],
            {
                "enabled": "1",
                "name": "Upstairs-hall",
                "secret": "SECRET-radius",
                "ip": "10.0.10.8",
                "require_ma": "1",
            },
        )
        self.assertIn(("firewall/alias_util/add/Omada_APs", {"address": "10.0.10.8"}), self.log)
        self.assertEqual(
            (self.air.rows[self.NEW]["name"], self.air.rows[self.NEW]["ip"]),
            ("Upstairs hall", "10.0.10.8"),
        )
        self.assertNotIn("SECRET", json.dumps([p.lines, p.warning]))
        labels = [s.label for s in p.steps]
        self.assertLess(labels.index("Let it ask RADIUS"), labels.index("Add it to Omada"))
        self.back(p)
        self.assertEqual((sorted(self.clients), self.air.rows[self.NEW]["status"]), (["u1"], 2))
        self.air.adopt_error = -39003
        p = self.plan("add-omada-device", **v, address="10.0.10.8")
        self.assertRaisesRegex(
            jobs.Stop, "earlier setup", next(s for s in p.steps if s.label == "Add it to Omada").do
        )
        self.air.calls = []
        next(s for s in p.steps if s.label == "Add it to Omada").undo()
        self.assertEqual(self.air.calls, [])

    def test_devices(self):
        p = self.go("change-omada-device", device=self.AP, name="Cellar", light="0")
        self.assertEqual((self.air.rows[self.AP]["name"], self.air.lights[self.AP]), ("Cellar", 0))
        self.back(p)
        self.assertEqual(
            (self.air.rows[self.AP]["name"], self.air.lights[self.AP]), ("Basement", 2)
        )
        self.stops("through it", "remove-omada-device", device=self.SWITCH)
        self.files["opnsense/reservations.json"] = {
            self.AP.lower().replace("-", ":"): {"address": "10.0.10.6"}
        }
        self.go("remove-omada-device", device=self.AP)
        self.assertEqual(
            (self.clients, self.air.rows[self.AP]["status"], self.log[-1]),
            ({}, 2, ("apply", {"opnsense/reservations.json": {}})),
        )
        self.assertIn(("firewall/alias_util/delete/Omada_APs", {"address": "10.0.10.6"}), self.log)
        self.stops("only access point", "remove-omada-device", device="AA-00-00-00-00-03")

    def test_ports(self):
        port = lambda n, **v: {
            "port": f"{self.SWITCH} {n}",
            "name": self.air.port_rows[n - 1]["name"],
            "profile": "all",
            "on": "yes",
            **v,
        }
        p = self.go("change-port", **port(4, name="TV", profile="iot", on="no"))
        self.assertEqual(
            [self.air.port_rows[3][k] for k in ("name", "profileId", "status")], ["TV", "iot", 0]
        )
        self.assertTrue(p.confirm)
        self.back(p)
        self.assertEqual(
            [self.air.port_rows[3][k] for k in ("name", "profileId", "status")], ["Spare", "all", 1]
        )
        self.stops("the server's", "change-port", **port(1, on="no"))
        self.assertFalse(self.go("change-port", **port(1, name="Rack")).confirm)
        self.stops("settings of its own", "change-port", **port(3, profile="iot"))
        # the change above went into the code, and an outside one goes back
        code = copy.deepcopy(self.files[wifi.GEAR])
        self.assertEqual(code[self.SWITCH]["ports"]["1"]["name"], "Rack")
        self.stops("already matches", "match-wifi")
        self.air.port_rows[3].update(name="Mystery", profileId="iot")
        self.air.rows[self.AP]["name"] = "Loft"
        self.go("match-wifi")
        self.assertEqual(
            [self.air.port_rows[3][k] for k in ("name", "profileId")], ["Spare", "all"]
        )
        self.assertEqual(self.air.rows[self.AP]["name"], "Basement")
        self.assertEqual(self.files[wifi.GEAR], code)
        self.air.port_rows[0]["status"] = 0  # the server's own port is never touched
        self.stops("the server's", "match-wifi")
        self.air.port_rows[0]["status"] = 1
        self.air.people = self.air.people[1:]
        self.stops("can't tell which port", "change-port", **port(4, on="no"))

    # Everything else is copied without a password, compared, and never changed.
    def test_the_rest_of_omada_is_in_the_code(self):
        code = self.files[wifi.REST]
        self.assertEqual(
            code["RADIUS profiles"]["Firewall"],
            {
                "servers": [{"address": "10.0.10.1", "port": 1812}],
                "accounting": False,
                "sets_vlan": True,
            },
        )
        asks = code["networks that ask RADIUS"]["networks that ask RADIUS"]
        self.assertEqual((asks["networks"], asks["profile"]), ([MAIN], "Firewall"))
        self.assertEqual(
            code["port profiles"]["All"],
            {"untagged": "Main (VLAN 1)", "tagged": ["IoT (VLAN 20)"], "also_untagged": []},
        )
        self.assertEqual(
            {k: v for k, v in code["radios"].items() if k.startswith("Basement")},
            {
                "Basement, 2.4 GHz": {
                    "on": True,
                    "channel": "6",
                    "width": "20 MHz",
                    "power": "14 dBm",
                },
                "Basement, 5 GHz": {
                    "on": True,
                    "channel": "automatic",
                    "width": "automatic, up to 160 MHz",
                    "power": "automatic",
                },
                "Basement, 6 GHz": {"on": False},
            },
        )
        self.assertEqual(code["speed limits"], {"Default": {"downLimit": 0, "name": "Default"}})
        self.assertEqual(code["SSH"]["SSH"], {"sshEnable": False, "somePassword": "(left out)"})
        secrets = [d["pskSetting"]["securityKey"] for d in self.air.ssids.values()]
        text = json.dumps(self.files)
        for word in ("SECRET", *filter(None, secrets)):
            self.assertNotIn(word, text)
        self.stops("already has everything", "copy-wifi")
        # a change made from the page is no difference
        done = [
            self.go("edit-wifi", **self.edit(GUEST, hidden="yes")),
            self.go("change-omada-device", device=self.AP, name="Loft", light="keep"),
        ]
        self.assertIn("Loft, 5 GHz", self.files[wifi.REST]["radios"])
        self.stops("already matches", "match-wifi")
        for p in reversed(done):
            self.back(p)
        self.assertEqual(self.files[wifi.REST], code)
        self.air.calls = []

        self.air.mac_auth["enable"] = False
        self.air.radio["radioSetting2g"]["channel"] = "11"
        self.stops("Different in Omada: networks that ask RADIUS, .* This job can't", "match-wifi")
        self.stops(r"Different .* RADIUS, Basement, 2.4 GHz \(radios\), Upstairs", "match-wifi")
        self.assertEqual(self.air.calls, [])
        self.air.mac_auth = None
        self.stops("Not checked: networks that ask RADIUS. Omada answered", "match-wifi")
        # what can't be read is not taken for gone
        self.air.radius, radius = None, self.air.radius
        p = self.go("copy-wifi")
        self.assertIn("RADIUS profiles", self.files[wifi.REST])
        self.assertTrue(any("Changed: Basement, 2.4 GHz (radios)" in x for x in p.lines))
        self.air.radius = radius
        self.back(p)
        self.assertEqual(self.files[wifi.REST], code)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ------------------ ###
### | TailscaleRules | ###
### ------------------ ###
# Tailscale's access rules.
class TailscaleRules(unittest.TestCase):
    TEXT = """// Family
{
	"groups": {"group:kids": ["a@example.com"]}, // both
	"grants": [
		// admins
		{"src": ["autogroup:admin"], "dst": ["*"], "ip": ["*"]},
		/* games */ {"src": ["group:kids"], "dst": ["10.0.0.1"], "ip": ["tcp:443"], "via": ["tag:x"]},
	],
}
"""
    NEW = {"who": "group:kids, b@example.com", "to": "tag:tv", "ports": ""}

    def test_changes_leave_the_rest_alone(self):
        said = lambda text: [tailnet.sentence(r) for r in tailnet.rows(text)]
        self.assertEqual(
            said(self.TEXT),
            ["Admins can reach everything", "The group 'kids' can reach 10.0.0.1 on port tcp:443"],
        )
        for text in (
            tailnet.added(self.TEXT, self.NEW),
            tailnet.replaced(self.TEXT, "grants-1", self.NEW),
            tailnet.removed(self.TEXT, "grants-1"),
        ):
            for kept in ("// Family", "// both", "// admins"):
                self.assertIn(kept, text)
        self.assertEqual(
            said(tailnet.added(self.TEXT, self.NEW))[2],
            "The group 'kids' and b@example.com can reach devices tagged 'tv'",
        )
        self.assertEqual(
            tailnet.rows(tailnet.replaced(self.TEXT, "grants-1", self.NEW))[1]["value"]["via"],
            ["tag:x"],
        )
        self.assertEqual(said(tailnet.removed(self.TEXT, "grants-1")), said(self.TEXT)[:1])
        self.assertNotIn("admins", tailnet.removed(self.TEXT, "grants-0"))
        self.assertEqual(
            said(tailnet.removed(tailnet.removed(self.TEXT, "grants-0"), "grants-0")), []
        )

    def test_the_older_kind_and_an_empty_policy(self):
        old = '{"acls": [{"action": "accept", "src": ["*"], "dst": ["[fd7a::1]:22,80"]}]}'
        self.assertEqual(
            tailnet.sentence(tailnet.rows(old)[0]),
            "Everyone and everything can reach [fd7a::1] on port 22, 80",
        )
        self.assertEqual(
            tailnet.rows(tailnet.added(old, self.NEW))[1]["value"],
            {"action": "accept", "src": ["group:kids", "b@example.com"], "dst": ["tag:tv:*"]},
        )
        self.assertEqual(len(tailnet.rows(tailnet.added("{}", self.NEW))), 1)
        self.assertEqual(len(tailnet.rows(tailnet.added('{"grants": []}', self.NEW))), 1)

    def test_jobs(self):
        now, files = {"text": self.TEXT}, {tailnet.FILE: "", tailnet.ADOPT: {}}
        ctx = mock.Mock(
            tailscale=mock.Mock(policy=lambda: now["text"]), wait=lambda what, check, *a: check()
        )
        ctx.code.read.side_effect = files.get
        ctx.code.write.side_effect = files.__setitem__

        def plan(part, edits, expect):
            old = dict(files)
            files.update(edits)

            def undo():
                files.update(old)
                now["text"] = old[tailnet.FILE]

            return mock.Mock(
                text="",
                apply=lambda: now.update(text=files[tailnet.FILE]),
                undo=undo,
                discard=lambda: files.update(old),
            )

        ctx.code.plan.side_effect = plan
        self.assertRaisesRegex(jobs.Stop, "not in the code yet", tailnet.add_access, ctx, self.NEW)
        copy_it = tailnet.copy_policy(ctx, {})
        self.assertEqual(
            ctx.code.plan.call_args[0][1:],
            ({tailnet.FILE: self.TEXT, tailnet.ADOPT: {"policy": "acl"}}, {}),
        )
        copy_it.steps[0].do()
        self.assertEqual((files[tailnet.ADOPT], now["text"]), ({}, self.TEXT))
        with mock.patch.object(live, "internet"):
            p = tailnet.add_access(ctx, self.NEW)
            for s in p.steps:
                s.do()
            self.assertIn("tag:tv", now["text"])
            self.assertTrue(p.confirm)
            p.steps[0].undo()
            self.assertEqual((now["text"], files[tailnet.FILE]), (self.TEXT, self.TEXT))
        now["text"] = self.TEXT.replace("10.0.0.1", "10.0.0.2")
        self.assertRaisesRegex(
            jobs.Stop, "changed somewhere else", tailnet.add_access, ctx, self.NEW
        )
        self.assertTrue(tailnet.view(now["text"], self.TEXT)["differs"])
        with mock.patch.object(live, "internet"):
            for s in tailnet.match_policy(ctx, {}).steps:
                s.do()
        self.assertEqual(now["text"], self.TEXT)
        self.assertRaisesRegex(
            jobs.Stop, "Nothing is different", tailnet.edit_policy, ctx, {"text": self.TEXT}
        )

    def test_mistakes_name_the_line(self):
        for text, line in (
            ('{\n"a": 1\n"b": 2}', 3),
            ("{\n", 2),
            ("[]", 1),
            ('{"a": "x\ny"}', 1),
            ("{} x", 1),
        ):
            with self.assertRaisesRegex(jobs.Stop, f"Line {line} "):
                tailnet.parse(text)
        self.assertTrue(tailnet.same('{"a": 1}', '{ "a": 1, } // same'))

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### -------------- ###
### | Dashboards | ###
### -------------- ###
# Editing dashboards as text.
class Dashboards(unittest.TestCase):
    TEXT = """# Mine
title: Kid
views:
  - title: Den   # first
    cards:
      # the big one
      - type: custom:button-card
        entity: light.lamp
        name: Lamp

      - type: horizontal-stack
        cards:
          - {type: tile, entity: light.gone}
  - title: Empty
"""
    CARDS = "views.0.cards"

    def names(self, text, path="views.0.cards"):
        at = boards.read(text)
        for k in path.split("."):
            at = at[int(k)] if k.isdigit() else at[k]
        return [c.get("name") or c["type"] for c in at]

    def test_one_card_changes_and_the_rest_stays(self):
        t = boards.move(self.TEXT, self.CARDS + ".0", "down")
        self.assertEqual(self.names(t), ["horizontal-stack", "Lamp"])
        self.assertLess(t.index("horizontal"), t.index("# the big one"))
        t = boards.replace(self.TEXT, self.CARDS + ".0", "type: tile\nname: New # why\n")
        self.assertEqual(
            (self.names(t)[0], "# why" in t, "# the big one" in t, "# first" in t),
            ("New", True, True, True),
        )
        t = boards.remove(self.TEXT, self.CARDS + ".1.cards.0")
        self.assertEqual(self.names(t, self.CARDS + ".1.cards"), [])
        self.assertEqual(
            self.names(
                boards.add(t, self.CARDS + ".1.cards", ["type: a"]), self.CARDS + ".1.cards"
            ),
            ["a"],
        )
        self.assertEqual(
            self.names(
                boards.add(self.TEXT, "views.1.cards", ["type: a", "type: b"]), "views.1.cards"
            ),
            ["a", "b"],
        )
        self.assertRaises(jobs.Stop, boards.move, self.TEXT, self.CARDS + ".0", "up")
        self.assertRaises(jobs.Stop, boards.remove, self.TEXT, self.CARDS + ".7")

    def test_suggestions(self):
        s = lambda i, state="on": {
            "entity_id": i,
            "state": state,
            "attributes": {"friendly_name": i.split(".")[1]},
        }
        states = {
            x["entity_id"]: x
            for x in (
                s("light.lamp"),
                s("light.other"),
                s("light.kitchen"),
                s("lock.door"),
                s("light.dead", "unavailable"),
            )
        }
        reg = {
            "entities": {e: {"area_id": "k" if "kitchen" in e else "d"} for e in states},
            "devices": {},
            "areas": {"d": "Den", "k": "Kitchen"},
        }
        got = boards.suggestions(boards.read(self.TEXT), states, reg)[0]
        self.assertEqual(
            ([x["entity"] for x in got["add"]], got["gone"]), (["light.other"], ["light.gone"])
        )
        # looks like the card that is there
        self.assertIn("custom:button-card", got["add"][0]["yaml"])

    def test_draft_publish_and_undo(self):
        ctx = labs.Lab().context()
        shown = {"views": [{"title": "Old", "cards": []}]}

        class HA:
            url = "https://ha"

            def get(self, path):
                return []

            def ws(self, m):
                if m["type"].endswith("save"):
                    shown.clear()
                    shown.update(copy.deepcopy(m["config"]))
                return [copy.deepcopy(shown)]

        with mock.patch.object(jobs.Context, "ha", HA()):
            boards.change(ctx, "kid-room", {"op": "fetch"})
            boards.change(
                ctx,
                "kid-room",
                {
                    "op": "add",
                    "path": "views.0.cards",
                    "yaml": "- type: tile\n  name: A\n- type: tile\n  name: B\n",
                },
            )
            self.assertEqual(shown["views"][0]["cards"], [])
            for bad in (
                {"op": "text", "yaml": "views: ["},
                {"op": "text", "yaml": "a: 1"},
                {"op": "remove", "path": "title"},
                {"op": "x", "path": "views.0"},
            ):
                self.assertRaises(jobs.Stop, boards.change, ctx, "kid-room", bad)
            self.assertRaises(
                jobs.Stop, boards.change, ctx, "../x", {"op": "text", "yaml": "views: []"}
            )
            plan = boards.publish(ctx, {"dashboard": "kid-room"})
            for step in plan.steps:
                step.do()
            self.assertEqual(
                (len(shown["views"][0]["cards"]), boards.draft_file(ctx, "kid-room").exists()),
                (2, False),
            )
            self.assertRaises(jobs.Stop, boards.publish, ctx, {"dashboard": "kid-room"})
            plan.steps[0].undo()
            self.assertEqual(
                (
                    shown["views"][0]["title"],
                    len(shown["views"][0]["cards"]),
                    boards.published(ctx, "kid-room"),
                    boards.draft_file(ctx, "kid-room").exists(),
                ),
                ("Old", 0, "", True),
            )
            boards.change(ctx, "kid-room", {"op": "discard"})

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### --------- ###
### | House | ###
### --------- ###
# Home Assistant as code. The answers here have the layout of a real 2026.2.
class House(unittest.TestCase):
    def test_removing_what_is_left_over(self):
        ids = ["switch.fan", "switch.used", "switch.back", "switch.broken"]
        known = {e: {"entity_id": e, "config_entry_id": None} for e in ids}
        known["switch.broken"]["config_entry_id"] = "e9"

        def ws(*commands):
            out = []
            for c in commands:
                kind = c["type"].rsplit("/", 1)[1]
                if kind == "remove" and self.works:
                    del known[c["entity_id"]]
                uses = {"automation": ["automation.night"]} if c.get("item_id") == ids[1] else {}
                out.append(list(known.values()) if kind == "list" else uses)
            return out

        def get(path):
            if path == "/api/states":
                return [
                    {
                        "entity_id": e,
                        "state": "on" if e == "switch.back" else "unavailable",
                        "attributes": {"restored": True},
                    }
                    for e in ids
                ]
            return [{"entry_id": "e9", "state": "setup_retry"}]

        self.works = False
        ctx = mock.Mock(ha=mock.Mock(ws=ws, get=get))
        what = {"entities": " ".join([*ids, "lock.never_there"])}
        plan = house.remove_leftovers(ctx, what)
        self.assertEqual(plan.lines[0], "Remove switch.fan (switch.fan)")
        self.assertRegex(
            " ".join(plan.lines[1:]),
            "back stays: it works.*broken stays: what makes it.*used stays: automation.night",
        )
        self.assertRaisesRegex(clients.ApiError, "still has switch.fan", plan.steps[0].do)
        self.works = True
        self.assertEqual(plan.steps[0].do(), "1 removed")
        self.assertEqual(set(known), set(ids[1:]))
        self.assertRaisesRegex(jobs.Stop, "used stays", house.remove_leftovers, ctx, what)

    def setUp(self):
        self.auto = {"1": {"alias": "Night", "triggers": []}}
        self.filter = {"include_entities": ["light.a", "light.b"], "include_domains": []}
        self.states = ["light.a", "light.b", "light.c", "automation.night", "automation.yaml"]
        self.labels, self.sent, self.files = {"00aa": "Den | Lamp"}, [], {}
        self.config = {"configuration.yaml": "a: !secret x\n", "packages/tv.yaml": "tv: 1\n"}
        ha = mock.Mock(get=self.get, call=self.call, ws=lambda m: [[]])
        run = lambda what, cmd, text="", **k: (
            json.dumps(self.labels if cmd == "labels" else self.config)
            if cmd in ("labels", "files")
            else (
                self.write(cmd, text)
                if what == "house"
                else self.labels.update({cmd[-4:]: text[:-1]})
            )
        )
        self.ctx = mock.Mock(ha=ha, remote=mock.Mock(run=run), wait=lambda *a: None)
        self.ctx.code.maybe = self.files.get
        self.ctx.code.write = self.files.__setitem__
        self.ctx.code.under = lambda top: {
            n[len(top) + 1 :]: t for n, t in self.files.items() if n.startswith(top + "/") and t
        }

    def write(self, cmd, text):
        do, name = cmd.split()
        self.config.pop(name, None) if do == "drop" else self.config.update({name: text})

    def get(self, path):
        end = path.rsplit("/", 1)[1]
        if path == "/api/states":
            ids = {"automation.night": {"id": "1"}, "automation.yaml": {"id": "x"}}
            return [
                {"entity_id": e, "attributes": {"friendly_name": e[-1] + " lamp", **ids.get(e, {})}}
                for e in self.states
            ]
        if "/config/automation/" in path:
            if end not in self.auto:
                error = clients.ApiError("not found")
                error.code = 404
                raise error
            return {"id": end, **self.auto[end]}
        if "diagnostics" in path:
            f = {**self.filter, "exclude_entities": ["light.z"] * (end == "e2")}
            return {"data": {"config-entry": {"options": {"mode": "bridge", "filter": f}}}}
        return [
            {"title": t, "entry_id": e, "source": "user", "state": "loaded"}
            for t, e in (("House", "e1"), ("Odd", "e2"))
        ]

    def call(self, method, path, body=None):
        if path.endswith("check_config"):
            bad = [n for n, t in self.config.items() if "bad" in t]
            return {"errors": None, "warnings": "\n".join(["an old one", *bad])}
        self.sent.append((method, path.split("config/", 1)[1], body))
        form = lambda step: {"type": "form", "flow_id": "f", "step_id": step, "data_schema": []}
        if "automation" in path:
            self.auto[path[-1]] = body
        elif path.endswith("flow"):
            return form("init")
        elif "mode" in (body or {}):
            return form("include")
        elif body:
            self.filter["include_entities"] = body["entities"]
            return {"type": "create_entry"}

    def go(self, job, **v):
        p = job(self.ctx, v)
        for s in p.steps:
            s.do()
        return p

    def test_copy_then_put_back(self):
        lines = " ".join(self.go(house.copy_house).lines)
        self.assertIn("1 automations made outside the editor", lines)
        self.assertIn("Not in the code: Odd", lines)
        self.assertRaisesRegex(jobs.Stop, "already has everything", house.copy_house, self.ctx, {})
        self.assertRaisesRegex(jobs.Stop, "already matches", house.match_house, self.ctx, {})
        self.auto["1"], self.labels["00aa"] = {"alias": "Changed"}, "x"
        self.filter["include_entities"] = ["light.a"]
        p = self.go(house.match_house)
        self.assertIn("Show light.b in Apple Home, on House", p.lines)
        self.assertEqual(self.auto["1"]["alias"], "Night")
        self.assertEqual(self.labels, {"00aa": "Den | Lamp"})
        self.assertEqual(self.filter["include_entities"], ["light.a", "light.b"])
        self.ctx.ha.service.assert_called_with("homeassistant/restart", {})

    def test_the_files_come_back_and_bad_ones_do_not_stay(self):
        self.go(house.copy_house)
        want, tv = dict(self.config), "homeassistant/config/packages/tv.yaml"
        self.assertEqual(self.files[tv], "tv: 1\n")
        self.config.update({"configuration.yaml": "x", "packages/new.yaml": "mine\n"})
        del self.config["packages/tv.yaml"]
        p = self.go(house.match_house)
        self.assertIn("Bring back the file packages/tv.yaml", p.lines)
        self.assertEqual(self.config, {**want, "packages/new.yaml": "mine\n"})  # that one stays
        now = dict(self.config)
        p.steps[0].undo()
        self.assertNotIn("packages/tv.yaml", self.config)
        p.steps[0].do()
        self.files[tv] = "bad\n"
        self.assertRaisesRegex(clients.ApiError, "old ones are back", self.go, house.match_house)
        self.assertEqual(self.config, now)
        self.config["packages/new.yaml"] = "x: 1\npassword: madeup123\n"
        lines = " ".join(self.go(house.copy_house).lines)
        self.assertIn("Not in the code: packages/new.yaml", lines)
        self.assertNotIn("homeassistant/config/packages/new.yaml", self.files)
        # A file that is gone also leaves the code.
        del self.config["packages/tv.yaml"]
        self.go(house.copy_house)
        self.assertIsNone(self.files[tv])

    def test_a_missing_entity_never_leaves_a_bridge(self):
        self.go(house.copy_house)
        self.filter["include_entities"], self.sent = ["light.a"], []
        self.states.remove("light.b")
        self.assertRaisesRegex(jobs.Stop, "right now", house.match_house, self.ctx, {})
        self.assertEqual(self.sent, [])

    def test_show_and_hide(self):
        change = lambda entity, show, bridge="House": self.go(
            house.change_bridge, bridge=bridge, entity=entity, show=show
        )
        change("C Lamp", "yes")
        self.assertEqual(self.filter["include_entities"], ["light.a", "light.b", "light.c"])
        self.assertIn("light.c", self.files["homeassistant/bridges.yaml"])
        for e, show, why in (
            ("light.c", "yes", "already on"),
            ("light.zz", "yes", "0 things"),
            ("light.zz", "no", "0 things"),
        ):
            self.assertRaisesRegex(jobs.Stop, why, change, e, show)
        self.assertRaisesRegex(jobs.Stop, "can't be changed", change, "light.c", "yes", "Odd")
        change("light.c", "no")
        change("light.b", "no")
        self.assertRaisesRegex(jobs.Stop, "last one", change, "light.a", "no")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Written | ###
### ----------- ###
# The guides, recipes and example settings fit the code.
class Written(unittest.TestCase):
    def test_guides_point_at_jobs_that_exist(self):
        g = json.loads((HERE.parent / "guides.json").read_text())
        ids = [x["id"] for x in g["guides"]]
        self.assertEqual(len(ids), len(set(ids)))
        known = {
            *jobs.JOBS,
            *(
                j
                for p in (HERE.parent / "local").glob("*.py")
                for j in re.findall(r'Job\("([a-z-]+)"', p.read_text())
            ),
        }
        for x in g["guides"]:
            self.assertLessEqual(set(x["jobs"]), known, x["id"])
            self.assertIn(x["group"], ("fix", "do", "how"))
        links = set(
            re.findall(
                r'href="#guides/([\w-]+)"', (HERE.parent / "app/template/as-built.html").read_text()
            )
        )
        self.assertLessEqual(links, {*ids, "good-to-know"})

    def test_plans(self):
        a = {
            "title": " Do  it ",
            "why": "",
            "status": "idea",
            "steps": [{"text": "one", "done": True}, {"text": " "}],
        }
        plans, what = roadmap.change([], a)
        self.assertEqual(
            (plans[0]["title"], plans[0]["steps"], what),
            ("Do it", [{"text": "one", "done": True}], "Roadmap: add 'Do it'"),
        )
        plans, what = roadmap.change(plans, {**plans[0], "status": "now"})
        self.assertEqual((len(plans), what), (1, "Roadmap: revise 'Do it', now under Doing now"))
        for bad in (
            {"title": ""},
            {"status": "x"},
            {"steps": "x"},
            {"steps": ["x"]},
            {"id": "gone"},
            {"title": "a\x00"},
        ):
            self.assertRaises(roadmap.Wrong, roadmap.change, plans, {**a, **bad})
        self.assertRaises(roadmap.Wrong, roadmap.change, plans, {"delete": True})
        self.assertEqual(roadmap.change(plans, {"id": plans[0]["id"], "delete": True})[0], [])
        for p in json.loads((HERE.parent / "roadmap.json").read_text()):
            roadmap.clean(p, p)

    def test_steps_the_page_can_see(self):
        f = good()
        f["proxmox"]["guests"] = [{"id": 104, "name": "dns"}, {"id": 206, "name": "calendar"}]
        cert = lambda n, *d: {"name": n, "domains": d, "expires": "2099-01-01"}
        site = lambda n, c: {"names": [n], "certificate_id": c, "enabled": True}
        f["npm"] = {
            "certificates": {"1": cert("One", "a.example.net"), "2": cert("All", "*.example.net")},
            "sites": [site("a.example.net", 1), site("b.example.net", 2)],
        }
        f["opnsense"]["blocklists"] = [{"enabled": True, "types": ["sb"], "urls": []}]
        s = {**SETTINGS, "homepage": False}
        see = lambda step: roadmap.seen(step, f, s, jobs.KNOWN)
        for step, want in {
            "Delete VM 203": (True, "It is gone"),
            "Delete LXC 104": (False, "dns is still there"),
            "Rename the container: pct set 206 --hostname calendar": (
                True,
                "It is called calendar",
            ),
            'Set "homepage" to false in settings.json': (True, "It is false"),
            "Remove Steven Black": (False, "It is still used"),
            "Wait a few days, then remove OISD Big": (True, "It is not used"),
            "Move the remaining sites, the proxy itself last": (False, "Left: a.example.net"),
            "Delete the old certificates": (False, "Left: a.example.net"),
            "Delete VM 203 and its website": None,
            "Remove the old TVs": None,
        }.items():
            self.assertEqual(see(step), want, step)
        f["npm"]["sites"][0]["certificate_id"] = 2
        self.assertEqual(see("Delete the old certificates"), (False, "Not used: One"))
        del f["npm"]["certificates"]["1"]
        self.assertTrue(see("Delete the old certificates")[0])
        f = {}  # nothing was read, so nothing is claimed
        for step in ("Delete VM 203", "Remove OISD Big", "Delete the old certificates"):
            self.assertIsNone(see(step))
        plan = {"id": "a", "steps": [{"text": "Buy it", "done": False}]}
        self.assertEqual(roadmap.look([plan], f, s, jobs.KNOWN), [plan])

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Numbers | ###
### ----------- ###
# Numbers and names on Home.
class Numbers(unittest.TestCase):
    def test_printer_and_its_ink(self):
        live._registry["entities"] = {
            f"sensor.{n}": {"platform": "ipp", "device_id": "p"} for n in ("epson", "black", "up")
        }
        live._registry["devices"] = {"p": {"name": "Epson"}}
        s = lambda i, state, **a: {"entity_id": i, "state": state, "attributes": a}
        got = live.printers(
            [
                s("sensor.up", "2026", device_class="timestamp"),
                s(
                    "sensor.black",
                    "8",
                    unit_of_measurement="%",
                    friendly_name="Epson Black ink",
                    marker_type="ink",
                ),
                s("sensor.epson", "idle", friendly_name="Epson"),
            ],
            lambda x: x["attributes"].get("friendly_name") or x["entity_id"],
        )
        self.assertEqual(
            got, [{"name": "Epson", "state": "idle", "ink": [{"name": "Black ink", "level": 8}]}]
        )

    def test_backups_that_stopped_are_flagged(self):
        now = int(time.time())

        def request(name, method, url, *a, **k):
            return {
                "data": [
                    {"endtime": now - 3600, "status": "job errors"},
                    {"endtime": now - 90000, "status": "OK"},
                ]
            }

        old = datetime.datetime.fromtimestamp(now - 60 * 3600, datetime.timezone.utc).isoformat()
        live._saved["until"] = 0
        with (
            mock.patch.object(clients, "request", request),
            mock.patch.object(
                clients.HomeAssistant, "ws", lambda *a: [{"last_completed_automatic_backup": old}]
            ),
            mock.patch.object(clients.Remote, "run", lambda *a: f"One\t{now - 100}\nEmpty\t\n"),
        ):
            rows = live.backups(
                {**SETTINGS, "backup_folders": {"One": "First", "Empty": "Second", "No": "Third"}},
                {"proxmox_view_token": "x", "ha_token": "x"},
                {"proxmox": {"guests": [{"node": "a"}]}},
            )
        live._saved["until"] = 0
        self.assertEqual(
            [(r["name"], r["ok"], r["note"]) for r in rows],
            [
                ("Containers and VMs", False, "job errors"),
                ("Home Assistant", False, "nothing new for two days"),
                ("First", True, ""),
                ("Second", False, ""),
                ("Third", False, "the folder No is not there"),
            ],
        )
        self.assertEqual(
            [r["group"] for r in rows], ["Full copies on the server"] + ["Settings and data"] * 4
        )

    def test_the_data_of_every_rebuild_is_recent(self):
        data = live.STATE / "data"
        data.mkdir(exist_ok=True)
        guests = lambda *names: {"proxmox": {"guests": [{"name": n} for n in names]}}
        put = lambda n, hours: (
            (data / f"{n}.tgz.enc").write_text(""),
            self.addCleanup((data / f"{n}.tgz.enc").unlink),
            os.utime(data / f"{n}.tgz.enc", (time.time() - hours * 3600,) * 2),
        )
        for p in data.glob("*.tgz.enc"):
            self.fail(f"another test left {p}")
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "rebuild").mkdir()
        (root / "rebuild/recipes.json").write_text('{"dns": {}, "omada": {}, "syncthing": {}}')
        self.enterContext(mock.patch.object(live.addons, "ROOT", root))
        self.assertEqual(live.rebuilds(guests("other")), [])
        put("dns", 5)
        put("logins", 9)
        put("gone", 999)  # a container that is no more bothers nobody
        (row,) = live.rebuilds(guests("dns"))
        self.assertEqual((row["name"], row["ok"], row["note"]), ("Data for rebuilds (2)", True, ""))
        put("omada", 99)
        (row,) = live.rebuilds(guests("dns", "omada", "syncthing"))
        self.assertFalse(row["ok"])
        self.assertRegex(row["note"], "omada was last saved on .*, syncthing was never saved")

    def test_every_host_has_its_own_numbers(self):
        node = lambda n, **more: {"type": "node", "node": n, "status": "online", **more}
        disk = lambda n, used: {"type": "storage", "storage": "local", "node": n} | {
            "disk": used,
            "maxdisk": 9,
        }
        rows = [node("a", mem=1), node("main", mem=2), disk("a", 3), disk("main", 4)]
        get = lambda api, path: rows if "resources" in path else []
        with mock.patch.object(clients.Proxmox, "get", get):
            got = live.server(
                SETTINGS, {"proxmox_view_token": "x"}, {"proxmox": {"hosts": ["main", "a"]}}
            )
        numbers = [
            (h["name"], h["memory"]["used"], h["disks"][0]["used"]) for h in (got, *got["others"])
        ]
        self.assertEqual(numbers, [("main", 2, 4), ("a", 1, 3)])

    def test_a_part_that_was_not_backed_up_is_shown(self):
        told = live.STATE / "backup.txt"
        self.addCleanup(told.unlink)
        settings = {**SETTINGS, "backup_folders": {}, "modules": {"home_assistant": False}}
        for text, want in (
            ("", []),
            ("Omada (101)\nmade none\n", [(False, "Omada (101) made none")]),
        ):
            told.write_text(text)
            with mock.patch.object(live, "Proxmox"), mock.patch.dict(live._saved, until=0):
                rows = live.backups(settings, {}, {})
            shown = [(r["ok"], r["note"]) for r in rows if r["name"] == "Nightly backup"]
            self.assertEqual(shown, want)

    def test_offsite_backups(self):
        path, now = live.STATE / "offsite.json", int(time.time())
        self.addCleanup(path.unlink, missing_ok=True)
        s, says = {**SETTINGS, "backup_folders": {"One": "First"}}, mock.Mock()
        row = lambda i, at, error="": {"id": i, "at": at, "code": at, "error": error}

        def look(*rows):
            says.side_effect = None
            says.return_value = "".join(json.dumps(r) + "\n" for r in rows)
            live.look_offsite(s)
            return [(r["name"], r["at"], r["ok"], r["note"]) for r in live.offsite()]

        with mock.patch.object(clients.Remote, "run", says):
            self.assertEqual(live.offsite(), [])  # nobody looked yet
            code = "This page's code (Restic)"
            fine = [("a (Restic)", now, True, ""), (code, now, True, "")]
            self.assertEqual(look(row("a", now)), fine)
            look()
            says.assert_called_once()  # a cloud is not asked again for hours
            path.write_text(path.read_text().replace(f'"at": {now}, "rows"', '"at": 0, "rows"'))
            down = look(row("a", 0, "timed out"), row("b", 0, "no such disk"))
            self.assertEqual(down[0], ("a (Restic)", now, True, "timed out"))
            self.assertEqual(down[1], ("b (Restic)", 0, False, "no such disk"))
            path.unlink()
            self.assertEqual(look()[0][2:], (False, "Backrest has no place to back up to"))
            s["offsite"] = False
            self.assertEqual(look(), [])

    def test_minecraft_falls_back_when_crafty_is_down(self):
        def request(*a, **k):
            raise clients.ApiError("Crafty could not be reached: refused")

        with (
            mock.patch.object(clients, "request", request),
            mock.patch.object(live, "answers", lambda *a: 1),
        ):
            got = live.minecraft({**SETTINGS, "crafty": "https://c"}, {"crafty_token": "x"}, {})
        self.assertTrue(
            got["worlds"]
            and all(w["up"] for w in got["worlds"])
            and not got["detail"]
            and "refused" in got["problem"]
        )

    def test_wifi_load(self):
        o = mock.Mock(site="/s")
        o.get.return_value = {
            "wp2g": {"actualChannel": "6 / 2437MHz", "txUtil": 60, "rxUtil": 30, "interUtil": 20},
            "wp5g": {"busyUtil": 7},
            "wp6g": None,
        }
        self.assertEqual(
            [(r["band"], r["channel"], r["busy"]) for r in live.radios(o, {"mac": "a"})],
            [("2.4 GHz", "6", 100), ("5 GHz", "", 7)],
        )

    def test_speed(self):
        class Site(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                n = int(self.path.split("=")[1])
                self.send_response(200)
                self.send_header("Content-Length", str(n))
                self.end_headers()
                try:
                    self.wfile.write(bytes(n))
                except OSError:
                    pass

            def do_POST(self):
                left = int(self.headers["Content-Length"])
                while left > 0 and (got := self.rfile.read(min(left, 65536))):
                    left -= len(got)
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        with (
            mock.patch.object(speed, "SECONDS", 1.3),
            mock.patch.object(
                speed,
                "connect",
                lambda: http.client.HTTPConnection("127.0.0.1", site.server_port, timeout=5),
            ),
        ):
            r = speed.measure(TMP / "state")
            self.assertTrue(r.get("down", 0) > 0 and r.get("up", 0) > 0 and "error" not in r, r)
        site.shutdown()
        site.server_close()
        with mock.patch.object(
            speed,
            "connect",
            lambda: http.client.HTTPConnection("127.0.0.1", site.server_port, timeout=1),
        ):
            self.assertIn("error", speed.measure(TMP / "state"))
        self.assertEqual(len(speed.read(TMP / "state")), 2)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------- ###
### | Kellex | ###
### ---------- ###
# The page against made-up answers from Kellex.
class Kellex(unittest.TestCase):
    def setUp(self):
        base = {
            "type": "bedrock",
            "version": "1.26.71.1",
            "max_players": "10",
            "port": "19142",
            "players": [],
            "busy": None,
            "last_job": None,
        }
        self.servers = {
            "a": {**base, "id": "a", "name": "Survival", "running": True, "players": ["Sam"]},
            "b": {**base, "id": "b", "name": "The Workshop", "running": False, "port": "19144"},
            "j": {**base, "id": "j", "name": "Mods", "type": "java-fabric", "running": False},
        }
        self.lists, self.said, self.works = {"a": ["Sam"], "b": []}, [], True
        self.mode = {"one_at_a_time": True}
        self.ctx = mock.Mock(
            settings={
                **SETTINGS,
                "kellex": {"url": "https://k"},
                "minecraft_worlds": {"Survival": 19142, "Creative": 19144},
                "minecraft_join": {"Survival": "play", "Creative": "build"},
            },
            secrets={"kellex_key": "ksm_x"},
        )
        for p in (
            mock.patch.object(kellex, "request", self.request),
            mock.patch.object(kellex.time, "sleep", lambda s: None),
            mock.patch.dict(kellex._seen, until=0),
        ):
            p.start()
            self.addCleanup(p.stop)

    def request(self, name, method, url, headers=None, body=None, timeout=0):
        self.assertEqual(headers, {"Authorization": "Bearer ksm_x"})
        path = url.removeprefix("https://k/api/v1/servers").strip("/").split("/")
        if method == "GET":
            return (
                {"servers": list(self.servers.values()), **self.mode}
                if path == [""]
                else (
                    {"players": self.lists[path[0]]}
                    if path[1:]
                    else {"server": self.servers[path[0]]}
                )
            )
        self.said.append(("/".join(path), body))
        if path[1] == "switch":
            for x in self.servers.values():
                x["running"] = x["id"] == path[0] and self.works
            self.servers[path[0]]["last_job"] = {
                "ok": self.works,
                "said": "Switched" if self.works else "no room",
            }
        if path[1] == "stop":
            self.servers[path[0]]["running"] = not self.works
        return {}

    def test_switching(self):
        self.assertEqual(kellex.choices(self.ctx, "worlds")[0], ("a", "Survival (on now)"))
        plan = kellex.switch(self.ctx, {"world": "b"})
        self.assertEqual(plan.lines, ["Save and stop Survival", "Start The Workshop"])
        self.assertIn("Sam", plan.warning)
        self.assertEqual(plan.steps[0].do(), "The Workshop is on")
        self.assertEqual(self.said, [("b/switch", {"warning_minutes": 1})])
        self.assertRaisesRegex(jobs.Stop, "already on", kellex.switch, self.ctx, {"world": "b"})
        self.works = False
        self.assertRaisesRegex(
            clients.ApiError, "no room", kellex.switch(self.ctx, {"world": "a"}).steps[0].do
        )

    def test_two_addresses_two_worlds(self):
        self.mode = {"one_at_a_time": False}
        plan = kellex.switch(self.ctx, {"world": "b"})
        self.assertEqual(
            (plan.lines, plan.warning), (["Start The Workshop", "Survival stays on"], "")
        )
        self.servers["b"].update(running=True, players=["Kim"])
        self.servers["c"] = {**self.servers["b"], "id": "c", "name": "Castle", "running": False}
        plan = kellex.switch(self.ctx, {"world": "c"})
        self.assertEqual(
            plan.lines, ["Save and stop The Workshop", "Start Castle", "Survival stays on"]
        )
        self.assertIn("Kim", plan.warning)
        self.assertNotIn("Sam", plan.warning)
        self.servers["j"]["port"] = "25565"
        plan = kellex.switch(self.ctx, {"world": "j"})
        self.assertEqual(
            (plan.lines[0], plan.warning),
            ("Start Mods", "2 others stay on. That may be more than the memory holds."),
        )

    def test_stopping(self):
        plan = kellex.stop(self.ctx, {"world": "a"})
        self.assertIn("Sam", plan.warning)
        self.assertEqual(plan.steps[0].do(), "Survival is off")
        self.assertEqual(self.said, [("a/stop", None)])
        self.assertRaisesRegex(jobs.Stop, "already off", kellex.stop, self.ctx, {"world": "a"})
        self.assertRaisesRegex(jobs.Stop, "no such world", kellex.stop, self.ctx, {"world": "zz"})
        self.servers["a"]["running"], self.works = True, False
        self.assertRaisesRegex(
            clients.ApiError, "still stopping", kellex.stop(self.ctx, {"world": "a"}).steps[0].do
        )

    def test_letting_a_player_in(self):
        plan = kellex.allow(self.ctx, {"player": "sam"})
        self.assertEqual(plan.lines, ["Let sam into The Workshop"])
        plan.steps[0].do(), plan.steps[0].undo()
        self.assertEqual([p for p, _ in self.said], ["b/allowlist/add", "b/allowlist/remove"])
        self.lists["b"] = ["SAM"]
        self.assertEqual(
            kellex.choices(self.ctx, "players"), [("Sam", "Sam: Survival, The Workshop")]
        )
        self.said.clear()
        plan = kellex.refuse(self.ctx, {"player": "Sam"})
        self.assertIn("playing now", plan.warning)
        [x.do() for x in plan.steps], plan.steps[0].undo()
        self.assertEqual(
            [p for p, _ in self.said],
            ["a/allowlist/remove", "b/allowlist/remove", "a/allowlist/add"],
        )
        self.assertRaisesRegex(
            jobs.Stop, "not on any list", kellex.refuse, self.ctx, {"player": "Kim"}
        )
        self.assertRaisesRegex(jobs.Stop, "already", kellex.allow, self.ctx, {"player": "Sam"})

    def test_without_a_key_or_an_answer_the_page_still_works(self):
        with mock.patch.object(kellex, "request", side_effect=clients.ApiError("down")):
            self.assertEqual(kellex.choices(self.ctx, "worlds"), [])
        self.assertEqual(kellex.choices(mock.Mock(settings=SETTINGS, secrets={}), "worlds"), [])
        self.assertRaisesRegex(
            jobs.Stop,
            "lab setup",
            kellex.allow,
            mock.Mock(settings=SETTINGS, secrets={}),
            {"player": "Sam"},
        )

    def test_what_the_page_shows(self):
        self.servers["a"]["last_backup"] = "2026-01-02T03:04:05"
        got = live.shown("minecraft", live.minecraft, self.ctx.settings, self.ctx.secrets, {})
        self.assertEqual(
            [
                (w["name"], w["saved"] > 0, w["jobs"][0]["id"], w["jobs"][0]["values"])
                for w in got["worlds"]
            ],
            [
                ("Survival", True, "stop-world", {"world": "a"}),
                ("Mods", False, "switch-world", {"world": "j"}),
                ("The Workshop", False, "switch-world", {"world": "b"}),
            ],
        )
        self.assertFalse({"switch-world", "stop-world"} & set(kellex.COMMON))
        got = live.shown("minecraft", live.minecraft, self.ctx.settings, self.ctx.secrets, {})
        self.assertEqual(
            [(w["name"], w["up"], w["who"], w["join"]) for w in got["worlds"]],
            [
                ("Survival", True, ["Sam"], "play"),
                ("Mods", False, [], ""),
                ("The Workshop", False, [], "build"),
            ],
        )

    def test_it_can_be_off_or_at_another_address(self):
        s = self.ctx.settings
        off = {**s, "modules": {"kellex": False}}
        self.assertIsNone(kellex.worlds(off, self.ctx.secrets, {}))
        self.assertIsNone(kellex.worlds(s, {}, {}))
        self.assertNotIn("allow-player", modules.jobs(off, jobs.JOBS))
        self.assertIn("allow-player", modules.jobs(s, jobs.JOBS))
        self.assertFalse(modules.asks(off, "kellex_key"))
        self.assertEqual(kellex.url({"domain": "example.net"}), "https://kellex.example.net")

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ---------------- ###
### | KellexUpdate | ###
### ---------------- ###
# Keeping Kellex up to date, against a repository made here.
class KellexUpdate(unittest.TestCase):
    def test_it_gets_what_is_new(self):
        with tempfile.TemporaryDirectory() as d:
            d = pathlib.Path(d)
            git = lambda *a: subprocess.run(
                ["git", "-C", d / "theirs", "-c", "user.name=t", "-c", "user.email=t@t", *a],
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            (d / "theirs").mkdir()
            git("init", "-q", "-b", "main")
            git("commit", "-q", "--allow-empty", "-m", "Start")
            runs = [git("rev-parse", "HEAD")]
            asked = []
            ctx = mock.Mock(state=d, secrets={}, settings=SETTINGS)
            files = {"rebuild/recipes.json": {"kellex": {"id": 205}}, "rebuild/kellex.sh": "x"}
            ctx.code.read = files.get
            self.enterContext(mock.patch.object(kellex, "SOURCE", str(d / "theirs")))
            ctx.remote.run = lambda where, what, stdin="", timeout=0: asked.append(what) or (
                runs[0] if what.endswith("version") else "fine"
            )
            self.assertRaisesRegex(jobs.Stop, "already runs", kellex.update, ctx, {})
            self.assertEqual(kellex.row(ctx)["latest"], "")
            git("commit", "-q", "--allow-empty", "-m", "Add hats")
            new = git("rev-parse", "HEAD")
            self.assertEqual(kellex.row(ctx), {"version": runs[0][:7], "latest": new[:7]})
            plan = kellex.update(ctx, {})
            self.assertEqual(plan.lines[0], "Add hats")
            asked.clear()
            for s in plan.steps:
                s.do()
            self.assertEqual(asked, ["recipe 205 update", "recipe 205 check"])
            git("checkout", "-q", "--orphan", "again")
            git("commit", "-q", "--allow-empty", "-m", "Rewritten")
            git("branch", "-M", "main")
            self.assertEqual(kellex.update(ctx, {}).lines[0], "Rewritten")
            files["rebuild/recipes.json"].clear()
            self.assertRaisesRegex(clients.ApiError, "which container", kellex.row, ctx)

if __name__ == "__main__":
    unittest.main()
