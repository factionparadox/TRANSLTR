# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing any folder on the phone: the rules, the listing, and a whole transfer."""

import os
import tempfile
import unittest
from pathlib import Path

from engine import USBADB, MigrationError, check_folder, normalise, prepare
from fakephone import FakePhones, available
from resume import resume_restore
from source_backup import phone_entries, phone_folders, source_backup


class Rules(unittest.TestCase):
    def test_allowed(self):
        for f in ("DCIM", "DCIM/Camera", "FLAC Collection", "Music/Kino/Группа крови", "WhatsApp/Media"):
            self.assertEqual(check_folder(f), f)

    def test_refused(self):
        for f in (
            "",
            "/DCIM",
            "Android",
            "Android/data",
            ".hidden",
            "DCIM/../Android",
            "a//b",
            "a/",
            "x\ny",
            None,
        ):
            with self.assertRaises(MigrationError, msg=repr(f)):
                check_folder(f)

    def test_normalise(self):
        self.assertEqual(normalise(["DCIM/Camera", "Music", "DCIM", "Music"]), ["Music", "DCIM"])
        self.assertEqual(normalise(["DCIM/Camera", "DCIM/Screenshots"]), ["DCIM/Camera", "DCIM/Screenshots"])
        self.assertEqual(normalise(["Music", "Music Videos"]), ["Music", "Music Videos"])  # not a parent


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class OnPhones(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name)
        self.phones = FakePhones(self.base / "phones")
        self.phones.add("S", "samsung", "SM-S921B", "e1s")
        self.phones.add("F", "Fairphone", "FP6", "FP6")
        self.adb = USBADB(str(self.phones.adb))
        s = self.phones.sdcard("S")
        self.files = {
            "DCIM/Camera/a.jpg": os.urandom(3000),
            "DCIM/Screenshots/s.png": os.urandom(500),
            "FLAC Collection/Kino/Кукушка.flac": os.urandom(9000),
            "Music/keep-out.mp3": os.urandom(800),
            "Android/data/app/secret": b"x",
            ".hidden/x": b"y",
            "Tax return 2025.pdf": os.urandom(1234),
            "Documents/letters/old.txt": b"keep out",
            "Documents/cv.odt": os.urandom(700),
        }
        for name, body in self.files.items():
            (s / name).parent.mkdir(parents=True, exist_ok=True)
            (s / name).write_bytes(body)

    def test_listing(self):
        top = dict(phone_folders(self.adb, "S"))
        self.assertEqual(sorted(top), ["DCIM", "Documents", "FLAC Collection", "Music"])
        self.assertGreaterEqual(top["FLAC Collection"], 9000)
        self.assertEqual(
            [f for f, _ in phone_folders(self.adb, "S", "DCIM")], ["DCIM/Camera", "DCIM/Screenshots"]
        )
        with self.assertRaises(MigrationError):
            phone_folders(self.adb, "S", "Android")

    def test_entries_through_android_storage_link(self):
        self.assertTrue(self.phones.sdcard("S").is_symlink())  # /sdcard is a link, as on Android
        root = phone_entries(self.adb, "S")
        self.assertIn(("Tax return 2025.pdf", False, 1234), root)
        self.assertEqual([e[0] for e in root if e[1]], ["DCIM", "Documents", "FLAC Collection", "Music"])
        docs = phone_entries(self.adb, "S", "Documents")
        self.assertEqual(
            [(p, f) for p, f, _ in docs], [("Documents/letters", True), ("Documents/cv.odt", False)]
        )
        self.assertEqual(docs[1][2], 700)  # files: exact bytes; folders: disk usage

    def test_single_files_and_a_folder(self):
        vault = self.base / "vault"
        vault.mkdir()
        chosen = ["Tax return 2025.pdf", "Documents/cv.odt", "DCIM/Camera"]
        plan = prepare(self.adb, "S", "F", chosen, vault)
        backup = source_backup(self.adb, "S", vault, plan.folders, plan.missing)
        resume_restore(self.adb, "F", backup["backup"])
        f = self.phones.sdcard("F")
        got = sorted(str(p.relative_to(f)) for p in f.rglob("*") if p.is_file())
        self.assertEqual(got, ["DCIM/Camera/a.jpg", "Documents/cv.odt", "Tax return 2025.pdf"])
        self.assertEqual((f / "Tax return 2025.pdf").read_bytes(), self.files["Tax return 2025.pdf"])

    def test_custom_folder_and_one_subfolder(self):
        vault = self.base / "vault"
        vault.mkdir()
        plan = prepare(self.adb, "S", "F", ["FLAC Collection", "DCIM/Camera"], vault)
        backup = source_backup(self.adb, "S", vault, plan.folders, plan.missing)
        resume_restore(self.adb, "F", backup["backup"])
        f = self.phones.sdcard("F")
        got = sorted(str(p.relative_to(f)) for p in f.rglob("*") if p.is_file())
        self.assertEqual(got, ["DCIM/Camera/a.jpg", "FLAC Collection/Kino/Кукушка.flac"])
        self.assertEqual(
            (f / "FLAC Collection/Kino/Кукушка.flac").read_bytes(),
            self.files["FLAC Collection/Kino/Кукушка.flac"],
        )

    def test_android_folder_refused(self):
        with self.assertRaises(MigrationError):
            prepare(self.adb, "S", "F", ["Android/data"], self.base)


if __name__ == "__main__":
    unittest.main()
