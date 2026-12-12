# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, shutil
from pathlib import Path
from unittest.mock import patch
from engine import USBADB, Device, MigrationError, default_pair, execute, parse_devices, prepare


class Fake:
    def __init__(self, root):
        self.root = root
        self.writes = []
        self.calls = []
        self.available = 10 * 1024**3
        self.lost = False
        self.corrupt = False
        self.a = Device("S24", "ready", "Galaxy S24", "Samsung", "16", "USB", "Ready")
        self.b = Device("FP6", "ready", "Fairphone 6+", "Fairphone", "16", "USB", "Ready")
        for s in ("S24", "FP6"):
            (root / s / "sdcard/Download").mkdir(parents=True)
        (root / "S24/sdcard/Music").mkdir()
        (root / "S24/sdcard/Music/track with spaces.flac").write_bytes(b"music")
        (root / "FP6/sdcard/Download/keep.txt").write_text("keep")

    def discover(self):
        return [self.a, self.b] if not self.lost else [self.a]

    def require_pair(self, a, b):
        if a == b:
            raise MigrationError("same device")
        self.require(a)
        self.require(b)
        return tuple(next(d for d in self.discover() if d.serial == s) for s in (a, b))

    def require(self, s):
        if s not in [d.serial for d in self.discover() if d.ready]:
            raise MigrationError("disconnected")

    def path(self, s, p):
        return self.root / s / p.lstrip("/")

    def folder_size(self, s, f):
        return 4096 if self.path(s, "/sdcard/" + f).is_dir() else None

    def free(self, s):
        return self.available

    def raw(self, s, script, timeout=12):
        self.require(s)
        if "pipefail" in script and "echo OK" in script:
            return "OK"  # chunks.TOOLS probe
        raise AssertionError(script)

    def inventory(self, s):
        return ["org.example.app"]

    def shell(self, s, *args):
        self.writes.append((s, *args))
        self.path(s, args[-1]).mkdir(parents="-p" in args, exist_ok="-p" in args)

    def run(self, *args, serial=None, timeout=12):
        self.calls.append((serial, *args))
        self.require(serial)
        if args[0] == "pull":
            shutil.copytree(self.path(serial, args[-2]), args[-1])
            return ""
        if args[0] == "push":
            self.writes.append((serial, *args))
            d = self.path(serial, args[-1]) / Path(args[1]).name
            shutil.copytree(args[1], d)
            if self.corrupt:
                (d / "track with spaces.flac").write_bytes(b"bad")
            return ""
        raise AssertionError(args)


class EngineTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.adb = Fake(self.root)

    def plan(self):
        return prepare(self.adb, "S24", "FP6", ["Music", "DCIM"], self.root)

    def test_discovery_states(self):
        rows = parse_devices(
            "List of devices attached\nS24 device usb:1-1 model:Galaxy_S24\nFP6 unauthorized\nother offline\nX no permissions (user)\nemulator-5554 device\n192.168.1.1:5555 device\n",
            {"FP6"},
        )
        self.assertEqual(
            [d.state for d in rows],
            ["device", "unauthorized", "offline", "no permissions", "device", "device"],
        )
        self.assertEqual(rows[1].transport, "USB")
        self.assertNotEqual(rows[-1].transport, "USB")
        self.assertNotEqual(rows[-2].transport, "USB")

    def test_pair_autoselect(self):
        self.assertEqual(default_pair(self.adb.discover()), ("S24", "FP6"))

    def test_pair_no_guess(self):
        self.assertEqual(default_pair([self.adb.a, self.adb.a, self.adb.b]), ("", ""))

    def test_preflight_missing_and_no_write(self):
        p = self.plan()
        self.assertEqual(p.missing, ("DCIM",))
        self.assertEqual(p.folders, ("Music",))
        self.assertFalse(self.adb.writes)

    def test_same(self):
        with self.assertRaises(MigrationError):
            prepare(self.adb, "S24", "S24", ["Music"], self.root)
        self.assertFalse(self.adb.writes)

    def test_phone_space(self):
        self.adb.available = 1
        with self.assertRaisesRegex(MigrationError, "destination phone"):
            self.plan()
        self.assertFalse(self.adb.writes)

    def test_host_space(self):
        with patch("engine.shutil.disk_usage", return_value=shutil._ntuple_diskusage(1, 1, 0)):
            with self.assertRaisesRegex(MigrationError, "computer storage"):
                self.plan()

    def test_verified_transfer(self):
        r = execute(self.adb, self.plan())
        self.assertEqual(r["files"], 1)
        self.assertEqual(r["status"], "verified")
        self.assertEqual(
            (self.adb.path("FP6", r["destination"]) / "Music/track with spaces.flac").read_bytes(), b"music"
        )
        self.assertEqual((self.root / "FP6/sdcard/Download/keep.txt").read_text(), "keep")
        self.assertEqual((self.root / "S24/sdcard/Music/track with spaces.flac").read_bytes(), b"music")
        self.assertTrue(all(w[0] == "FP6" for w in self.adb.writes))

    def test_corruption(self):
        self.adb.corrupt = True
        with self.assertRaisesRegex(MigrationError, "Verification failed"):
            execute(self.adb, self.plan())
        self.assertTrue(list(self.root.glob("Android-migration-*/manifest.json")))

    def test_disconnect_before_copy(self):
        p = self.plan()
        self.adb.lost = True
        with self.assertRaises(MigrationError):
            execute(self.adb, p)
        self.assertFalse(self.adb.writes)

    def test_stop(self):
        with self.assertRaisesRegex(MigrationError, "Stopped"):
            execute(self.adb, self.plan(), stop=lambda: True)
        self.assertFalse(self.adb.writes)

    def test_probe_blocked_boot(self):
        adb = USBADB()
        adb.run = lambda *a, **kw: "S24 device usb:1-1 model:Galaxy_S24"
        adb.shell = lambda s, *a, **kw: {
            "ro.product.model": "Galaxy S24",
            "ro.product.manufacturer": "Samsung",
            "ro.build.version.release": "16",
            "sys.boot_completed": "0",
        }[a[-1]]
        self.assertEqual(adb.discover()[0].state, "booting")

    def test_probe_unauthorized(self):
        adb = USBADB()
        adb.run = lambda *a, **kw: "S24 unauthorized usb:1-1"
        adb.shell = lambda *a: self.fail("unauthorized device probed")
        self.assertEqual(adb.discover()[0].state, "unauthorized")


if __name__ == "__main__":
    unittest.main()
