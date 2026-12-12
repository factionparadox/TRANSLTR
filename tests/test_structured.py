# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, shutil, zipfile
from pathlib import Path
from engine import MigrationError
from structured import BASE, filename, list_exports, transfer_export, validate
from test_engine import Fake


class ExportFake(Fake):
    def shell(self, s, *args, **kwargs):
        if args[0] == "find":
            return "\n".join(BASE + p.name for p in self.path(s, BASE).iterdir() if p.is_file())
        if args[0] == "stat":
            return str(self.path(s, args[-1]).stat().st_size)
        return super().shell(s, *args)

    def run(self, *args, serial=None, timeout=12):
        self.require(serial)
        if args[0] == "pull":
            shutil.copyfile(self.path(serial, args[1]), args[2])
            return ""
        if args[0] == "push":
            self.writes.append((serial, *args))
            p = self.path(serial, args[2])
            shutil.copyfile(args[1], p)
            if self.corrupt:
                p.write_bytes(b"bad")
            return ""
        raise AssertionError(args)


class TestStructured(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.adb = ExportFake(self.root)
        self.file = self.adb.path("S24", BASE + "contacts.vcf")
        self.file.write_bytes(b"BEGIN:VCARD\nFN:Example\nEND:VCARD\n")

    def transfer(self):
        return transfer_export(self.adb, "S24", "FP6", "contacts", "contacts.vcf", self.root)

    def test_list(self):
        self.adb.path("S24", BASE + "other.zip").write_bytes(b"x")
        self.assertEqual(list_exports(self.adb, "S24", "contacts"), ["contacts.vcf"])

    def test_transfer(self):
        r = self.transfer()
        self.assertEqual(r["status"], "file verified; import pending")
        self.assertEqual(self.adb.path("FP6", r["destination"]).read_bytes(), self.file.read_bytes())
        self.assertTrue(all(x[0] == "FP6" for x in self.adb.writes))
        self.assertEqual(r["validation"]["records"], 1)

    def test_same(self):
        with self.assertRaises(MigrationError):
            transfer_export(self.adb, "S24", "S24", "contacts", "contacts.vcf", self.root)

    def test_invalid(self):
        self.file.write_text("not a vcard")
        with self.assertRaisesRegex(MigrationError, "balanced"):
            self.transfer()
        self.assertFalse(self.adb.writes)

    def test_corrupt(self):
        self.adb.corrupt = True
        with self.assertRaisesRegex(MigrationError, "mismatch"):
            self.transfer()
        self.assertTrue(list(self.root.glob("Android-export-*/manifest.json")))

    def test_filename(self):
        for x in ["../bad.vcf", "foo/bar", "/etc/passwd", ".hidden", "x\ny", "a\\b"]:
            with self.assertRaises(MigrationError):
                filename(x)

    def test_space(self):
        self.adb.available = 1
        with self.assertRaisesRegex(MigrationError, "Insufficient"):
            self.transfer()
        self.assertFalse(self.adb.writes)

    def test_messages(self):
        p = self.root / "sms.zip"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("messages.ndjson", '{"type":1}\n{"type":2}\n')
            z.writestr("data/photo.jpg", b"123")
        self.assertEqual(validate("messages", p)["records"], 2)

    def test_invalid_zip(self):
        p = self.root / "sms.zip"
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("other", "x")
        with self.assertRaises(MigrationError):
            validate("messages", p)

    def test_calendar_calls(self):
        p = self.root / "calendar.ics"
        p.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n")
        self.assertEqual(validate("calendar", p)["records"], 1)
        p = self.root / "calls.json"
        p.write_text('[{"number":"123"}]')
        self.assertEqual(validate("calls", p)["records"], 1)

    def test_cancellation(self):
        with self.assertRaisesRegex(MigrationError, "Stopped"):
            transfer_export(self.adb, "S24", "FP6", "contacts", "contacts.vcf", self.root, stop=lambda: True)
        self.assertFalse(self.adb.writes)
