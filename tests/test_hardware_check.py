# SPDX-License-Identifier: GPL-3.0-or-later
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import hardware_check
from engine import USBADB, Device, MigrationError
from fakephone import FakePhones, available


class ProbeFake:
    def __init__(self, devices):
        self.devices = devices
        self.pair = None

    def discover(self):
        return self.devices

    def require_pair(self, s, t):
        self.pair = (s, t)

    def raw(self, serial, script, timeout=12):
        return "OK"


class HardwareTests(unittest.TestCase):
    def test_probe_selects_pair(self):
        a = ProbeFake(
            [
                Device("one", "ready", "S24", "Samsung", transport="USB"),
                Device("two", "ready", "FP6", "Fairphone", transport="USB"),
            ]
        )
        with redirect_stdout(io.StringIO()):
            self.assertEqual(hardware_check.probe(a), ("one", "two"))
        self.assertEqual(a.pair, ("one", "two"))

    def test_probe_refuses_ambiguous(self):
        a = ProbeFake([Device("one", "ready", "S24", "Samsung", transport="USB")])
        with redirect_stdout(io.StringIO()), self.assertRaises(MigrationError):
            hardware_check.probe(a)
        self.assertIsNone(a.pair)


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class RehearsalTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.phones = FakePhones(Path(t.name))
        self.phones.add("S", "samsung", "SM-S921B", "e1s")
        self.phones.add("F", "Fairphone", "FP6", "FP6")
        cam = self.phones.sdcard("S") / "DCIM/Camera"
        cam.mkdir(parents=True)
        (cam / "big.mp4").write_bytes(os.urandom(9 * 1024 * 1024))
        (cam / "small.jpg").write_bytes(os.urandom(5000))
        self.adb = USBADB(str(self.phones.adb))
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.phones.base / "config")})
        env.start()
        self.addCleanup(env.stop)

    def run_check(self, answer):
        out = io.StringIO()
        with (
            patch("sys.argv", ["hardware_check", "--exercise", "--adb", str(self.phones.adb)]),
            patch("sys.stdin", io.StringIO(answer)),
            redirect_stdout(out),
        ):
            code = hardware_check.main()
        return code, out.getvalue()

    def test_full_rehearsal(self):
        before = sorted((p, p.read_bytes()) for p in self.phones.sdcard("S").rglob("*") if p.is_file())
        code, out = self.run_check("yy")
        self.assertEqual(code, 0, out)
        self.assertIn("file dates can be restored", out)
        self.assertIn("PASS: the helper added a test message, deleted it", out)
        self.assertIn("PASS: com.android.messaging is the SMS app again", out)
        self.assertNotIn(
            "io.github.factionparadox.transltr.sms", (self.phones.base / "F/phone/packages").read_text()
        )
        self.assertNotIn("big.mp4", out)  # personal file names are never printed
        after = sorted((p, p.read_bytes()) for p in self.phones.sdcard("S").rglob("*") if p.is_file())
        self.assertEqual(before, after)
        made = list(self.phones.sdcard("F").glob("Download/TRANSLTR-hardware-test-*/" + hardware_check.NAME))
        self.assertEqual(len(made), 1)
        self.assertEqual(made[0].read_bytes(), hardware_check.FIXTURE)

    def test_declined_writes_nothing(self):
        code, out = self.run_check("n")
        self.assertEqual(code, 2)
        self.assertFalse(list(self.phones.sdcard("F").rglob("*")))


if __name__ == "__main__":
    unittest.main()
