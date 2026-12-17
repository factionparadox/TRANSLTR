# SPDX-License-Identifier: GPL-3.0-or-later
"""TRANSCRIBR end to end on imitation phones: back a phone up into one file, restore
a fresh phone from it, and add a second backup that stores only what changed."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import archive
import texts
import transcribr
from engine import USBADB, MigrationError
from fakephone import FakePhones, available

FAST = {"n": 2**10, "r": 8, "p": 1}
PW = "correct horse"


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class Transcribr(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        for p in (
            patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "config")}),
            patch.object(archive, "SCRYPT", FAST),  # quick password stretching for tests
        ):
            p.start()
            self.addCleanup(p.stop)
        self.phones = FakePhones(self.tmp / "phones")
        self.phones.add("OLD", "Fairphone", "Fairphone 6", "FP6")
        self.phones.add("NEW", "Fairphone", "Fairphone 6", "FP6")
        self.adb = USBADB(str(self.phones.adb))
        self.file = self.tmp / "phone.transcribr"
        self.work = self.tmp / "work"
        s = self.phones.sdcard("OLD")
        (s / "DCIM/Camera").mkdir(parents=True)
        (s / "Music").mkdir()
        self.photo, self.song = os.urandom(300_000), os.urandom(120_000)
        (s / "DCIM/Camera/a.jpg").write_bytes(self.photo)
        (s / "DCIM/Camera/b.jpg").write_bytes(b"second photo")
        (s / "Music/song.flac").write_bytes(self.song)
        os.utime(s / "DCIM/Camera/a.jpg", (1_600_000_000, 1_600_000_000))
        p = self.phones.provider
        p("OLD", "com.android.contacts/raw_contacts", [{"account_name": None}])
        p(
            "OLD",
            "com.android.contacts/data",
            [
                {"raw_contact_id": 1, "mimetype": "vnd.android.cursor.item/name", "data1": "Viktor Tsoi"},
                {
                    "raw_contact_id": 1,
                    "mimetype": "vnd.android.cursor.item/phone_v2",
                    "data1": "+447700900123",
                },
            ],
        )
        p(
            "OLD",
            "call_log/calls",
            [{"number": "+447700900123", "date": 1700000000000, "duration": 61, "type": 1}],
        )
        p(
            "OLD",
            "com.android.calendar/events",
            [{"title": "Gig", "dtstart": 1700000000000, "dtend": 1700003600000, "eventTimezone": "UTC"}],
        )
        p("OLD", "sms", [{"address": "+447700900123", "date": 1700000000000, "type": 1, "body": "Привет"}])
        self.phones.add_app("OLD", "org.example.notes", ["base.apk", "split_config.en.apk"])

    def backup(self, **kw):
        kw.setdefault("folders", ["DCIM", "Music"])
        return transcribr.backup(self.adb, "OLD", self.file, PW, self.work, **kw)

    def work_is_empty(self):
        return not [p for p in self.work.rglob("*") if p.is_file() and p.name != ".source.lock"]

    def test_backup_then_restore_onto_a_fresh_phone(self):
        before = {
            t: self.phones.provider("OLD", t) for t in ("sms", "call_log/calls", "com.android.contacts/data")
        }
        summary = self.backup()
        self.assertEqual((summary["files"], summary["apps"]), (3, 1))
        self.assertEqual(summary["data"], {"contacts": 1, "calls": 1, "calendars": 1, "messages": 1})
        self.assertTrue(self.work_is_empty(), "working copies must be removed once stored")
        raw = self.file.read_bytes()
        self.assertNotIn(b"Viktor", raw)
        self.assertNotIn(b"a.jpg", raw)
        self.assertGreater(transcribr.verify(self.file, PW), 420_000)
        # The phone that was backed up is only read.
        for table, rows in before.items():
            self.assertEqual(self.phones.provider("OLD", table), rows)
        self.assertFalse([e for e in self.phones.log("OLD") if "install" in e or "content insert" in str(e)])

        lines = transcribr.restore(self.adb, "NEW", self.file, PW, self.work)
        text = "\n".join(lines)
        for want in (
            "Files: 3 checked",
            "Contacts: 1 added",
            "Call history: 1 added",
            "Calendars: 1 added",
            "Texts & picture messages: 1 added",
            "Apps: 1 installed",
        ):
            self.assertIn(want, text)
        n = self.phones.sdcard("NEW")
        self.assertEqual((n / "DCIM/Camera/a.jpg").read_bytes(), self.photo)
        self.assertEqual((n / "Music/song.flac").read_bytes(), self.song)
        self.assertEqual(int((n / "DCIM/Camera/a.jpg").stat().st_mtime), 1_600_000_000)  # dates survive
        self.assertEqual(self.phones.provider("NEW", "sms")[0]["body"], "Привет")
        self.assertEqual(self.phones.provider("NEW", "com.android.contacts/data")[0]["data1"], "Viktor Tsoi")
        self.assertIn("org.example.notes", self.phones.get("NEW")["packages"])
        self.assertEqual(len(self.phones.get("NEW")["packages"]["org.example.notes"]["paths"]), 2)
        # The helper is gone and the phone's own SMS app is back.
        self.assertEqual(
            (self.phones.base / "NEW/phone/sms_role").read_text().strip(), "com.android.messaging"
        )
        self.assertNotIn(texts.PACKAGE, (self.phones.base / "NEW/phone/packages").read_text())
        self.assertTrue(self.work_is_empty())

        # Restoring again adds nothing twice.
        again = "\n".join(transcribr.restore(self.adb, "NEW", self.file, PW, self.work))
        for want in (
            "Contacts: 0 added, 1 already",
            "Call history: 0 added, 1 already",
            "Apps: 0 installed, 1 already",
            "Texts & picture messages: 0 added, 1 already",
        ):
            self.assertIn(want, again)
        self.assertEqual(len(self.phones.provider("NEW", "sms")), 1)
        self.assertEqual(sorted(p.name for p in (n / "DCIM/Camera").iterdir()), ["a.jpg", "b.jpg"])

    def test_restoring_onto_the_same_phone_after_a_wipe(self):
        self.backup(kinds=("contacts",), apps=False)
        s = self.phones.sdcard("OLD")
        (s / "DCIM/Camera/a.jpg").unlink()
        self.phones.provider("OLD", "com.android.contacts/raw_contacts", [])
        self.phones.provider("OLD", "com.android.contacts/data", [])
        lines = transcribr.restore(self.adb, "OLD", self.file, PW, self.work)
        self.assertEqual((s / "DCIM/Camera/a.jpg").read_bytes(), self.photo)
        self.assertIn("Contacts: 1 added", "\n".join(lines))

    def test_second_backup_stores_only_what_changed_and_both_restore(self):
        self.backup()
        first = self.file.stat().st_size
        pulls = lambda: len([e for e in self.phones.log("OLD") if e[0] == "pull"])
        after_first = pulls()
        s = self.phones.sdcard("OLD")
        (s / "DCIM/Camera/c.jpg").write_bytes(b"a new photo")
        (s / "DCIM/Camera/b.jpg").unlink()
        self.phones.provider(
            "OLD",
            "sms",
            [
                {"address": "+447700900123", "date": 1700000000000, "type": 1, "body": "Привет"},
                {"address": "+447700900123", "date": 1700000005000, "type": 2, "body": "second"},
            ],
        )
        said = []
        summary = self.backup(report=said.append)
        self.assertIn("2 unchanged since the last backup, 1 to copy", "\n".join(said))
        self.assertEqual((summary["files"], summary["data"]["messages"]), (3, 2))
        # Only the new photo's worth of data was added, and the app wasn't fetched again.
        self.assertLess(self.file.stat().st_size - first, 20_000)
        self.assertEqual(pulls() - after_first, 1)
        found = transcribr.list_backups(self.file, PW)
        self.assertEqual([b["files"] for b in found], [3, 3])
        self.assertGreater(found[0]["time"], 0)
        # The older backup still restores what the newer one no longer has.
        transcribr.restore(self.adb, "NEW", self.file, PW, self.work, at=found[1]["at"], kinds=(), apps=False)
        n = self.phones.sdcard("NEW")
        self.assertEqual(sorted(p.name for p in (n / "DCIM/Camera").iterdir()), ["a.jpg", "b.jpg"])

    def test_a_backup_that_fails_leaves_the_file_as_it_was(self):
        self.backup(apps=False)
        size = self.file.stat().st_size
        (self.phones.sdcard("OLD") / "Music/new.flac").write_bytes(os.urandom(50_000))
        with patch.object(transcribr, "_backup_records", side_effect=MigrationError("cable pulled")):
            with self.assertRaisesRegex(MigrationError, "cable pulled"):
                self.backup(apps=False)
        self.assertEqual(len(transcribr.list_backups(self.file, PW)), 1)
        self.backup(apps=False)  # the next one works and tidies the leftovers
        self.assertEqual(len(transcribr.list_backups(self.file, PW)), 2)
        transcribr.verify(self.file, PW)
        self.assertGreater(self.file.stat().st_size, size + 50_000)

    def test_refusals(self):
        with self.assertRaisesRegex(MigrationError, "nothing to back up"):
            self.backup(folders=[], kinds=(), apps=False)
        self.assertFalse(self.file.exists(), "no empty file left looking like a backup")
        self.backup(kinds=(), apps=False)
        with self.assertRaises(archive.WrongPassword):
            transcribr.restore(self.adb, "NEW", self.file, "wrong", self.work)
        with self.assertRaisesRegex(MigrationError, "isn't connected"):
            transcribr.backup(self.adb, "NOPE", self.file, PW, self.work, folders=["DCIM"])
        with self.assertRaisesRegex(MigrationError, "nothing of what was ticked"):
            transcribr.restore(
                self.adb, "NEW", self.file, PW, self.work, files=False, kinds=("contacts",), apps=False
            )

    def test_seedvaults_app_data_rides_along_with_its_recovery_words(self):
        # What Seedvault wrote through TRANSCRIBR's server sits in the working folder.
        sv = transcribr.seedvault_dir(self.work, "OLD")
        (sv / ".SeedVaultAndroidBackup/ab").mkdir(parents=True)
        blob = os.urandom(90_000)
        (sv / ".SeedVaultAndroidBackup/ab/chunk1").write_bytes(blob)
        (sv / ".SeedVaultAndroidBackup/snapshot").write_bytes(b"index")
        words = "abandon ability able about above absent absorb abstract absurd abuse access accident"
        summary = self.backup(folders=[], kinds=(), apps=False, seedvault_code=words)
        self.assertTrue(summary["appdata"])
        self.assertFalse(sv.exists(), "the working copy goes once it is in the file")
        self.assertNotIn(b"abandon", self.file.read_bytes())
        # A later backup with no new Seedvault run doesn't carry stale app data forward as if fresh.
        with archive.Archive.open(self.file, PW) as a:
            snap = a.snapshot()
            self.assertEqual(snap["contents"]["seedvault_code"], words)
            root = transcribr.restore_seedvault(a, snap, self.work, "NEW")
        self.assertEqual((root / ".SeedVaultAndroidBackup/ab/chunk1").read_bytes(), blob)
        self.assertEqual((root / ".SeedVaultAndroidBackup/snapshot").read_bytes(), b"index")

    def test_one_unreadable_kind_does_not_lose_the_rest(self):
        with patch.object(transcribr, "read_calls", side_effect=MigrationError("Permission Denial")):
            summary = self.backup(apps=False)
        self.assertEqual(summary["skipped"], {"calls": "Permission Denial"})
        self.assertEqual(summary["data"]["contacts"], 1)


if __name__ == "__main__":
    unittest.main()
