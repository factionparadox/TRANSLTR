# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest
from pathlib import Path
from test_engine import Fake
from engine import execute, prepare, MigrationError
from extensions import transfer_apps, recover


class AppFake(Fake):
    def __init__(self, root):
        super().__init__(root)
        self.pkgs = {"S24": {"org.example.app", "org.example.old"}, "FP6": {"org.example.old"}}
        self.installs = []
        self.fail = False

    def shell(self, s, *args):
        if args[:3] == ("pm", "list", "packages"):
            return "\n".join("package:" + p for p in sorted(self.pkgs[s]))
        if args[:2] == ("pm", "path"):
            return "package:/data/app/example/base.apk\npackage:/data/app/example/split_config.arm64_v8a.apk"
        return super().shell(s, *args)

    def run(self, *args, serial=None, timeout=12):
        if args[0] == "pull" and args[1].startswith("/data/app/"):
            self.require(serial)
            Path(args[-1]).write_bytes(args[1].encode())
            return ""
        if args[0] in ("install", "install-multiple"):
            self.require(serial)
            self.installs.append((serial, args))
            if self.fail:
                raise MigrationError("incompatible APK")
            self.pkgs[serial].add("org.example.app")
            return "Success"
        return super().run(*args, serial=serial, timeout=timeout)


class ExtensionsTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.adb = AppFake(self.root)

    def test_apk_install_and_skip(self):
        p = []
        r = transfer_apps(
            self.adb,
            "S24",
            "FP6",
            ["org.example.app", "org.example.old"],
            self.root,
            progress=lambda n, t: p.append((n, t)),
        )
        self.assertEqual(r["results"]["org.example.app"]["status"], "installed")
        self.assertEqual(r["results"]["org.example.old"]["status"], "skipped")
        self.assertEqual(len(self.adb.installs), 1)
        serial, args = self.adb.installs[0]
        self.assertEqual(serial, "FP6")
        self.assertEqual(args[:4], ("install-multiple", "-R", "--user", "0"))
        self.assertEqual(len(args), 6)
        self.assertEqual(p[-1], (2, 2))

    def test_failed_app(self):
        self.adb.fail = True
        r = transfer_apps(self.adb, "S24", "FP6", ["org.example.app"], self.root)
        self.assertEqual(r["results"]["org.example.app"]["status"], "failed")
        self.assertNotIn("org.example.app", self.adb.pkgs["FP6"])

    def test_cancelled_apps(self):
        r = transfer_apps(self.adb, "S24", "FP6", ["org.example.app"], self.root, stop=lambda: True)
        self.assertEqual(r["results"]["org.example.app"]["status"], "not attempted")
        self.assertFalse(self.adb.installs)

    def test_unlisted_app(self):
        with self.assertRaises(MigrationError):
            transfer_apps(self.adb, "S24", "FP6", ["com.unknown.app"], self.root)
        self.assertFalse(self.adb.installs)

    def test_recover_after_failure(self):
        self.adb.corrupt = True
        with self.assertRaises(MigrationError):
            execute(self.adb, prepare(self.adb, "S24", "FP6", ["Music"], self.root))
        root = next(self.root.glob("Android-migration-*"))
        self.adb.corrupt = False
        p = []
        r = recover(self.adb, "FP6", root, progress=lambda n, t: p.append((n, t)))
        self.assertEqual(r["status"], "verified")
        self.assertEqual(p[-1], (10, 10))
        self.assertEqual(len(list(self.adb.path("FP6", "/sdcard/Download").glob("Migration-*"))), 2)

    def test_recover_rejects_corruption(self):
        r = execute(self.adb, prepare(self.adb, "S24", "FP6", ["Music"], self.root))
        root = Path(r["backup"])
        (root / "files/Music/track with spaces.flac").write_bytes(b"altered")
        before = len(self.adb.writes)
        with self.assertRaisesRegex(MigrationError, "integrity"):
            recover(self.adb, "FP6", root)
        self.assertEqual(len(self.adb.writes), before)

    def test_recover_rejects_source(self):
        r = execute(self.adb, prepare(self.adb, "S24", "FP6", ["Music"], self.root))
        before = len(self.adb.writes)
        with self.assertRaisesRegex(MigrationError, "original source"):
            recover(self.adb, "S24", r["backup"])
        self.assertEqual(len(self.adb.writes), before)

    def test_progress_finishes(self):
        p = []
        execute(
            self.adb,
            prepare(self.adb, "S24", "FP6", ["Music"], self.root),
            progress=lambda n, t: p.append((n, t)),
        )
        self.assertEqual(p[-1], (15, 15))


if __name__ == "__main__":
    unittest.main()
