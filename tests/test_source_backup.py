# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import MigrationError, USBADB
from extensions import inspect_backup
from resume import resume_restore
from shellfake import ShellFake, needs_shell
from source_backup import CHUNK, read_range, skipped, source_backup

SourceFake = ShellFake  # name used by the GUI smoke tests


@needs_shell
class TestSource(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.fake = ShellFake(self.root)
        self.music = self.fake.path("S24", "/sdcard/Music/track with spaces.flac")
        self.music.write_bytes(bytes(range(256)) * (CHUNK // 256 * 2 + 4))  # three ranged reads
        os.utime(self.music, (1400000000, 1400000000))
        self.events = []
        # Most tests here exercise the chunked, byte-resumable path used for big videos.
        chunked = patch("source_backup.BATCH_FILE", 0)
        chunked.start()
        self.addCleanup(chunked.stop)

    def backup(self, session=None):
        return source_backup(
            self.fake, "S24", self.root, ["Music", "Download"], session=session, telemetry=self.events.append
        )

    def interrupted(self):
        self.fake.fail_at = 2
        with self.assertRaisesRegex(MigrationError, "disconnect"):
            self.backup()
        root = next(self.root.glob("Android-migration-*"))
        self.assertFalse((root / "manifest.json").exists())
        self.fake.fail_at = None
        return root

    def source_writes(self):
        return [w for w in self.fake.writes if w[0] == "S24"]

    def test_roundtrip(self):
        r = self.backup()
        root, m = inspect_backup(r["backup"])
        self.assertEqual(
            m["files"]["Music/track with spaces.flac"]["sha256"],
            hashlib.sha256(self.music.read_bytes()).hexdigest(),
        )
        self.assertEqual(int((root / "files/Music/track with spaces.flac").stat().st_mtime), 1400000000)
        self.assertEqual(m["mtimes"]["Music/track with spaces.flac"], 1400000000)
        self.assertTrue((root / "files/Download").is_dir())
        self.assertEqual(self.events[-1]["file_bytes"], self.music.stat().st_size)
        self.assertFalse(self.source_writes())
        out = resume_restore(self.fake, "FP6", root)
        self.assertEqual(out["files"], 1)
        self.assertFalse(self.source_writes())
        copied = next(self.root.glob("FP6/sdcard/Music/Migration-*/track with spaces.flac"))
        self.assertEqual(int(copied.stat().st_mtime), 1400000000)

    def test_resume(self):
        root = self.interrupted()
        p = next((root / ".source-parts").glob("*.part"))
        self.assertEqual(p.stat().st_size, CHUNK)
        self.fake.reads.clear()
        self.events.clear()
        r = self.backup(root)
        self.assertIn(CHUNK, [e["file_bytes"] for e in self.events])
        self.assertEqual([x[1] for x in self.fake.reads if x[0] != "batch"], [CHUNK, 2 * CHUNK])
        self.assertEqual((root / "files/Music/track with spaces.flac").read_bytes(), self.music.read_bytes())
        self.assertEqual(r["status"], "backup ready")

    def test_partial_corrupt(self):
        root = self.interrupted()
        p = next((root / ".source-parts").glob("*.part"))
        p.write_bytes(b"corrupt")
        with self.assertRaisesRegex(MigrationError, "prefix differs"):
            self.backup(root)
        self.assertEqual(p.read_bytes(), b"corrupt")
        self.assertFalse((root / "manifest.json").exists())

    def test_changed_source(self):
        root = self.interrupted()
        self.music.write_bytes(b"changed" * (CHUNK // 2))
        with self.assertRaisesRegex(MigrationError, "Source file changed|prefix differs"):
            self.backup(root)
        self.assertFalse((root / "manifest.json").exists())

    def test_wrong_device(self):
        root = self.interrupted()
        with self.assertRaisesRegex(MigrationError, "does not match"):
            source_backup(self.fake, "FP6", self.root, session=root)

    def test_cancel(self):
        with self.assertRaisesRegex(MigrationError, "Stopped"):
            source_backup(self.fake, "S24", self.root, ["Music"], stop=lambda: True)
        self.assertFalse(self.source_writes())

    def test_empty_file(self):
        self.music.write_bytes(b"")
        r = self.backup()
        root, m = inspect_backup(r["backup"])
        self.assertEqual(m["files"]["Music/track with spaces.flac"]["bytes"], 0)

    @patch("source_backup.BATCH_FILE", 64 * 1024**2)
    def test_batch_pull_interrupted_then_resumed(self):
        for i in range(5):
            self.fake.path("S24", f"/sdcard/Music/{i}.mp3").write_bytes(os.urandom(3000 + i))
        self.fake.fail_at = 1
        with self.assertRaisesRegex(MigrationError, "disconnect"):
            self.backup()
        self.fake.fail_at = None
        root = next(self.root.glob("Android-migration-*"))
        r = self.backup(root)
        root, m = inspect_backup(r["backup"])
        self.assertEqual(len(m["files"]), 6)
        self.assertFalse(list((root / ".source-parts").glob("pull-*")))
        self.assertEqual(int((root / "files/Music/track with spaces.flac").stat().st_mtime), 1400000000)

    @patch("source_backup.BATCH_FILE", 64 * 1024**2)
    def test_many_small_files_batched(self):
        self.music.unlink()
        folder = self.fake.path("S24", "/sdcard/Music/album")
        folder.mkdir()
        for i in range(150):
            (folder / f"{i:03} song's name.mp3").write_bytes(os.urandom(1000 + i))
        r = self.backup()
        self.assertEqual(r["files"], 150)
        self.assertLessEqual(len(self.fake.reads), 3)  # 150 files in a few pulls, not 150
        root, m = inspect_backup(r["backup"])
        self.assertEqual(len(m["files"]), 150)

    def test_caches_and_trash_skipped(self):
        for name in (
            "DCIM/.thumbnails/1.jpg",
            "DCIM/Camera/.trashed-1700000000-x.jpg",
            "DCIM/Camera/a.jpg",
            "DCIM/Camera/.pending-1-y.jpg",
        ):
            p = self.fake.path("S24", "/sdcard/" + name)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
        r = source_backup(self.fake, "S24", self.root, ["DCIM"])
        root, m = inspect_backup(r["backup"])
        self.assertEqual(list(m["files"]), ["DCIM/Camera/a.jpg"])
        self.assertTrue(skipped("DCIM/.thumbnails/x/y.jpg"))
        self.assertFalse(skipped("DCIM/.hidden-album/y.jpg"))

    def test_odd_names(self):
        path = self.music.with_name("quote ' $ ; `x` é.flac")
        self.music.rename(path)
        r = self.backup()
        root, m = inspect_backup(r["backup"])
        self.assertEqual((root / "files/Music" / path.name).read_bytes(), path.read_bytes())

    def test_short_read(self):
        with patch.object(self.fake, "binary_output", return_value=b"a"):
            with self.assertRaisesRegex(MigrationError, "Short"):
                read_range(self.fake, "S24", "/sdcard/Music/x", 0, 4)

    def test_local_symlink(self):
        root = self.interrupted()
        (root / "files/Music").rmdir()
        (root / "files/Music").symlink_to(self.root)
        with self.assertRaisesRegex(MigrationError, "Unsafe local folder"):
            self.backup(root)

    def test_raw_output_no_decoding(self):
        a = USBADB()
        a.require = lambda s: None
        with patch("engine.subprocess.run") as run:
            run.return_value.returncode = 0
            run.return_value.stdout = b"\0\xff\r\n"
            self.assertEqual(a.binary_output("S24", "test"), b"\0\xff\r\n")
            self.assertEqual(run.call_args.args[0], ["adb", "-s", "S24", "shell", "-T", "test"])


if __name__ == "__main__":
    unittest.main()
