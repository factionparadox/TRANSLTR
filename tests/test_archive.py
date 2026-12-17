# SPDX-License-Identifier: GPL-3.0-or-later
"""The TRANSCRIBR backup file: growing, encrypted, tamper-evident, safe against cut-short backups."""

import os
import tempfile
import unittest
from pathlib import Path

import archive
from archive import Archive, WrongPassword
from engine import MigrationError

FAST = {"n": 2**10, "r": 8, "p": 1}  # weak password stretching, so tests are quick


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.path = self.dir / "phone.transcribr"

    def file(self, name, data):
        p = self.dir / name
        p.write_bytes(data)
        return p

    def backup(self, a, files):
        """Store {name: bytes} and commit a snapshot listing them."""
        listing = {}
        for name, data in files.items():
            sha, size = a.add_file(self.file("in-" + name, data))
            listing[name] = {"sha256": sha, "size": size}
        return a.commit({"files": listing})

    def test_round_trip_and_nothing_readable_on_disk(self):
        big = os.urandom(archive.PIECE * 2 + 12345)  # spans three pieces
        secret = b"my very recognisable secret text " * 50
        with Archive.create(self.path, "pw", FAST) as a:
            self.backup(a, {"big.bin": big, "note.txt": secret, "empty": b""})
        raw = self.path.read_bytes()
        self.assertNotIn(b"recognisable", raw)
        self.assertNotIn(b"note.txt", raw)  # names are encrypted too
        self.assertEqual(oct(self.path.stat().st_mode & 0o777), "0o600")
        with Archive.open(self.path, "pw") as a:
            snap = a.snapshot()
            files = snap["contents"]["files"]
            self.assertEqual(a.bytes_of(snap, files["big.bin"]["sha256"]), big)
            self.assertEqual(a.bytes_of(snap, files["note.txt"]["sha256"]), secret)
            self.assertEqual(a.bytes_of(snap, files["empty"]["sha256"]), b"")
            a.extract(snap, files["big.bin"]["sha256"], self.dir / "out/deep/big.bin")
            self.assertEqual((self.dir / "out/deep/big.bin").read_bytes(), big)
            self.assertEqual(a.verify(snap), len(big) + len(secret))

    def test_wrong_password_and_wrong_file(self):
        Archive.create(self.path, "right", FAST).close()
        with self.assertRaises(WrongPassword):
            Archive.open(self.path, "wrong")
        with self.assertRaisesRegex(MigrationError, "already exists"):
            Archive.create(self.path, "right", FAST)
        other = self.file("not.transcribr", b"hello")
        with self.assertRaisesRegex(MigrationError, "isn't a TRANSCRIBR backup"):
            Archive.open(other, "x")
        with self.assertRaisesRegex(MigrationError, "password"):
            Archive.create(self.dir / "x", "", FAST)
        with Archive.open(self.path, "right") as a:
            with self.assertRaisesRegex(MigrationError, "doesn't hold a backup yet"):
                a.snapshot()

    def test_second_backup_only_adds_what_changed(self):
        same = os.urandom(3_000_000)
        with Archive.create(self.path, "pw", FAST) as a:
            self.backup(a, {"same.bin": same, "old.txt": b"old"})
        first = self.path.stat().st_size
        with Archive.open(self.path, "pw", write=True) as a:
            self.assertTrue(a.has(__import__("hashlib").sha256(same).hexdigest()))
            # Unchanged file, a renamed copy of it, and one new small file.
            self.backup(a, {"same.bin": same, "copy of same.bin": same, "new.txt": b"new"})
        grown = self.path.stat().st_size - first
        self.assertLess(grown, 2000)  # a snapshot and three bytes, not another 3 MB
        with Archive.open(self.path, "pw") as a:
            snaps = a.snapshots()
            self.assertEqual(len(snaps), 2)
            newest, oldest = a.snapshot(snaps[0][0]), a.snapshot(snaps[1][0])
            self.assertEqual(set(newest["contents"]["files"]), {"same.bin", "copy of same.bin", "new.txt"})
            # The older backup is still whole, including the file the newer one dropped.
            self.assertEqual(a.bytes_of(oldest, oldest["contents"]["files"]["old.txt"]["sha256"]), b"old")
            self.assertEqual(
                a.bytes_of(newest, newest["contents"]["files"]["copy of same.bin"]["sha256"]), same
            )

    def test_cut_short_backup_is_discarded_and_earlier_ones_survive(self):
        with Archive.create(self.path, "pw", FAST) as a:
            self.backup(a, {"keep.txt": b"safe"})
        good = self.path.stat().st_size
        # A backup that stores a file and then dies before its snapshot is written.
        a = Archive.open(self.path, "pw", write=True)
        a.add_file(self.file("half", os.urandom(500_000)))
        a._f.flush()
        a.close()
        self.assertGreater(self.path.stat().st_size, good)
        # Even with half a record at the very end.
        with open(self.path, "ab") as f:
            f.write(b"B\x00\x01")
        with Archive.open(self.path, "pw") as a:  # reading ignores the leftovers
            snap = a.snapshot()
            self.assertEqual(a.bytes_of(snap, snap["contents"]["files"]["keep.txt"]["sha256"]), b"safe")
        with Archive.open(self.path, "pw", write=True) as a:  # writing removes them
            self.assertEqual(self.path.stat().st_size, good)
            self.backup(a, {"keep.txt": b"safe", "more.txt": b"more"})
        with Archive.open(self.path, "pw") as a:
            self.assertEqual(len(a.snapshots()), 2)
            a.verify(a.snapshot())

    def test_damage_is_detected(self):
        data = os.urandom(200_000)
        with Archive.create(self.path, "pw", FAST) as a:
            self.backup(a, {"a.bin": data})
        raw = bytearray(self.path.read_bytes())
        raw[len(raw) // 2] ^= 1  # one flipped bit in the middle of the file's data
        self.path.write_bytes(raw)
        with Archive.open(self.path, "pw") as a:
            with self.assertRaisesRegex(MigrationError, "damaged"):
                a.verify(a.snapshot())

    def test_file_that_does_not_match_the_phones_fingerprint_is_refused(self):
        with Archive.create(self.path, "pw", FAST) as a:
            with self.assertRaisesRegex(MigrationError, "changed or was damaged"):
                a.add_file(self.file("x", b"abc"), sha256="0" * 64)
            # Nothing of it is kept, and the file still works afterwards.
            sha, _ = a.add_file(self.file("y", b"abc"))
            a.commit({"files": {"y": {"sha256": sha, "size": 3}}})
        with Archive.open(self.path, "pw") as a:
            a.verify(a.snapshot())
            with self.assertRaisesRegex(MigrationError, "doesn't hold that file"):
                a.bytes_of(a.snapshot(), "0" * 64)

    def test_small_items_and_commit_guard(self):
        with Archive.create(self.path, "pw", FAST) as a:
            sha, size = a.add_bytes(b'{"kind":"contact"}\n')
            with self.assertRaisesRegex(MigrationError, "never stored"):
                a.commit({"data": {"contacts": {"sha256": "f" * 64}}})
            a.commit({"data": {"contacts": {"sha256": sha, "size": size}}})
        with Archive.open(self.path, "pw") as a:
            snap = a.snapshot()
            self.assertEqual(a.bytes_of(snap, sha), b'{"kind":"contact"}\n')


if __name__ == "__main__":
    unittest.main()
