# SPDX-License-Identifier: GPL-3.0-or-later
"""Contacts, call history, calendars and text messages copied between fake phones
through Android's `content` command (faked in tests/fakephone/content.py)."""

import tempfile
import unittest
from pathlib import Path

from engine import USBADB
from fakephone import FakePhones, available
from personal import copy_personal, summary_line

NOTE = "Line one, with comma\nline two: colon 'quote' $HOME `x` \\ end"


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class Personal(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.phones = FakePhones(Path(t.name))
        self.phones.add("S", "samsung", "SM-S921Q", "e1s")
        self.phones.add("F", "Fairphone", "Fairphone 6", "FP6")
        self.adb = USBADB(str(self.phones.adb))
        p = self.phones.provider
        p(
            "S",
            "com.android.contacts/raw_contacts",
            [{"account_name": "me@gmail.com"}, {"account_name": None}],
        )
        p(
            "S",
            "com.android.contacts/data",
            [
                {
                    "raw_contact_id": 1,
                    "mimetype": "vnd.android.cursor.item/name",
                    "data1": "Viktor Tsoi",
                    "data2": "Viktor",
                },
                {
                    "raw_contact_id": 1,
                    "mimetype": "vnd.android.cursor.item/phone_v2",
                    "data1": "+44 7700 900123",
                    "data2": 2,
                    "is_primary": 1,
                },
                {"raw_contact_id": 1, "mimetype": "vnd.android.cursor.item/note", "data1": NOTE},
                {"raw_contact_id": 1, "mimetype": "vnd.android.cursor.item/group_membership", "data1": "6"},
                {"raw_contact_id": 2, "mimetype": "vnd.android.cursor.item/name", "data1": "Мама"},
            ],
        )
        p(
            "S",
            "call_log/calls",
            [
                {"number": "+447700900123", "date": 1700000000000, "duration": 61, "type": 1},
                {"number": "", "date": 1700000100000, "duration": 0, "type": 3},
            ],
        )
        p(
            "S",
            "com.android.calendar/events",
            [
                {
                    "title": "Birthday",
                    "dtstart": 1700000000000,
                    "dtend": 1700086400000,
                    "allDay": 1,
                    "rrule": "FREQ=YEARLY",
                    "eventTimezone": "UTC",
                },
                {
                    "title": "Dentist, 3pm",
                    "dtstart": 1700010000000,
                    "dtend": 1700013600000,
                    "eventTimezone": "Europe/London",
                },
                {"title": "deleted one", "dtstart": 1, "dtend": 2, "deleted": 1},
            ],
        )
        p("S", "com.android.calendar/reminders", [{"event_id": 2, "minutes": 30, "method": 1}])
        p(
            "S",
            "sms",
            [
                {
                    "address": "+447700900123",
                    "date": 1700000000000,
                    "type": 1,
                    "read": 1,
                    "body": "Привет, how are you?\nok",
                }
            ],
        )
        self.before = {
            t: self.phones.provider("S", t)
            for t in (
                "com.android.contacts/raw_contacts",
                "com.android.contacts/data",
                "call_log/calls",
                "com.android.calendar/events",
                "sms",
            )
        }

    def copy(self):
        return copy_personal(self.adb, "S", "F", ["contacts", "calls", "calendars", "messages"])

    def test_everything_copied_exactly(self):
        results = self.copy()
        self.assertEqual(
            {k: r["copied"] for k, r in results.items()},
            {"contacts": 2, "calls": 2, "calendars": 2, "messages": 1},
        )
        data = self.phones.provider("F", "com.android.contacts/data")
        self.assertIn(NOTE, [d.get("data1") for d in data])  # commas, newlines, quotes, $, backslash
        self.assertIn("Мама", [d.get("data1") for d in data])
        self.assertNotIn("vnd.android.cursor.item/group_membership", [d["mimetype"] for d in data])
        events = {e["title"]: e for e in self.phones.provider("F", "com.android.calendar/events")}
        self.assertEqual(set(events), {"Birthday", "Dentist, 3pm"})  # deleted events stay behind
        self.assertEqual(events["Birthday"]["duration"], "P86400S")  # repeats use a duration
        (reminder,) = self.phones.provider("F", "com.android.calendar/reminders")
        self.assertEqual((reminder["event_id"], reminder["minutes"]), (events["Dentist, 3pm"]["_id"], 30))
        (sms,) = self.phones.provider("F", "sms")
        self.assertEqual(sms["body"], "Привет, how are you?\nok")
        # The old phone is only read.
        for table, rows in self.before.items():
            self.assertEqual(self.phones.provider("S", table), rows, table)
        self.assertFalse([e for e in self.phones.log("S") if "content insert" in e[-1]])

    def test_running_again_adds_nothing(self):
        self.copy()
        again = self.copy()
        self.assertEqual(
            {k: (r["copied"], r["already"]) for k, r in again.items()},
            {"contacts": (0, 2), "calls": (0, 2), "calendars": (0, 2), "messages": (0, 1)},
        )
        self.assertEqual(len(self.phones.provider("F", "com.android.contacts/raw_contacts")), 2)
        self.assertEqual(len(self.phones.provider("F", "com.android.calendar/calendars")), 1)

    def test_phone_that_only_lets_its_sms_app_write_messages(self):
        (self.phones.base / "F/phone/sms_blocked").write_text("")
        results = self.copy()
        self.assertEqual(results["messages"]["status"], "not copied")
        self.assertIn("SMS app", summary_line(results["messages"]))
        self.assertEqual(results["contacts"]["copied"], 2)  # the others still go across


if __name__ == "__main__":
    unittest.main()
