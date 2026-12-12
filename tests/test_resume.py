# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import MigrationError
from migrate import save_json, tree_hash
from resume import resume_restore, safe_relative
from shellfake import ShellFake, needs_shell

ResumeFake = ShellFake  # name used by the GUI smoke tests


@needs_shell
class TestResume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.adb = ShellFake(self.root)
        self.backup = self.root / "backup"
        d = self.backup / "files/Music"
        d.mkdir(parents=True)
        (d / "a.flac").write_bytes(b"a")
        (d / "b.flac").write_bytes(b"bcdef")
        files = tree_hash(self.backup / "files")
        save_json(
            self.backup / "manifest.json",
            {
                "format": 1,
                "source": "S24",
                "folders": ["Music"],
                "files": files,
                "mtimes": {"Music/a.flac": 1500000000},
            },
        )

    def restore(self, journal=None):
        return resume_restore(self.adb, "FP6", self.backup, journal)

    @patch("resume.BATCH_FILE", 0)  # every file takes the chunked, byte-resumable path
    def test_restart_skips_verified(self):
        self.adb.fail_second = True
        with self.assertRaisesRegex(MigrationError, "disconnect"):
            self.restore()
        journal = next(self.backup.glob("resume-*.json"))
        self.adb.fail_second = False
        result = self.restore(journal)
        self.assertEqual(result["reused"], 1)
        self.assertEqual(result["newly_copied"], 1)
        self.assertFalse(list(self.root.glob("FP6/sdcard/Music/.transltr-*.part")))
        # The interrupted file resumed from its verified partial length.
        self.assertEqual(self.adb.sent, [1, 2, 3])
        self.assertEqual(next(self.root.glob("FP6/sdcard/Music/b.flac")).read_bytes(), b"bcdef")

    def test_batch_interrupted_then_resumed(self):
        (self.backup / "files/Music/c.flac").write_bytes(b"ccc")
        files = tree_hash(self.backup / "files")
        save_json(
            self.backup / "manifest.json",
            {"format": 1, "source": "S24", "folders": ["Music"], "files": files},
        )
        self.adb.fail_second = True
        with patch("resume.batches", lambda names, records: ([n] for n in names)):
            with self.assertRaisesRegex(MigrationError, "disconnect"):
                self.restore()
            self.adb.fail_second = False
            result = self.restore(next(self.backup.glob("resume-*.json")))
        self.assertEqual(result["reused"], 1)
        self.assertEqual(result["newly_copied"], 2)
        out = sorted(p.name for p in self.root.glob("FP6/sdcard/Music/*"))
        self.assertEqual(out, ["a.flac", "b.flac", "c.flac"])  # staging folder removed

    def test_one_push_for_small_files(self):
        self.restore()
        self.assertEqual(len([w for w in self.adb.writes if w[1] == "push"]), 1)

    def test_date_restored(self):
        self.restore()
        a = next(self.root.glob("FP6/sdcard/Music/a.flac"))
        self.assertEqual(int(a.stat().st_mtime), 1500000000)

    def test_rehash_conflict(self):
        r = self.restore()
        p = next(self.root.glob("FP6/sdcard/Music/a.flac"))
        p.write_bytes(b"edited")
        with self.assertRaisesRegex(MigrationError, "conflicts"):
            self.restore(r["journal"])
        self.assertEqual(p.read_bytes(), b"edited")

    def test_manifest_changed(self):
        r = self.restore()
        p = self.backup / "manifest.json"
        p.write_text(p.read_text() + "\n")
        with self.assertRaisesRegex(MigrationError, "does not match"):
            self.restore(r["journal"])

    def test_same_device(self):
        with self.assertRaises(MigrationError):
            resume_restore(self.adb, "S24", self.backup)

    def test_path(self):
        self.assertEqual(str(safe_relative("Tax return.pdf")), "Tax return.pdf")  # a file at the root
        for p in ["Music/../x", "/Music/x", "Music/a//b", "Music/a\nb", "", ".."]:
            with self.assertRaises(MigrationError):
                safe_relative(p)

    def test_hash_failure(self):
        self.adb.corrupt = True
        with self.assertRaisesRegex(MigrationError, "hash mismatch|partial length"):
            self.restore()
        self.assertFalse(list(self.root.glob("FP6/sdcard/Music/a.flac")))

    def test_restore_again_reuses_identical_files(self):
        self.restore()
        result = self.restore()  # a second restore of the same backup
        self.assertEqual((result["reused"], result["newly_copied"]), (2, 0))
        self.assertEqual(sorted(p.name for p in self.root.glob("FP6/sdcard/Music/*")), ["a.flac", "b.flac"])

    def test_different_file_with_same_name_kept(self):
        existing = self.adb.path("FP6", "/sdcard/Music/a.flac")
        existing.parent.mkdir(parents=True, exist_ok=True)
        existing.write_bytes(b"the new phone's own a.flac")
        result = self.restore()
        self.assertEqual(result["newly_copied"], 2)
        self.assertEqual(existing.read_bytes(), b"the new phone's own a.flac")  # never overwritten
        self.assertEqual(self.adb.path("FP6", "/sdcard/Music/a (2).flac").read_bytes(), b"a")

    @patch("resume.BATCH_FILE", 0)
    def test_link_in_destination_refused(self):
        self.adb.fail_second = True
        with self.assertRaises(MigrationError):
            self.restore()
        self.adb.fail_second = False
        part = next(self.root.glob("FP6/sdcard/Music/.transltr-*.part"))
        part.unlink()
        part.symlink_to("/sdcard/Download/keep.txt")
        with self.assertRaisesRegex(MigrationError, "Unexpected destination object"):
            self.restore(next(self.backup.glob("resume-*.json")))
        self.assertEqual(self.adb.path("FP6", "/sdcard/Download/keep.txt").read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
