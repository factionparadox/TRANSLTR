# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import replace
from pathlib import Path
from engine import MigrationError
from reconnect import journalled, identity, phase_ready
from source_backup import source_backup, CHUNK
from resume import resume_restore
from test_source_backup import SourceFake


class Clock:
    def __init__(self):
        self.now = 0

    def clock(self):
        return self.now

    def sleep(self, n):
        self.now += n


class ReconnectTests(unittest.TestCase):
    def setUp(self):
        # The automatic-recovery tests below follow the chunked path used for big videos.
        for module in ("source_backup", "resume"):
            chunked = patch(module + ".BATCH_FILE", 0)
            chunked.start()
            self.addCleanup(chunked.stop)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.adb = SourceFake(self.root)
        self.clock = Clock()
        self.logs = []
        self.options = dict(
            clock=self.clock.clock, sleep=self.clock.sleep, report=self.logs.append, timeout=6
        )

    def test_source_auto(self):
        p = self.adb.path("S24", "/sdcard/Music/track with spaces.flac")
        p.write_bytes(b"z" * (CHUNK * 2 + 13))
        self.adb.fail_at = 2
        r = journalled(
            lambda session, created: source_backup(
                self.adb, "S24", self.root, ["Music"], session=session, on_created=created
            ),
            self.adb,
            identity(self.adb.a),
            **self.options,
        )
        self.assertEqual([x[1] for x in self.adb.reads], [0, CHUNK, CHUNK, 2 * CHUNK])
        self.assertEqual(len(list(self.root.glob("Android-migration-*"))), 1)
        self.assertEqual(
            p.read_bytes(), (Path(r["backup"]) / "files/Music/track with spaces.flac").read_bytes()
        )
        self.assertFalse(self.adb.writes)

    def test_destination_auto(self):
        p = self.adb.path("S24", "/sdcard/Music/track with spaces.flac")
        p.write_bytes(b"z" * (CHUNK + 16))
        backup = source_backup(self.adb, "S24", self.root, ["Music"])["backup"]
        self.adb.fail_second = True
        r = journalled(
            lambda session, created: resume_restore(self.adb, "FP6", backup, session, on_created=created),
            self.adb,
            identity(self.adb.b),
            **self.options,
        )
        self.assertEqual(self.adb.sent, [CHUNK, 8, 8])
        self.assertEqual(len(list(Path(backup).glob("resume-*.json"))), 1)
        self.assertEqual(
            p.read_bytes(),
            next(self.root.glob("FP6/sdcard/Music/track with spaces.flac")).read_bytes(),
        )
        self.assertEqual(r["files"], 1)

    def test_wait_for_same_phone(self):
        attempts = []
        original = self.adb.discover

        def operation(session, created):
            attempts.append(session)
            if not session:
                created("journal")
                raise MigrationError("USB connection lost")
            return session

        self.adb.discover = lambda: original() if self.clock.now >= 4 else [self.adb.a]
        self.assertEqual(journalled(operation, self.adb, identity(self.adb.b), **self.options), "journal")
        self.assertEqual(self.clock.now, 4)
        self.assertEqual(attempts, [None, "journal"])

    def test_wrong_identity(self):
        expected = identity(self.adb.b)
        self.adb.b = replace(self.adb.b, model="Different")
        with self.assertRaisesRegex(MigrationError, "identity differs"):
            journalled(
                lambda s, c: (_ for _ in ()).throw(MigrationError("USB connection lost")),
                self.adb,
                expected,
                session="journal",
                **self.options,
            )

    def test_no_retry_integrity(self):
        attempts = []

        def fail(s, c):
            attempts.append(s)
            raise MigrationError("Hash mismatch after USB disconnect")

        with self.assertRaisesRegex(MigrationError, "Hash mismatch"):
            journalled(fail, self.adb, identity(self.adb.a), session="journal", **self.options)
        self.assertEqual(len(attempts), 1)

    def test_timeout(self):
        self.adb.lost = True
        with self.assertRaisesRegex(MigrationError, "come back in time.*press Transfer"):
            journalled(
                lambda s, c: (_ for _ in ()).throw(MigrationError("USB connection lost")),
                self.adb,
                identity(self.adb.b),
                session="journal",
                **self.options,
            )
        self.assertEqual(self.clock.now, 6)

    def test_cancel(self):
        self.adb.lost = True
        with self.assertRaisesRegex(MigrationError, "Stopped"):
            journalled(
                lambda s, c: (_ for _ in ()).throw(MigrationError("USB connection lost")),
                self.adb,
                identity(self.adb.b),
                session="journal",
                stop=lambda: self.clock.now >= 2,
                **self.options,
            )

    def test_no_journal_retry_is_bounded(self):
        # Nothing was started yet, so waiting and starting again is safe, but not forever.
        attempts = []

        def fail(s, c):
            attempts.append(s)
            raise MigrationError("USB connection lost")

        with self.assertRaisesRegex(MigrationError, "USB connection lost"):
            journalled(fail, self.adb, identity(self.adb.b), **self.options)
        self.assertEqual(attempts, [None] * 101)

    def test_waits_for_the_phone_until_stop_by_default(self):
        # On 12 Dec the S24 was gone longer than the old two-minute limit while nobody
        # was watching. Now it waits until the phone is back or Stop is pressed.
        self.adb.lost = True
        sleeps = []

        def sleep(n):
            sleeps.append(n)
            self.clock.sleep(n)

        options = dict(self.options, sleep=sleep, stop=lambda: len(sleeps) > 3000)
        del options["timeout"]
        with self.assertRaisesRegex(MigrationError, "Stopped"):
            journalled(
                lambda s, c: (_ for _ in ()).throw(MigrationError("USB connection lost")),
                self.adb,
                identity(self.adb.b),
                session="journal",
                **options,
            )
        self.assertGreater(self.clock.now, 3600)  # over an hour of waiting

    def test_phase_wait_before_allocation(self):
        original = self.adb.discover
        self.adb.discover = lambda: original() if self.clock.now >= 4 else [self.adb.a]
        phase_ready(self.adb, identity(self.adb.b), **self.options)
        self.assertEqual(self.clock.now, 4)
        self.assertEqual(len(list(self.root.glob("Android-migration-*"))), 0)
        self.assertFalse(self.adb.writes)

    def test_phase_wrong_identity_before_allocation(self):
        expected = identity(self.adb.b)
        self.adb.b = replace(self.adb.b, model="Different")
        with self.assertRaisesRegex(MigrationError, "identity changed"):
            phase_ready(self.adb, expected, **self.options)
        self.assertFalse(self.adb.writes)

    def test_phase_wait_disabled(self):
        self.adb.lost = True
        with self.assertRaisesRegex(MigrationError, "not ready"):
            phase_ready(self.adb, identity(self.adb.b), enabled=False, **self.options)
        self.assertEqual(self.clock.now, 0)
