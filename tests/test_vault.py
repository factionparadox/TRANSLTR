# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, subprocess
from pathlib import Path
from unittest.mock import patch
from vault import Vault, VaultError, mount_entry


class VaultTests(unittest.TestCase):
    def test_mount_parser(self):
        self.assertEqual(
            mount_entry("/tmp/a b", "42 20 0:12 / /tmp/a\\040b rw - fuse.gocryptfs /secret rw"),
            ("42", "fuse.gocryptfs", "/secret"),
        )
        self.assertIsNone(mount_entry("/tmp/a", "42 20 0:12 / /tmp/a\\040b rw - fuse.gocryptfs /secret rw"))

    def test_secret_pipe(self):
        with patch("vault.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run:
            Vault("/tmp/test")._run(["gocryptfs", "-passfile", "/dev/stdin"], "a secret passphrase")
            self.assertEqual(run.call_args.kwargs["input"], b"a secret passphrase\n")
            self.assertNotIn("a secret passphrase", str(run.call_args.args))
            self.assertNotIn("env", run.call_args.kwargs)

    def test_failed_command(self):
        with patch("vault.subprocess.run", return_value=subprocess.CompletedProcess([], 12)):
            with self.assertRaises(VaultError):
                Vault("/tmp/test")._run(["gocryptfs"], "secret")

    def test_paths_and_mount_loss(self):
        with tempfile.TemporaryDirectory() as t:
            v = Vault(Path(t) / "cipher")
            v.mount = Path(t) / "mount"
            v.mount.mkdir()
            v.data = v.mount / "migration-data"
            v.data.mkdir()
            v.entry = ("42", "fuse.gocryptfs", "/cipher")
            f = v.data / "file"
            f.touch()
            outside = Path(t) / "outside"
            outside.touch()
            (v.data / "link").symlink_to(outside)
            with patch("vault.mount_entry", return_value=v.entry):
                self.assertEqual(v.guard(f), str(f))
                for p in (outside, v.data / "link", v.mount):
                    with self.assertRaises(VaultError):
                        v.guard(p)
            with patch("vault.mount_entry", return_value=None):
                with self.assertRaises(VaultError):
                    v.guard(f)

    def test_no_recursive_cleanup(self):
        with tempfile.TemporaryDirectory() as t:
            v = Vault(Path(t) / "cipher")
            v.runtime = Path(t) / "runtime"
            v.runtime.mkdir()
            v.mount = v.runtime / "view"
            v.mount.mkdir()
            f = v.mount / "unexpected"
            f.touch()
            with patch("vault.mount_entry", return_value=None):
                with self.assertRaises(VaultError):
                    v.close()
            self.assertTrue(f.exists())

    def test_wrong_mount_not_unmounted(self):
        v = Vault("/tmp/test")
        v.mount = Path("/tmp/view")
        v.entry = ("42", "fuse.gocryptfs", "/cipher")
        with patch("vault.mount_entry", return_value=("43", "ext4", "other")), patch.object(v, "_run") as run:
            with self.assertRaises(VaultError):
                v.close()
            run.assert_not_called()

    def test_missing_fuse_fails_closed(self):
        v = Vault("/tmp/no-vault-created")
        with patch("vault.os.geteuid", return_value=1000), patch("vault.shutil.which", return_value=None):
            with self.assertRaisesRegex(VaultError, "No plaintext fallback"):
                v.open("long passphrase", True)
            self.assertIsNone(v.mount)
