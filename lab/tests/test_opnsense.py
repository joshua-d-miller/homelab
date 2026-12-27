# SPDX-License-Identifier: AGPL-3.0-or-later
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
#
#   test_opnsense.py
#
#   Version:   1.0.0
#   Author:    Joshua Miller
#   Created:   2026-12-27
#   Updated:   2026-12-27
#
#   Purpose:   The parts of rebuild/opnsense.py that can go wrong without a
#              Proxmox host.
#
#   Usage:     python3 -m unittest discover tests
#
#   CHANGELOG
#   | Version | Date       | Author        | Description                     |
#   |---------|------------|---------------|---------------------------------|
#   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
#
# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
import hashlib, importlib.util, io, pathlib, subprocess, tarfile, tempfile, unittest
from unittest import mock

spec = importlib.util.spec_from_file_location(
    "rebuild_opnsense", pathlib.Path(__file__).resolve().parent.parent / "rebuild/opnsense.py"
)
opn = importlib.util.module_from_spec(spec)
spec.loader.exec_module(opn)

# ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: #
### ----------- ###
### | Rebuild | ###
### ----------- ###
# Making and checking the VM, with every command faked.
class Rebuild(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.at = pathlib.Path(self.dir.name)
        for p in (
            mock.patch.object(opn, "CACHE", self.at / "cache"),
            mock.patch.object(opn, "HERE", self.at / "rebuild"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def test_the_image_follows_the_version(self):
        data = {
            n: n.encode()
            for n in (
                "OPNsense-26.7-nano-amd64.img.bz2",
                "OPNsense-26.7.9-nano-amd64.img.bz2",
                "OPNsense-26.10-nano-amd64.img.bz2",
            )
        }
        total = lambda n: hashlib.sha256(data[n]).hexdigest()
        site = {
            "": '<a href="26.7/"><a href="26.10/"><a href="mirror/">',
            "26.7/": 'href="OPNsense-26.7-checksums-amd64.sha256" '
            'href="OPNsense-26.7.9-checksums-amd64.sha256"',
            "26.10/": 'href="OPNsense-26.10-checksums-amd64.sha256"',
        }
        for n in data:
            series = ".".join(n.split("-")[1].split(".")[:2])
            site[f"{series}/{n}"] = data[n].decode()
            site[f"{series}/{n.replace('-nano-amd64.img.bz2', '-checksums-amd64.sha256')}"] = (
                f"SHA256 ({n}) = {total(n)}"
            )
        with mock.patch.object(opn, "fetch", lambda path: io.BytesIO(site[path].encode())):
            self.assertEqual(opn.image("26.7.11p3").name, "OPNsense-26.7.9-nano-amd64.img.bz2")
            # one that is here will do
            self.assertEqual(opn.image("").name, "OPNsense-26.7.9-nano-amd64.img.bz2")
            self.assertEqual(opn.image("26.10.1").name, "OPNsense-26.10-nano-amd64.img.bz2")
            self.assertEqual(len(list(opn.CACHE.iterdir())), 2)  # the old one is gone
            site["26.7/OPNsense-26.7.9-nano-amd64.img.bz2"] = "broken"
            self.assertRaisesRegex(SystemExit, "damaged", opn.image, "26.7")
        with mock.patch.object(opn, "fetch", side_effect=OSError("no route")):
            self.assertEqual(opn.image("26.10").name, "OPNsense-26.10-nano-amd64.img.bz2")
            self.assertRaisesRegex(SystemExit, "Without internet", opn.image, "26.7")

    def test_opens_the_backup_without_the_page(self):
        def pack(text):
            out = io.BytesIO()
            with tarfile.open(fileobj=out, mode="w:gz") as t:
                for name, d in (("config.xml", text), ("version", b"26.7.11p3")):
                    info = tarfile.TarInfo(name)
                    info.size = len(d)
                    t.addfile(info, io.BytesIO(d))
            (self.at / "data").mkdir(exist_ok=True)
            subprocess.run(
                "openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -pass pass:right".split()
                + ["-out", self.at / opn.KEPT],
                input=out.getvalue(),
                check=True,
            )

        pack(b"<opnsense><interfaces><lan/></interfaces></opnsense>")
        with mock.patch.dict("os.environ", STATE_PASSPHRASE="right"):
            self.assertEqual(opn.config()[2], "26.7.11p3")
            pack(b"<opnsense>")
            self.assertRaisesRegex(SystemExit, "damaged", opn.config)
        with mock.patch.dict("os.environ", STATE_PASSPHRASE="wrong"):
            self.assertRaisesRegex(SystemExit, "passphrase", opn.config)

    def test_never_deletes_a_finished_vm(self):
        asked = []
        with mock.patch.object(opn, "exists", return_value=True), mock.patch.object(opn, "nowhere"):
            with mock.patch.object(
                opn,
                "run",
                lambda *c, **k: asked.append(c[1]) or "name: opnsense\ntags: community-script\n",
            ):
                self.assertRaisesRegex(SystemExit, "stays", opn.delete, True)
                self.assertRaisesRegex(SystemExit, "still there", opn.new, True)
                self.assertEqual(asked, ["config"])
            with mock.patch.object(
                opn, "run", lambda *c, **k: asked.append(c[1]) or "tags: lab-unfinished\n"
            ):
                opn.delete(True)
        self.assertEqual(asked[-2:], ["stop", "destroy"])
