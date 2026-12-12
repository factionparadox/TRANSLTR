# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import subprocess
import tempfile
import unittest
from pathlib import Path

from chunks import append_script, batches, finalise_script, transfer_partial
from engine import MigrationError
from shellfake import ShellFake, needs_shell


@needs_shell
class ChunkTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.fake = ShellFake(self.root)
        self.local = self.root / "data"
        self.local.write_bytes(bytes(range(256)) * 16)
        self.info = {"bytes": 4096, "sha256": hashlib.sha256(self.local.read_bytes()).hexdigest()}
        self.temp = "/sdcard/Download/.part"
        self.remote = self.fake.path("FP6", self.temp)
        self.events = []

    def send(self, stop=lambda: None, offset=0):
        return transfer_partial(
            self.fake,
            "FP6",
            self.local,
            self.temp,
            self.info,
            stop,
            lambda a, b: self.events.append((a, b)),
            offset=offset,
            chunk_size=1024,
        )

    def test_multiple_chunks_and_progress(self):
        self.send()
        self.assertEqual(self.fake.sent, [1024] * 4)
        self.assertEqual(self.events, [(0, 0), (1024, 1024), (2048, 1024), (3072, 1024), (4096, 1024)])
        self.assertEqual(self.remote.read_bytes(), self.local.read_bytes())

    def test_mid_chunk_disconnect(self):
        self.fake.fail_second = True
        with self.assertRaisesRegex(MigrationError, "disconnect"):
            self.send()
        self.assertEqual(self.remote.stat().st_size, 1536)
        self.fake.fail_second = False
        self.events.clear()
        self.send(offset=1536)
        self.assertEqual(self.events[0], (1536, 0))
        self.assertEqual(sum(x[1] for x in self.events), 2560)
        self.assertEqual(self.remote.read_bytes(), self.local.read_bytes())

    def test_wrong_prefix_refused(self):
        self.remote.write_bytes(b"wrong")
        with self.assertRaisesRegex(MigrationError, "hash mismatch"):
            self.send(offset=5)
        self.assertEqual(self.remote.read_bytes(), b"wrong")
        self.assertFalse(self.fake.sent)

    def test_oversize_refused(self):
        self.remote.write_bytes(b"x" * 4097)
        with self.assertRaisesRegex(MigrationError, "hash mismatch"):
            self.send(offset=4097)

    def test_length_changed_underneath(self):
        self.remote.write_bytes(self.local.read_bytes()[:1024])
        with self.assertRaisesRegex(MigrationError, "partial length"):
            self.send(offset=0)  # caller believed there was no partial file
        self.assertEqual(self.remote.stat().st_size, 1024)

    def test_zero_length(self):
        self.local.write_bytes(b"")
        self.info = {"bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()}
        self.send()
        self.assertTrue(self.remote.is_file())
        self.assertEqual(self.remote.stat().st_size, 0)

    def test_stop_between_chunks(self):
        def stop():
            if self.fake.sent:
                raise MigrationError("Stop")

        with self.assertRaisesRegex(MigrationError, "Stop"):
            self.send(stop)
        self.assertEqual(self.remote.stat().st_size, 1024)


class ScriptTests(unittest.TestCase):
    """The scripts are plain POSIX shell, so they are also checked with the host sh."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)

    def sh(self, script, data=b""):
        return subprocess.run(["sh", "-c", script], input=data, capture_output=True)

    def test_append_quoting(self):
        p = self.root / "test ' $ ; name"
        data = bytes(range(256)) * 3
        for offset in (0, len(data)):
            r = self.sh(append_script(str(p), offset), data)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(int(r.stdout), offset + len(data))
        self.assertEqual(p.read_bytes(), data * 2)
        r = self.sh(append_script(str(p), 1), b"bad")
        self.assertEqual(r.returncode, 84)
        self.assertEqual(p.read_bytes(), data * 2)

    def test_append_symlink_refusal(self):
        target = self.root / "target"
        target.write_bytes(b"keep")
        p = self.root / "link"
        p.symlink_to(target)
        r = self.sh(append_script(str(p), 4), b"bad")
        self.assertEqual(r.returncode, 81)
        self.assertEqual(target.read_bytes(), b"keep")

    def test_finalise_publishes_with_date_and_never_overwrites(self):
        body = b"photo"
        sha = hashlib.sha256(body).hexdigest()
        final = self.root / "a b.jpg"
        temp = self.root / ".a.part"
        temp.write_bytes(body)
        r = self.sh(finalise_script(str(temp), str(final), 5, sha, 1500000000))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, b"DONE"), r.stderr)
        self.assertEqual(final.read_bytes(), body)
        self.assertEqual(int(final.stat().st_mtime), 1500000000)
        self.assertFalse(temp.exists())
        temp.write_bytes(body)
        final.write_bytes(b"other")
        r = self.sh(finalise_script(str(temp), str(final), 5, sha))
        self.assertEqual(r.returncode, 85)
        self.assertEqual(final.read_bytes(), b"other")
        self.assertTrue(temp.exists())

    def test_batches(self):
        records = {n: {"bytes": 10} for n in ("a/x", "b/x", "c/y", "d/z")}
        self.assertEqual(list(batches(list(records), records, max_files=3)), [["a/x"], ["b/x", "c/y", "d/z"]])
        self.assertEqual(
            list(batches(list(records), records, max_bytes=20)), [["a/x"], ["b/x", "c/y"], ["d/z"]]
        )

    def test_finalise_refuses_bad_hash(self):
        temp = self.root / ".t.part"
        temp.write_bytes(b"abc")
        r = self.sh(finalise_script(str(temp), str(self.root / "f"), 3, "0" * 64))
        self.assertEqual(r.returncode, 87)
        self.assertTrue(temp.exists())
        self.assertFalse((self.root / "f").exists())


if __name__ == "__main__":
    unittest.main()
