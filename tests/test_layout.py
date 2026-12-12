# SPDX-License-Identifier: GPL-3.0-or-later
import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace
from test_engine import Fake
from engine import prepare, execute, destination_layout, MigrationError
from extensions import recover


class LayoutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.adb = Fake(self.root)
        self.music = self.adb.path("FP6", "/sdcard/Music")
        self.music.mkdir()
        (self.music / "track with spaces.flac").write_bytes(b"original target")
        self.photos = self.adb.path("S24", "/sdcard/DCIM")
        self.photos.mkdir()
        (self.photos / "photo.jpg").write_bytes(b"photo")

    def plan(self):
        return prepare(self.adb, "S24", "FP6", ["Music", "DCIM"], self.root)

    def test_standard_layout_and_existing_files(self):
        result = execute(self.adb, self.plan(), layout="media")
        self.assertEqual(result["verified_folders"], ["Music", "DCIM"])
        self.assertTrue(result["destinations"]["Music"].startswith("/sdcard/Music/Migration-"))
        self.assertTrue(result["destinations"]["DCIM"].startswith("/sdcard/DCIM/Migration-"))
        self.assertEqual((self.music / "track with spaces.flac").read_bytes(), b"original target")
        self.assertEqual(
            (self.adb.path("FP6", result["destinations"]["Music"]) / "track with spaces.flac").read_bytes(),
            b"music",
        )
        self.assertEqual(
            (self.adb.path("FP6", result["destinations"]["DCIM"]) / "photo.jpg").read_bytes(), b"photo"
        )
        self.assertTrue(all(w[0] == "FP6" for w in self.adb.writes))

    def test_recovery_standard_layout(self):
        first = execute(self.adb, self.plan())
        second = recover(self.adb, "FP6", first["backup"], layout="media")
        self.assertEqual(second["verified_folders"], ["Music", "DCIM"])
        self.assertNotEqual(first["destinations"], second["destinations"])
        self.assertEqual((self.music / "track with spaces.flac").read_bytes(), b"original target")

    def test_duplicate_imports_are_separate(self):
        first = execute(self.adb, self.plan(), layout="media")
        second = recover(self.adb, "FP6", first["backup"], layout="media")
        self.assertNotEqual(first["destinations"]["Music"], second["destinations"]["Music"])
        self.assertTrue(self.adb.path("FP6", first["destinations"]["Music"]).is_dir())

    def test_colliding_directory_refused(self):
        base = self.music / "Migration-abcdef123456"
        base.mkdir()
        (base / "keep").write_bytes(b"keep")
        with patch("engine.uuid.uuid4", return_value=SimpleNamespace(hex="abcdef1234560000")):
            with self.assertRaises(FileExistsError):
                destination_layout(self.adb, "FP6", ["Music"], "media", lambda: None)
        self.assertEqual((base / "keep").read_bytes(), b"keep")

    def test_invalid_layout_rejected_before_writes(self):
        with self.assertRaises(MigrationError):
            destination_layout(self.adb, "FP6", ["Music"], "wrong", lambda: None)
        self.assertFalse(self.adb.writes)

    def test_corruption_report_never_claims_verified(self):
        self.adb.corrupt = True
        with self.assertRaises(MigrationError):
            execute(self.adb, self.plan(), layout="media")
        report = json.loads(next(self.root.glob("Android-migration-*/result.json")).read_text())
        self.assertEqual(report["status"], "incomplete")
        self.assertEqual(report["verified_folders"], [])
        self.assertIn("Music", report["destinations"])


if __name__ == "__main__":
    unittest.main()
