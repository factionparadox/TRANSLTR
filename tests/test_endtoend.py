# SPDX-License-Identifier: GPL-3.0-or-later
"""Whole migrations between two fake phones that run Android's real shell.

The fake S24 and Fairphone are directories; every command TRANSLTR sends is
executed by mksh and toybox, as on a phone (see tests/fakephone). Cables are
"pulled" at many different moments to test recovery. Skipped where the
machine lacks mksh, toybox or user namespaces.
"""

import hashlib
import os
import re
import tempfile
import unittest
from pathlib import Path

from fakephone import FakePhones, available
from engine import USBADB, MigrationError, prepare, execute, default_pair
from extensions import transfer_apps
from reconnect import identity, journalled
from resume import resume_restore
from source_backup import source_backup
from structured import transfer_export

S24, FP6 = "R5CX10ABCDE", "FP6A00000001"
# Every disconnect point takes about ten minutes; by default a spread of them is tested.
THOROUGH = os.environ.get("TRANSLTR_THOROUGH") == "1"
STEP = 1 if THOROUGH else 4
MB = 1024 * 1024
WRITE = re.compile(
    r"\b(?:mkdir|mv|touch|rm|rmdir|cp|ln|chmod|chown|truncate|install|tee)\b|>(?!\s*/dev/null|&)|set -C"
)


def tree(root):
    """Name -> (bytes, sha256, mtime) for every file under root."""
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = (
                p.stat().st_size,
                hashlib.sha256(p.read_bytes()).hexdigest(),
                int(p.stat().st_mtime),
            )
    return out


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.phones = FakePhones(self.base / "phones")
        self.phones.add(S24, "samsung", "SM-S921B", "e1sxeea")
        self.phones.add(FP6, "Fairphone", "FP6", "FP6")
        self.adb = USBADB(str(self.phones.adb))
        self.adb.REQUIRE_INTERVAL = 0  # check the connection on every step, like a slow user
        self.backups = self.base / "vault"
        self.backups.mkdir()
        s = self.phones.sdcard(S24)
        files = {
            "DCIM/Camera/20240101_120000.jpg": os.urandom(3 * MB + 17),
            "DCIM/Camera/20240102_090000.mp4": os.urandom(9 * MB + 5),  # three chunks
            "DCIM/Screenshots/Screenshot_20240103.png": os.urandom(200_000),
            "DCIM/.thumbnails/1234.jpg": b"cache",
            "DCIM/Camera/.trashed-1700000000-old.jpg": b"bin",
            "Music/Kino/Группа крови.flac": os.urandom(500_000),
            "Music/odd ' $ ; `name` (1).mp3": os.urandom(1000),
            "Music/empty.mp3": b"",
            "Documents/notes/deep/a.txt": b"hello",
        }
        for i, (name, body) in enumerate(files.items()):
            p = s / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)
            os.utime(p, (1_600_000_000 + i * 1000,) * 2)
        self.expected = {k: v for k, v in tree(s).items() if ".thumbnails" not in k and ".trashed-" not in k}
        self.source_before = tree(s)

    def folders(self):
        return ["DCIM", "Music", "Documents", "Download"]

    def migrated(self):
        """Files on the Fairphone, with the Migration-<id> folder level removed."""
        out = {}
        for k, v in tree(self.phones.sdcard(FP6)).items():
            parts = k.split("/")
            self.assertTrue(parts[1].startswith("Migration-"), k)
            out["/".join([parts[0]] + parts[2:])] = v
        return out

    def assertSourceUntouched(self):
        self.assertEqual(tree(self.phones.sdcard(S24)), self.source_before)
        for entry in self.phones.log(S24):
            self.assertIn(entry[0], ("shell", "pull"), f"write command sent to the S24: {entry}")
            if entry[0] == "shell":
                self.assertIsNone(WRITE.search(entry[1]), f"write-like command sent to the S24: {entry[1]}")

    def migrate(self, recover=True, fault=None):
        """Preflight, then back up and restore; `fault` = (serial, nth command from now, mode)."""
        devices = self.adb.discover()
        self.assertEqual(default_pair(devices), (S24, FP6))
        plan = prepare(self.adb, S24, FP6, self.folders(), self.backups)
        if fault:
            serial, nth, mode = fault
            self.phones.set(
                serial, fail_at=self.phones.get(serial)["calls"] + nth, fail_mode=mode, return_after=2
            )
        src = next(d for d in devices if d.serial == S24)
        dst = next(d for d in devices if d.serial == FP6)
        opts = dict(enabled=recover, sleep=lambda s: None)
        backup = journalled(
            lambda session, created: source_backup(
                self.adb, S24, self.backups, plan.folders, plan.missing, session=session, on_created=created
            ),
            self.adb,
            identity(src),
            **opts,
        )
        return journalled(
            lambda session, created: resume_restore(
                self.adb, FP6, backup["backup"], session=session, on_created=created
            ),
            self.adb,
            identity(dst),
            **opts,
        )

    def test_full_migration(self):
        result = self.migrate()
        self.assertEqual(result["newly_copied"], len(self.expected))
        self.assertEqual(self.migrated(), self.expected)  # contents and dates
        self.assertSourceUntouched()
        self.assertFalse([p for p in self.phones.sdcard(FP6).rglob(".migration-*")])

    def test_cable_pulled_on_source(self):
        # A disconnect at many different points of the backup, each recovered automatically.
        for nth in range(1, 16, STEP):
            with self.subTest(nth=nth):
                self.setUp()
                self.migrate(fault=(S24, nth, "before"))
                self.assertEqual(self.migrated(), self.expected)
                self.assertSourceUntouched()

    def test_cable_pulled_on_destination(self):
        # The Fairphone is untouched until the backup ends, so count from there.
        for nth in range(1, 29, STEP):
            for mode in ("before", "midway"):
                with self.subTest(nth=nth, mode=mode):
                    self.setUp()
                    result = self.migrate(fault=(FP6, nth, mode))
                    self.assertEqual(self.migrated(), self.expected)
                    self.assertFalse([p for p in self.phones.sdcard(FP6).rglob(".migration-*")])
                    self.assertEqual(result["files"], len(self.expected))

    def test_no_auto_recovery_then_manual_resume(self):
        with self.assertRaisesRegex(MigrationError, "Resume journal"):
            self.migrate(recover=False, fault=(FP6, 20, "midway"))
        self.phones.set(FP6, connected=True, return_after=None)  # plugged back in
        backup = next(self.backups.glob("Android-migration-*"))
        journal = next(backup.glob("resume-*.json"))
        result = resume_restore(self.adb, FP6, backup, journal)
        self.assertGreater(result["reused"] + result["newly_copied"], 0)
        self.assertEqual(self.migrated(), self.expected)

    def test_destination_tampered_between_runs(self):
        with self.assertRaises(MigrationError):
            self.migrate(recover=False, fault=(FP6, 17, "before"))
        self.phones.set(FP6, connected=True, return_after=None)
        done = [p for p in self.phones.sdcard(FP6).rglob("*") if p.is_file() and not p.name.startswith(".")]
        self.assertTrue(done)
        done[0].write_bytes(b"edited on the phone")
        backup = next(self.backups.glob("Android-migration-*"))
        with self.assertRaisesRegex(MigrationError, "conflicts; not overwritten"):
            resume_restore(self.adb, FP6, backup, next(backup.glob("resume-*.json")))
        self.assertEqual(done[0].read_bytes(), b"edited on the phone")

    def test_photo_taken_during_backup_is_reported(self):
        messages = []
        devices = self.adb.discover()
        self.assertTrue(devices)
        original = self.adb.binary_output

        def output(serial, script, timeout=90):
            data = original(serial, script, timeout)
            if "cat " in script:  # first file read: the user takes a photo
                new = self.phones.sdcard(S24) / "DCIM/Camera/new.jpg"
                if not new.exists():
                    new.write_bytes(b"new photo")
            return data

        self.adb.binary_output = output
        result = source_backup(
            self.adb, S24, self.backups, ["DCIM", "Music", "Documents"], report=messages.append
        )
        self.assertEqual(result["not_included"], ["DCIM/Camera/new.jpg"])
        self.assertTrue(any("appeared on the phone after indexing" in m for m in messages))

    def test_file_changed_during_backup_is_refused(self):
        original = self.adb.binary_output

        def output(serial, script, timeout=90):
            if "cat " in script:
                (self.phones.sdcard(S24) / "Documents/notes/deep/a.txt").write_bytes(b"HELLO")
            return original(serial, script, timeout)

        self.adb.binary_output = output
        with self.assertRaisesRegex(MigrationError, "changed since initial snapshot"):
            source_backup(self.adb, S24, self.backups, ["DCIM", "Music", "Documents"])

    def test_wrong_phone_after_reconnect(self):
        devices = self.adb.discover()
        dst = next(d for d in devices if d.serial == FP6)
        backup = source_backup(self.adb, S24, self.backups, ["Music"])
        self.phones.set(FP6, fail_at=self.phones.get(FP6)["calls"] + 5, fail_mode="before", return_after=1)
        (self.phones.base / FP6 / "phone/props").write_text(
            "ro.product.model=FP5\nro.product.manufacturer=Fairphone\nro.build.version.release=14\nsys.boot_completed=1\n"
        )
        with self.assertRaisesRegex(MigrationError, "identity"):
            journalled(
                lambda session, created: resume_restore(
                    self.adb, FP6, backup["backup"], session=session, on_created=created
                ),
                self.adb,
                identity(dst),
                sleep=lambda s: None,
            )

    def test_apps(self):
        self.phones.add_app(S24, "org.fdroid.fdroid", ["base.apk"])
        self.phones.add_app(S24, "com.example.split", ["base.apk", "split_config.arm64_v8a.apk"])
        self.phones.add_app(FP6, "org.fdroid.fdroid", ["base.apk"])
        result = transfer_apps(self.adb, S24, FP6, ["org.fdroid.fdroid", "com.example.split"], self.backups)
        self.assertEqual(result["results"]["org.fdroid.fdroid"]["status"], "skipped")
        self.assertEqual(result["results"]["com.example.split"]["status"], "installed")
        self.assertIn("com.example.split", self.phones.get(FP6)["packages"])
        self.assertTrue(all(e[0] in ("shell", "pull") for e in self.phones.log(S24)))

    def test_contacts_export(self):
        vcf = self.phones.sdcard(S24) / "Download/Contacts.vcf"
        vcf.parent.mkdir(parents=True, exist_ok=True)
        vcf.write_bytes(b"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Viktor Tsoi\r\nEND:VCARD\r\n")
        result = transfer_export(self.adb, S24, FP6, "contacts", "Contacts.vcf", self.backups)
        self.assertEqual(result["status"], "file verified; import pending")
        copied = self.phones.base / FP6 / result["destination"].lstrip("/")
        self.assertEqual(copied.read_bytes(), vcf.read_bytes())

    def test_legacy_folder_copy(self):
        plan = prepare(self.adb, S24, FP6, ["Music"], self.backups)
        result = execute(self.adb, plan, layout="media")
        self.assertEqual(result["status"], "verified")
        self.assertSourceUntouched()


if __name__ == "__main__":
    unittest.main()
