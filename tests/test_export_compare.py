# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, json
from pathlib import Path
from export_compare import compare_exports
from engine import MigrationError


class ExportCompareTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.a = Path(t.name) / "a"
        self.b = Path(t.name) / "b"

    def check(self, kind, a, b):
        self.a.write_text(a)
        self.b.write_text(b)
        return compare_exports(kind, self.a, self.b)

    def test_vcard_fold_and_reorder(self):
        a = "BEGIN:VCARD\nVERSION:3.0\nFN:Example Person\nTEL:123\nEND:VCARD\n"
        b = "BEGIN:VCARD\nTEL:123\nVERSION:3.0\nFN:Example\n  Person\nEND:VCARD\n"
        r = self.check("contacts", a, b)
        self.assertEqual(r["matching"], 1)

    def test_duplicates(self):
        a = "BEGIN:VCARD\nVERSION:3.0\nFN:X\nEND:VCARD\n"
        r = self.check("contacts", a * 2, a)
        self.assertEqual((r["matching"], r["missing"], r["additional"]), (1, 1, 0))

    def test_calendar_alarm(self):
        a = "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\nSUMMARY:X\nBEGIN:VALARM\nTRIGGER:-PT10M\nEND:VALARM\nEND:VEVENT\nEND:VCALENDAR\n"
        r = self.check("calendar", a, a.replace("-PT10M", "-PT15M"))
        self.assertEqual((r["matching"], r["missing"], r["additional"]), (0, 1, 1))

    def test_calls(self):
        a = [{"number": "123", "type": 1, "date": 1000, "duration": 5, "_id": 1}]
        b = [dict(a[0], _id=2, date="1000")]
        self.assertEqual(self.check("calls", json.dumps(a), json.dumps(b))["matching"], 1)

    def test_invalid(self):
        with self.assertRaises(MigrationError):
            self.check("contacts", "BEGIN:VCARD\nFN:X\n", "BEGIN:VCARD\nEND:VCARD\n")

    def test_same(self):
        with self.assertRaises(MigrationError):
            compare_exports("contacts", self.a, self.a)
