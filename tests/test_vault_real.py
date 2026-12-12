# SPDX-License-Identifier: GPL-3.0-or-later
"""The encrypted vault with the real gocryptfs and FUSE, where available."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path

from unittest.mock import patch

from engine import USBADB
from fakephone import FakePhones, available
from resume import resume_restore
from source_backup import source_backup
from vault import Vault, VaultError, mount_entry

usable = bool(
    shutil.which("gocryptfs")
    and (shutil.which("fusermount3") or shutil.which("fusermount"))
    and os.path.exists("/dev/fuse")
    and os.access("/dev/fuse", os.R_OK | os.W_OK)
)
PASS = "correct horse battery staple"


@unittest.skipUnless(usable, "needs gocryptfs and FUSE")
class RealVault(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.cipher = Path(t.name) / "cipher"

    def open(self, create=False, password=PASS):
        v = Vault(self.cipher)
        # The vault refuses to run as root by design; CI containers often are root.
        with patch("vault.os.geteuid", return_value=1000):
            v.open(password, create)
        return v

    @unittest.skipUnless(available(), "needs mksh, toybox and unshare")
    def test_migration_into_vault(self):
        phones = FakePhones(self.cipher.parent / "phones")
        phones.add("S", "samsung", "SM-S921B", "e1s")
        phones.add("F", "Fairphone", "FP6", "FP6")
        cam = phones.sdcard("S") / "DCIM/Camera"
        cam.mkdir(parents=True)
        (cam / "a.jpg").write_bytes(os.urandom(5 * 1024 * 1024))
        (cam / "b.jpg").write_bytes(os.urandom(1000))
        v = self.open(create=True)
        self.addCleanup(lambda: v.mount and v.close())
        adb = USBADB(str(phones.adb))
        backup = source_backup(adb, "S", v.guard(v.data), ["DCIM"])
        resume_restore(adb, "F", v.guard(backup["backup"]))
        got = next(phones.sdcard("F").glob("DCIM/Migration-*/Camera/a.jpg"))
        self.assertEqual(got.read_bytes(), (cam / "a.jpg").read_bytes())
        v.close()

    def test_create_write_close_reopen(self):
        v = self.open(create=True)
        self.addCleanup(lambda: v.mount and v.close())
        secret = v.data / "Android-migration-x/files/DCIM/photo.jpg"
        secret.parent.mkdir(parents=True)
        secret.write_bytes(b"private photo bytes")
        self.assertEqual(v.guard(secret), str(secret))
        mount = v.mount
        v.close()
        self.assertIsNone(mount_entry(mount))
        # Only ciphertext remains: no plaintext names or contents on disk.
        for p in self.cipher.rglob("*"):
            self.assertNotIn("photo", p.name)
            self.assertNotIn("Android", p.name)
            if p.is_file():
                self.assertNotIn(b"private photo bytes", p.read_bytes())
        v2 = self.open()
        self.addCleanup(lambda: v2.mount and v2.close())
        self.assertEqual(
            (v2.data / "Android-migration-x/files/DCIM/photo.jpg").read_bytes(), b"private photo bytes"
        )
        v2.close()

    def test_wrong_passphrase(self):
        v = self.open(create=True)
        v.close()
        with self.assertRaises(VaultError):
            self.open(password="wrong passphrase entirely")

    def test_guard_refuses_outside_paths(self):
        v = self.open(create=True)
        self.addCleanup(lambda: v.mount and v.close())
        with self.assertRaises(VaultError):
            v.guard(tempfile.gettempdir())
        v.close()


if __name__ == "__main__":
    unittest.main()


try:
    import gtkhelp  # GTK settings for tests (no GPU, X11)
    import desktop

    assert gtkhelp.CONTEXT
except (ImportError, ValueError):  # no GTK 4 for this Python
    desktop = None


@unittest.skipUnless(usable and desktop, "needs gocryptfs, FUSE and GTK 4")
class StartUp(unittest.TestCase):
    """First run creates the vault and remembers where; later runs only ask for the passphrase."""

    def test_create_then_unlock(self):
        with tempfile.TemporaryDirectory() as t:
            home = Path(t)
            env = {"XDG_CONFIG_HOME": str(home / ".config")}
            with (
                patch.dict(os.environ, env),
                patch("desktop.Path.home", return_value=home),
                patch("vault.os.geteuid", return_value=1000),
                patch("desktop.choose3", return_value=True),
                patch("desktop.confirm", return_value=True),
                patch("desktop.ask_secret", return_value=PASS) as ask,
            ):
                v = desktop.open_vault(None)
                self.assertEqual(v.cipher, (home / "TRANSLTR-vault").resolve())
                self.assertEqual(ask.call_count, 2)  # passphrase and confirmation
                v.close()
            with (
                patch.dict(os.environ, env),
                patch("vault.os.geteuid", return_value=1000),
                patch("desktop.choose3") as choose,
                patch("desktop.ask_secret", side_effect=["wrong passphrase", PASS]) as ask,
                patch("desktop.error") as error,
            ):
                v = desktop.open_vault(None)
                choose.assert_not_called()  # remembered: no create/open question
                self.assertEqual(ask.call_count, 2)  # a wrong passphrase can be retried
                error.assert_called_once()
                v.close()
