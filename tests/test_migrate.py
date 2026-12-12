# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
import shutil
from migrate import backup, restore, ADB
from unittest.mock import patch


class FakeADB:
    def __init__(self, root):
        self.root = root
        self.calls = []
        for serial in ("S24", "FP6"):
            (root / serial / "sdcard" / "Download").mkdir(parents=True)

    def require(self, serial):
        if serial not in ("S24", "FP6"):
            raise RuntimeError("not connected")

    def inventory(self, serial):
        return {"serial": serial, "packages": ["org.example.music"]}

    def map(self, serial, remote):
        return self.root / serial / remote.lstrip("/")

    def shell(self, serial, *args):
        self.calls.append((serial, *args))
        if args[0] == "mkdir":
            self.map(serial, args[-1]).mkdir(parents="-p" in args, exist_ok="-p" in args)

    def run(self, *args, serial=None, capture=True):
        self.calls.append((serial, *args))
        if args[0] == "shell":
            return "PRESENT" if self.map(serial, args[1].split()[3]).is_dir() else "ABSENT"
        if args[0] == "pull":
            shutil.copytree(self.map(serial, args[-2]), Path(args[-1]))
        if args[0] == "push":
            shutil.copytree(Path(args[1]), self.map(serial, args[2]) / Path(args[1]).name)


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.adb = FakeADB(self.root)
        self.source = self.root / "S24/sdcard/Music"
        self.source.mkdir()
        (self.source / "track with spaces.flac").write_bytes(b"example audio bytes")
        self.backup = self.root / "backup"

    def test_roundtrip_and_missing(self):
        m = backup(self.adb, "S24", self.backup, ["Music", "DCIM"])
        self.assertEqual(m["absent"], ["DCIM"])
        existing = self.root / "FP6/sdcard/Download/existing.txt"
        existing.write_text("keep")
        remote = restore(self.adb, "FP6", self.backup)
        self.assertEqual(
            (self.adb.map("FP6", remote) / "Music/track with spaces.flac").read_bytes(),
            b"example audio bytes",
        )
        self.assertEqual(existing.read_text(), "keep")
        self.assertEqual((self.source / "track with spaces.flac").read_bytes(), b"example audio bytes")

    def test_tampered_backup(self):
        backup(self.adb, "S24", self.backup, ["Music"])
        (self.backup / "files/Music/track with spaces.flac").write_bytes(b"corrupt")
        before = len(self.adb.calls)
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            restore(self.adb, "FP6", self.backup)
        self.assertEqual(before, len(self.adb.calls))

    def test_same_device(self):
        backup(self.adb, "S24", self.backup, ["Music"])
        with self.assertRaisesRegex(RuntimeError, "source"):
            restore(self.adb, "S24", self.backup)

    def test_existing_backup_refused(self):
        self.backup.mkdir()
        with self.assertRaises(FileExistsError):
            backup(self.adb, "S24", self.backup, ["Music"])

    def test_serial_dispatch(self):
        with patch("migrate.subprocess.run") as run:
            run.return_value.stdout = "ok\n"
            self.assertEqual(ADB().run("shell", "getprop", serial="FP6"), "ok")
            self.assertEqual(run.call_args.args[0], ["adb", "-s", "FP6", "shell", "getprop"])


if __name__ == "__main__":
    unittest.main()
