# SPDX-License-Identifier: GPL-3.0-or-later
import json, tempfile, unittest
from pathlib import Path
from structured import validate
from engine import MigrationError


class CompanionFormatTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p = Path(t.name) / "export.json"

    def check(self, kind, records, omitted=0):
        self.p.write_text(
            json.dumps({"format": "localmigration/1", "kind": kind, "records": records, "omitted": omitted})
        )
        return validate("companion_" + kind, self.p)

    def test_contacts(self):
        self.assertEqual(
            self.check(
                "contacts", [[[0, "Example", "", "", "", "", "", "", "", ""], [1, "123", "2", ""]]], 2
            )["omitted"],
            2,
        )

    def test_wrong_contact_type(self):
        with self.assertRaises(MigrationError):
            self.check("contacts", [[[3, "unsupported"]]])

    def test_event(self):
        self.assertEqual(self.check("calendar", [["test", "", "", 0, 86400000, "UTC", 1]])["records"], 1)

    def test_wrong_all_day(self):
        with self.assertRaises(MigrationError):
            self.check("calendar", [["test", "", "", 1, 86400000, "UTC", 1]])

    def test_negative_omitted(self):
        with self.assertRaises(MigrationError):
            self.check("calendar", [], -1)

    def test_calls(self):
        self.assertEqual(self.check("calls", [["123", 123456, 10, 1, 1]])["records"], 1)

    def test_unsupported_calls(self):
        for r in [["123", 123456, 10, 4, 1], ["123", 123456, -10, 1, 1], ["123", 123456, 10, 1, False]]:
            with self.assertRaises(MigrationError):
                self.check("calls", [r])
