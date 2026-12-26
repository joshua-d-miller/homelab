"""Checks that need nothing but Python: the house rules, what is kept from each system, the host helper, and the page's locks.

Run: python3 -m unittest discover tests
"""
import copy, datetime, http.client, json, os, pathlib, shutil, subprocess, sys, tempfile, threading, time, unittest

HERE = pathlib.Path(__file__).resolve().parent
TMP = pathlib.Path(tempfile.mkdtemp())
unittest.addModuleCleanup(shutil.rmtree, TMP)
shutil.copytree(HERE.parent, TMP / "repo", ignore=shutil.ignore_patterns(".git", ".terraform"))
(TMP / "state").mkdir()
os.environ.update(LAB_ROOT=str(TMP / "repo"), LAB_STATE=str(TMP / "state"), LAB_SECRETS=str(TMP / "secrets.json"), CTROOT=str(TMP / "ct"),
                  PATH=f"{HERE / 'stubs'}:{os.environ['PATH']}", PYTHONDONTWRITEBYTECODE="1")
sys.dont_write_bytecode = True
sys.path.insert(0, str(TMP / "repo/app"))
from unittest import mock

import clients, collect, jobs, lab as labs, live, netmap, page, rules, server  # noqa: E402

subprocess.run(["git", "init", "-q", "-b", "main", TMP / "repo"], check=True)
subprocess.run(["git", "-C", TMP / "repo", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "Start"], check=True)
shutil.copy(TMP / "repo/config/settings.example.json", TMP / "repo/config/settings.json")
SETTINGS = json.loads((TMP / "repo/config/settings.json").read_text())


def simulator():
    """The OPNsense simulator's config, without starting its server."""
    source = (HERE / "mock_opnsense.py").read_text().rsplit("\n\nhttp.server", 1)[0]
    space = {"__name__": "mock"}
    exec(compile(source, "mock_opnsense", "exec"), space)
    return space


def good():
    ap = {"name": "Basement", "type": "ap", "mac": "a", "load_balancing": []}
    net = {"group": "Default", "enabled": True, "hidden": False, "bands": ["5"], "guest": False, "roaming_11r": False, "security": 3}
    return {"opnsense": collect.opnsense(simulator()["config"]()),
            "omada": {"devices": [ap], "networks": [{**net, "name": "HomeWiFi", "vlan": None, "wpa": 4, "pmf": 2}, {**net, "name": "HomeWiFi-IoT", "vlan": 20, "wpa": 2, "pmf": 3}]},
            "proxmox": {"guests": [{"id": 104, "name": "dns", "kind": "LXC", "node": "pve", "running": True}, {"id": 107, "name": "old", "kind": "LXC", "node": "pve", "running": False}], "jobs": [{"id": "b", "enabled": True}], "not_backed_up": [107]},
            "npm": {"certificates": {"1": {"name": "One", "domains": ["a.example.net"], "expires": "2099-01-01"}},
                    "sites": [{"names": ["a.example.net"], "certificate_id": 1, "enabled": True}]},
            "home_assistant": {"version": "1", "bridges": [{"title": "HASS Bridge", "state": "loaded"}], "updates": []}}


real_served = rules.served
rules.served = lambda address, name: datetime.date(2099, 1, 1)  # no test asks a real site


def outcome(facts, key):
    return next((r["outcome"], r["detail"]) for r in rules.run(facts, SETTINGS) if r["id"] == key)


class Rules(unittest.TestCase):
    def test_all_pass_on_a_good_network(self):
        self.assertEqual({r["name"]: r["detail"] for r in rules.run(good(), SETTINGS) if r["outcome"] != "pass"}, {})

    def test_each_rule_catches_its_problem(self):
        def rule(f, text):
            return next(r for r in f["opnsense"]["rules"] if r["description"] == text)
        def first(f, text):
            rule(f, text)["sequence"] = 0
            f["opnsense"]["rules"].sort(key=lambda r: r["sequence"])
        any_pass = {"id": "x", "enabled": True, "sequence": 0, "interfaces": ["opt3"], "not_interfaces": False, "action": "pass", "direction": "in", "quick": True, "version": "inet",
                    "protocol": "any", "source": "any", "source_not": False, "source_port": "", "destination": "any", "destination_not": False, "destination_port": "", "description": "Test"}
        o, w = lambda f: f["opnsense"], lambda f: f["omada"]["networks"]
        cases = [
            ("radius", lambda f: o(f)["radius"]["users"][0].update(vlan="10")), ("radius", lambda f: o(f)["radius"].update(fallback_vlan="20")),
            ("radius", lambda f: o(f)["radius"].update(fallback=False)), ("radius", lambda f: o(f)["radius"].update(enabled=False)),
            ("main-wifi", lambda f: w(f)[0].update(vlan=10)), ("iot-wifi", lambda f: w(f)[1].update(wpa=4)), ("iot-wifi", lambda f: w(f)[1].update(pmf=2)),
            ("iot-wifi", lambda f: w(f)[1].update(vlan=None)), ("load-balancing", lambda f: f["omada"]["devices"][0].update(load_balancing=["maxClientsEnable2g"])),
            ("tvs", lambda f: rule(f, "Block TVs from Internet").update(enabled=False)), ("tvs", lambda f: first(f, "IoT cloud")),
            ("tvs", lambda f: o(f)["aliases"]["Home_TVs"].update(content=[])), ("minecraft", lambda f: rule(f, "Minecraft no direct internet").update(enabled=False)),
            ("minecraft", lambda f: first(f, "Default allow LAN")), ("minecraft", lambda f: rule(f, "Minecraft no direct internet").update(destination_not=False)),
            ("tvs", lambda f: rule(f, "Block TVs from Internet").update(version="inet")), ("work", lambda f: o(f)["rules"].insert(0, any_pass)),
            ("work", lambda f: o(f)["rules"].insert(0, {**any_pass, "interfaces": []})), ("work", lambda f: o(f)["rules"].insert(0, {**any_pass, "interfaces": ["opt1", "opt3"]})),
            ("work", lambda f: [r.update(enabled=False) for r in o(f)["rules"] if r["description"] == "Block Firewall Access"]),
            ("work", lambda f: o(f)["aliases"]["Internal_All"]["content"].remove("10.0.0.0/8")), ("guest", lambda f: rule(f, "Guest internet").update(destination_not=False)),
            ("open", lambda f: o(f)["port_forwards"].append({"description": "Game", "interfaces": ["wan"]})), ("open", lambda f: o(f).update(upnp=True)),
            ("mdns", lambda f: o(f)["mdns_blocklist"].pop()), ("backups", lambda f: f["proxmox"].update(not_backed_up=[104])),
            ("backups", lambda f: f["proxmox"]["jobs"][0].update(enabled=False)), ("certificates", lambda f: f["npm"]["certificates"]["1"].update(expires="2020-01-01")),
            ("certificates", lambda f: f["npm"]["sites"].append({"names": ["b.x"], "certificate_id": 0, "enabled": True})),
            ("bridges", lambda f: f["home_assistant"]["bridges"][0].update(state="setup_error"))]
        for key, breaks in cases:
            with self.subTest(key):
                f = copy.deepcopy(good())
                breaks(f)
                self.assertEqual(outcome(f, key)[0], "fail", outcome(f, key))

    def test_old_rules_only_matter_when_they_are_on(self):
        xml = simulator()["config"]()
        self.assertEqual(collect.opnsense(xml)["old_rules"], 0)
        self.assertEqual(collect.opnsense(xml.replace(b"<disabled>1</disabled>", b""))["old_rules"], 1)

    def test_6_ghz_settings_do_not_touch_iot(self):
        f = good()
        f["omada"]["devices"][0]["load_balancing"] = ["rssiEnable6g"]
        self.assertEqual(outcome(f, "load-balancing")[0], "pass")

    def test_missing_or_odd_data_is_never_a_pass(self):
        for source in good():
            for r in rules.run({**good(), source: None}, SETTINGS):
                self.assertIn(r["outcome"], ("pass", "unknown"))
        self.assertEqual({r["outcome"] for r in rules.run({}, SETTINGS)}, {"unknown"})
        self.assertEqual({r["outcome"] for r in rules.run({k: {} for k in good()}, SETTINGS)}, {"unknown"})
        for change in (lambda f: f["opnsense"].update(old_rules=3), lambda f: f["opnsense"].update(rules=[]), lambda f: f["opnsense"]["interfaces"].clear()):
            f = good()
            change(f)
            self.assertEqual(outcome(f, "work")[0], "unknown")

    def test_wildcard_rule_waits_for_the_first_site_to_move(self):
        f = good()
        f["npm"]["certificates"]["2"] = {"name": "Wild", "domains": ["*.example.net"], "expires": "2099-01-01"}
        self.assertEqual(outcome(f, "certificates")[0], "pass")
        f["npm"]["sites"].append({"names": ["b.example.net"], "certificate_id": 2, "enabled": True})
        self.assertEqual(outcome(f, "certificates")[0], "fail")

    def test_a_renewed_certificate_that_is_not_live_is_caught(self):
        with mock.patch.object(rules, "served", lambda a, n: datetime.date(2098, 11, 2)):
            self.assertIn("still serving an old certificate: a.example.net", outcome(good(), "certificates")[1])
        with mock.patch.object(rules, "served", real_served):
            f = {**SETTINGS, "npm": {**SETTINGS["npm"], "https": "127.0.0.1:1"}}
            got = next(r for r in rules.run(good(), f) if r["id"] == "certificates")
            self.assertEqual(got["outcome"], "unknown")

    def test_names_the_wildcard_cannot_cover_keep_their_own(self):
        f = good()
        f["npm"]["certificates"]["2"] = {"name": "Wild", "domains": ["*.example.net"], "expires": "2099-01-01"}
        old = f["npm"]["sites"][0]["certificate_id"]
        f["npm"]["sites"] = [{"names": [n], "certificate_id": c, "enabled": True} for n, c in
                             (("b.example.net", 2), ("example.net", old), ("x.y.example.net", old))]
        self.assertEqual(outcome(f, "certificates")[0], "pass")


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
                return {"name": "HomeWiFi", "broadcast": True, "band": 3, "guestNetEnable": False, "vlanEnable": False, "security": 3, "pskSetting": {"versionPsk": 4, "securityKey": "hunter2hunter2"}}
            def pages(self, path):
                return [{"ssidId": "x"}] if path.endswith("ssids") else [{"name": "AP", "mac": "m", "type": "ap"}]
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
        self.assertEqual(collect.differences(a, b), ["radius › users: removed Kitchen Island", "rules › Default allow LAN › enabled: True → False", "setting_names › radius: added new_option"])


class Containers(unittest.TestCase):
    def plan(self, address="", on=(), stopped="10.0.10.21"):
        guests = [{"vmid": 104, "name": "dns", "type": "lxc", "node": "pve"}, {"vmid": 100, "name": "fw", "type": "qemu", "node": "pve"}]
        answers = {"/cluster/resources?type=vm": guests, "/nodes": [{"node": "pve"}], "/nodes/pve/status": {"memory": {"used": 1, "total": 2**34}},
                   "/nodes/pve/lxc/104/config": {"net0": f"name=eth0,gw=10.0.10.1,ip={stopped}/24,ip6=auto"},
                   "/nodes/pve/storage/local/content?content=vztmpl": [{"volid": "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"}]}
        net = {**good()["opnsense"], "reservations": [{"address": "10.0.10.22"}], "dns_names": [{"address": "10.0.10.23"}]}
        made = {}

        class Ctx:
            settings, proxmox, code, remote = SETTINGS, mock.Mock(get=answers.get), mock.Mock(), mock.Mock()
            fresh = staticmethod(lambda source: net)
        Ctx.code.read = lambda p: {}
        Ctx.code.plan = lambda folder, files, only: made.update(files["proxmox/containers.json"]["app"]) or mock.Mock(text="", apply=None)
        Ctx.remote.run = lambda where, command: "yes" if command.split()[1] in on else "no"
        jobs.create_container(Ctx, {"name": "app", "install": "docker", "address": address, "cores": "1", "memory": "512", "disk": "8", "ssh_key": ""})
        return made["address"]

    def test_picks_a_free_address(self):
        self.assertEqual(self.plan(), "10.0.10.24/24")
        self.assertEqual(self.plan(on=["10.0.10.24"]), "10.0.10.25/24")
        self.assertEqual(self.plan(stopped="10.0.10.99"), "10.0.10.200/24")

    def test_refuses_a_taken_address(self):
        for a, why in (("10.0.10.21", "something else"), ("10.0.10.1", "something else"), ("10.0.10.22", "reserved"), ("10.0.10.23", "has a name"), ("10.0.10.150", "hands out"), ("10.0.20.9", "main network")):
            with self.subTest(a), self.assertRaisesRegex(jobs.Stop, why):
                self.plan(a)

    def test_shell_link(self):
        g = {"id": 104, "name": "a&b", "kind": "LXC", "node": "pve", "running": True}
        self.assertIn(f'href="{SETTINGS["urls"]["proxmox"]}/?console=lxc&amp;xtermjs=1&amp;vmid=104&amp;vmname=a%26b&amp;node=pve&amp;cmd="', page.shell(g, SETTINGS))
        self.assertEqual(page.shell({**g, "running": False}, SETTINGS), "—")


class Helper(unittest.TestCase):
    def ask(self, command, stdin="", fails=False):
        r = subprocess.run([TMP / "repo/remote/lab-remote"], input=stdin, text=True, capture_output=True, env={**os.environ, "SSH_ORIGINAL_COMMAND": command})
        self.assertEqual(bool(r.returncode), fails, r.stderr)
        return r.stdout

    def setUp(self):
        shutil.rmtree(TMP / "ct", ignore_errors=True)
        for ct in ("104", "105", "106", "206"):
            (TMP / "ct" / ct).mkdir(parents=True)
            (TMP / "ct" / ct / "data").write_text("old")
        self.names, self.tiles = TMP / "ct/104/etc/dns-sync/names.ini", TMP / "ct/206/opt/homepage/config/services.yaml"
        for p in (self.names, self.tiles):
            p.parent.mkdir(parents=True)
        self.names.write_text("# keep\n02:00:00:00:00:01 = A | One")
        self.tiles.write_text("- Mine:\n    - X:\n        href: y\n")

    def test_refuses_anything_else(self):
        for c in ("", "bash", "dns name-get x", "proxmox snapshot 206; reboot", "proxmox snapshot 206\nreboot", "proxmox status 106 ", "proxmox in-use $(id)", "homepage tiles a b", "homekit add zzzz"):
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

    def test_names(self):
        self.ask("dns name-set", "02:00:00:00:00:02 = B | Two\n")
        self.ask("dns name-set", "02:00:00:00:00:01 = A | Uno ; one.a\n")
        self.assertEqual(self.names.read_text(), "# keep\n02:00:00:00:00:01 = A | Uno ; one.a\n02:00:00:00:00:02 = B | Two\n")
        self.assertEqual(self.ask("dns name-get 02:00:00:00:00:01").strip(), "02:00:00:00:00:01 = A | Uno ; one.a")
        self.ask("dns name-remove 02:00:00:00:00:02")
        self.assertNotIn("Two", self.names.read_text())
        for bad in ("junk\n", "02:00:00:00:00:02 = Two\n", "02:00:00:00:00:02 = B | T#wo\n", ""):
            self.ask("dns name-set", bad, fails=True)

    def test_tiles(self):
        before = self.tiles.read_text()
        self.ask("homepage tiles example.net", '"photos"\t"Photos & \\"more\\""\t"Pictures"\n')
        import yaml
        self.assertEqual(yaml.safe_load(self.tiles.read_text())[1], {"Lab sites": [{'Photos & "more"': {"href": "https://photos.example.net", "description": "Pictures"}}]})
        self.ask("homepage tiles example.net", "")
        self.assertEqual(self.tiles.read_text(), before)
        self.ask("homepage tiles example.net", '"x"\t"a\n- evil: 1"\t"b"\n', fails=True)


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = copy.deepcopy(SETTINGS)
        s["page"].update(allow_from=["127.0.0.1"])
        (TMP / "repo/config/settings.json").write_text(json.dumps(s))
        (TMP / "secrets.json").write_text(json.dumps({"page_password": server.hash_password("correct horse battery")}))
        for k, v in good().items():
            (TMP / f"repo/facts/{k}.json").parent.mkdir(exist_ok=True)
        (TMP / "repo/facts/opnsense.json").write_text(json.dumps(good()["opnsense"]))
        server.Handler.lab = labs.Lab(poll=.01)
        server.Handler.log_message = lambda *a: None
        cls.http = server.http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.http.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.http.server_close)
        cls.addClassCleanup(cls.http.shutdown)

    def call(self, method, path, body=None, host="lab.example.net", **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=10)
        self.addCleanup(c.close)
        c.request(method, path, json.dumps(body) if body is not None else None, {"Host": host, **({"Content-Type": "application/json"} if body is not None else {}), **headers})
        r = c.getresponse()
        return r.status, r.read().decode(), r.headers

    def sign_in(self):
        server.failures.clear()
        cookie = self.call("POST", "/api/login", {"password": "correct horse battery"})[2]["Set-Cookie"]
        for part in ("HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(part, cookie)
        cookie = cookie.split(";")[0]
        csrf = self.call("GET", "/", Cookie=cookie)[1].split('name="csrf" content="')[1].split('"')[0]
        return {"Cookie": cookie, "X-Csrf": csrf}

    def test_nothing_without_signing_in(self):
        self.assertNotIn("10.0", self.call("GET", "/")[1])
        for path in ("/api/state", "/api/live", "/api/runs/x", "/app/server.py", "/static/../server.py", "/static/%2e%2e/server.py"):
            self.assertEqual(self.call("GET", path)[0], 401, path)
        for path in ("/api/check", "/api/apply", "/api/jobs/update-ha", "/api/logout"):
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
        self.assertEqual(self.call("POST", "/api/check", {}, **{**ok, "Content-Type": "text/plain"})[0], 400)
        self.assertEqual(self.call("POST", "/api/apply", {"key": "guess"}, **ok)[0], 409)

    def test_lockout_and_sign_out(self):
        ok = self.sign_in()
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 200)
        for _ in range(5):
            self.assertEqual(self.call("POST", "/api/login", {"password": "wrong"})[1], '{"error": "Wrong password"}')
        self.assertIn("five minutes", self.call("POST", "/api/login", {"password": "correct horse battery"})[1])
        self.call("POST", "/api/logout", {}, **ok)
        self.assertEqual(self.call("GET", "/api/state", **ok)[0], 401)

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


class Live(unittest.TestCase):
    def read(self, states, up=lambda host, port: True):
        keys = dict.fromkeys(("opnsense_jobs_key", "opnsense_jobs_secret", "omada_id", "omada_client_id", "omada_client_secret", "proxmox_view_token", "ha_token"), "x")

        def request(name, method, url, *a, **k):
            if name == "Home Assistant":
                return states
            if name == "OPNsense":
                return {"total": 3}
            raise clients.ApiError(f"{name} could not be reached: refused")
        registry = [{"entity_id": "light.hidden", "hidden_by": "user"}, {"entity_id": "switch.firmware", "entity_category": "config", "device_id": "d"},
                    {"entity_id": "switch.plug", "device_id": "d"}, {"entity_id": "sensor.plug", "device_id": "d"},
                    {"entity_id": "light.a", "device_id": "l"}, {"entity_id": "cover.copy", "platform": "meross_lan"}, {"entity_id": "switch.half", "device_id": "h"}, {"entity_id": "sensor.half", "device_id": "h"}]
        live._cache["at"] = live._registry["at"] = 0
        facts = {"npm": {"sites": [{"names": [n + ".example.net"], "target": f"http://10.0.0.1:{p}", "enabled": on} for n, p, on in
                                  (("lab", 1, True), ("ha", 2, True), ("my-photos", 3, True), ("gone", 4, False))]}}
        with mock.patch.object(clients, "request", request), \
                mock.patch.object(clients.HomeAssistant, "ws", lambda *a: [registry, [{"id": "d", "name": "Plug", "name_by_user": "Lamp plug"}, {"id": "l", "name": "Lamp", "area_id": "den"}, {"id": "h", "name": "Half"}], [{"area_id": "den", "name": "Den"}]]), mock.patch.object(live, "answers", lambda h, p, s=3: 5 if up(h, p) else None):
            return live.read({**SETTINGS, "dashboard": {"show": ["sensor.water", "sensor.typo"], "hide": ["cover.spare"]}}, keys, facts)

    def test_home_shows_what_is_there_and_what_is_not(self):
        def s(i, state, **a):
            return {"entity_id": i, "state": state, "attributes": a}
        got = self.read([s("cover.a", "open", device_class="garage", friendly_name="Left"), s("cover.spare", "unavailable", device_class="garage"), s("cover.blind", "open"),
                         s("light.a", "on", friendly_name="Lamp Dimmer Switch"), s("light.all", "on", entity_id=["light.a"]), s("cover.copy", "open", device_class="garage"), s("switch.half", "on"), s("sensor.half", "unavailable"),
                         s("automation.old", "unavailable", friendly_name="Old", restored=True), s("light.b", "off"), s("light.hidden", "on"), s("switch.firmware", "unavailable"), s("switch.plug", "unavailable"), s("sensor.plug", "unavailable"), s("sensor.loose", "unavailable", friendly_name="Loose"), s("sensor.water", "85", friendly_name="Water", unit_of_measurement="%")], lambda h, p: p != 3)
        house = got["house"]["data"]
        self.assertEqual((house["doors"], house["lights"]), ([{"name": "Left", "state": "open"}], [{"id": "light.a", "name": "Lamp", "room": "Den", "since": ""}]))
        self.assertEqual([(d["name"], d["left_over"]) for d in house["silent"]], [("Lamp plug", False), ("Loose", False), ("Old", True)])
        with mock.patch.object(clients.HomeAssistant, "service") as service:
            live.lights_off(SETTINGS, {"ha_token": "x"}, ["light.a", "light.b", "lock.front"])
            service.assert_called_once_with("light/turn_off", {"entity_id": ["light.a"]})
            for bad in (["lock.front"], [], "light.a", None, [{}]):
                self.assertRaises(clients.ApiError, live.lights_off, SETTINGS, {"ha_token": "x"}, bad)
        self.assertEqual(house["show"], [{"name": "Water", "value": "85%"}, {"name": "sensor.typo", "value": "not in Home Assistant"}])
        self.assertEqual([(a["title"], a["up"]) for a in got["apps"]["data"]], [("Home Assistant", True), ("My photos", False)])
        self.assertEqual(got["firewall"], {"data": {"leases": 3}})
        for part, who in (("server", "Proxmox"), ("wifi", "Omada")):
            self.assertIn(who + " could not be reached", got[part]["error"])

    def test_no_internet_is_reported(self):
        self.assertEqual(self.read([], lambda h, p: p != 443)["internet"], {"error": "nothing on the internet answers"})


class Map(unittest.TestCase):
    def draw(self, devices, clients=(), **mine):
        f = good()
        f["proxmox"]["guests"].append({"id": 100, "name": "OPNsense", "running": True, "node": "box"})
        return netmap.build({**SETTINGS, "network": mine}, f, {"devices": devices, "clients": list(clients)}, {"name": "box"})

    def shape(self, n):
        return {n["name"]: [self.shape(c) for c in n["children"]]}

    def test_what_plugs_into_what(self):
        def d(mac, kind, uplink=""):
            return {"name": mac, "mac": mac, "type": kind, "model": "m", "uplink": uplink, "up": True}
        def c(name, ip, at, port=None):
            return {"name": name, "ip": ip, "at": at, "port": port}
        host = SETTINGS["proxmox_host"]
        got = self.draw([d("switch", "switch"), d("wired", "ap"), d("mesh", "ap", "wired")],
                        [c("box", host, "switch", 1), c("a guest", "10.0.10.77", "switch", 1), c("pc", "10.0.10.90", "switch", 5), c("plug", "10.0.20.9", "mesh"), c("odd", "", "gone")],
                        provider="ISP", modem="Modem", modem_mode="bridge", extra=[{"name": "Garage switch", "under": "switch"}])
        self.assertEqual(self.shape(got["root"]), {"Internet": [{"Modem": [{"OPNsense": [{"switch": [{"wired": [{"mesh": []}]}, {"box": []}, {"Garage switch": []}]}]}]}]})
        router = got["root"]["children"][0]["children"][0]
        switch = router["children"][0]
        self.assertEqual(([x["name"] for x in switch["clients"]], [x["name"] for x in router["clients"]], router["note"]), (["pc"], ["odd"], "Runs on box"))
        self.assertIn("joined by Wi-Fi", switch["children"][0]["children"][0]["note"])
        self.assertEqual([(n["vlan"], n["devices"], n["wifi"]) for n in got["networks"][:2]], [(0, 3, [SETTINGS["wifi"]["main"]]), (20, 1, [SETTINGS["wifi"]["iot"]])])

    def test_draws_what_it_can_when_systems_are_down(self):
        empty = dict.fromkeys(labs.SOURCES)
        self.assertEqual(self.shape(netmap.build(SETTINGS | {"network": {}}, empty, None, None)["root"]), {"Internet": [{"OPNsense": []}]})

    def test_a_public_address_is_never_kept(self):
        import xml.etree.ElementTree as ET
        x = ET.fromstring("<i><wan><ipaddr>10.1.1.5</ipaddr><subnet>24</subnet></wan><opt1><ipaddr>8.8.4.4</ipaddr><subnet>24</subnet></opt1><opt2><ipaddr>10.2.0.1</ipaddr><subnet>24</subnet></opt2></i>")
        self.assertEqual([collect.subnet(n) for n in x], ["", "", "10.2.0.0/24"])

    def test_checks_can_be_left_out(self):
        self.assertNotIn("minecraft", [r["id"] for r in rules.run(good(), {**SETTINGS, "skip_checks": ["minecraft"]})])


class Runner(unittest.TestCase):
    def setUp(self):
        self.lab = labs.Lab(poll=.01)
        self.lab.refresh = lambda *a, **k: None
        for p in (TMP / "state/runs").glob("*"):
            p.unlink()
        self.log = []

    def run_steps(self, *steps):
        jobs.JOBS["test"] = jobs.Job("test", "Test", "", "", lambda c, v: jobs.Plan(["x"], list(steps)))
        self.addCleanup(jobs.JOBS.pop, "test", None)
        return self.wait(self.lab.start(self.lab.preview("test", {})[0]))

    def wait(self, run_id):
        while self.lab.run(run_id)["state"] in ("running", "undoing"):
            time.sleep(.01)
        with self.lab.lock(wait=5):
            return self.lab.run(run_id)

    def step(self, name, fails=False, undo=True):
        def do():
            self.log.append(name)
            if fails:
                raise jobs.Stop("broke")
        return jobs.Step(name, do, (lambda: self.log.append("undo " + name)) if undo else None)

    def test_stops_at_a_failure_and_undoes_in_reverse(self):
        r = self.run_steps(self.step("a"), self.step("b", undo=False), self.step("c", fails=True), self.step("d"))
        self.assertEqual((r["state"], [s["state"] for s in r["steps"]]), ("failed", ["done", "done", "failed", "waiting"]))
        self.assertRaises(jobs.Stop, self.lab.preview, "test", {})
        self.lab.undo(r["id"])
        self.assertEqual(self.wait(r["id"])["state"], "undone")
        self.assertEqual(self.log, ["a", "b", "c", "undo c", "undo a"])
        self.lab.drop(self.lab.preview("test", {})[0])

    def test_undo_is_never_offered_while_checks_run(self):
        seen = []
        self.lab.refresh = lambda *a, **k: (time.sleep(.1), seen.append(self.lab.runs()[0]["state"]))
        jobs.JOBS["test"] = jobs.Job("test", "Test", "", "", lambda c, v: jobs.Plan(["x"], [self.step("a", fails=True)]))
        self.addCleanup(jobs.JOBS.pop, "test", None)
        run = self.lab.start(self.lab.preview("test", {})[0])
        while self.lab.run(run)["state"] == "running":
            time.sleep(.01)
        self.assertEqual(seen, ["running"])
        self.lab.undo(run)  # straight away, as a quick click would
        self.assertEqual(self.wait(run)["state"], "undone")

    def test_a_preview_works_once(self):
        jobs.JOBS["test"] = jobs.Job("test", "Test", "", "", lambda c, v: jobs.Plan(["x"], [self.step("a")]))
        self.addCleanup(jobs.JOBS.pop, "test", None)
        key, _ = self.lab.preview("test", {})
        self.wait(self.lab.start(key))
        self.assertRaises(jobs.Stop, self.lab.start, key)
        self.assertEqual(self.log, ["a"])


if __name__ == "__main__":
    unittest.main()
