# SPDX-License-Identifier: GPL-3.0-or-later
"""Contacts, call history, calendars, text and picture messages copied between
fake phones through Android's `content` command (faked in tests/fakephone/content.py)
and TRANSLTR's message helper (faked in tests/fakephone/smshelper.py)."""

import base64
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import texts
from engine import USBADB
from fakephone import FakePhones, available
from personal import copy_personal, summary_line

NOTE = "Line one, with comma\nline two: colon 'quote' $HOME `x` \\ end"
PHOTO = os.urandom(70000)
ALL = ["contacts", "calls", "calendars", "messages"]


@unittest.skipUnless(available(), "needs mksh, toybox and unshare")
class Personal(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(t.name) / "config")})
        env.start()
        self.addCleanup(env.stop)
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
        # A received picture message in a group chat, with a caption and a photo.
        p(
            "S",
            "mms",
            [
                {
                    "msg_box": 1,
                    "date": 1700000500,
                    "thread_id": 7,
                    "read": 1,
                    "sub": "Gig pics",
                    "m_type": 132,
                    "m_id": "abc@mms",
                    "ct_t": "application/vnd.wap.multipart.related",
                }
            ],
        )
        p(
            "S",
            "mms/addr",
            [
                {"msg_id": 1, "address": "+447700900123", "type": 137, "charset": 106},
                {"msg_id": 1, "address": "+447700900999", "type": 151, "charset": 106},
                {"msg_id": 1, "address": "+447700900555", "type": 151, "charset": 106},
            ],
        )
        p(
            "S",
            "mms/part",
            [
                {"mid": 1, "seq": -1, "ct": "application/smil", "text": "<smil/>"},
                {"mid": 1, "seq": 0, "ct": "text/plain", "chset": 106, "text": "Kino, Moscow, 1988"},
                {
                    "mid": 1,
                    "seq": 0,
                    "ct": "image/jpeg",
                    "name": "gig.jpg",
                    "_data": "/data/parts/PART_3",
                    "_bin": base64.b64encode(PHOTO).decode(),
                },
            ],
        )
        p("S", "mms-sms/conversations", [{"recipient_ids": "1 2"}] * 7)
        p("S", "mms-sms/canonical-addresses", [{"address": "+447700900123"}, {"address": "+447700900555"}])
        tables = (
            "com.android.contacts/raw_contacts",
            "com.android.contacts/data",
            "call_log/calls",
            "com.android.calendar/events",
            "sms",
            "mms",
            "mms/part",
        )
        self.before = {t: self.phones.provider("S", t) for t in tables}

    def copy(self):
        return copy_personal(self.adb, "S", "F", ALL)

    def assertHelperGone(self):
        root = self.phones.base / "F/phone"
        self.assertEqual((root / "sms_role").read_text().strip(), "com.android.messaging")
        self.assertNotIn(texts.PACKAGE, (root / "packages").read_text())
        self.assertFalse(texts.pending_file("F").exists())
        self.assertFalse((self.phones.sdcard("F") / "Android/data" / texts.PACKAGE).exists())
        self.assertFalse((root / f"granted-{texts.PACKAGE}").exists())

    def test_everything_copied_exactly(self):
        results = self.copy()
        self.assertEqual(
            {k: r["copied"] for k, r in results.items()},
            {"contacts": 2, "calls": 2, "calendars": 2, "messages": 2},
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
        (mms,) = self.phones.provider("F", "mms")
        self.assertEqual((mms["sub"], mms["m_id"], mms["date"]), ("Gig pics", "abc@mms", 1700000500))
        self.assertEqual(mms["thread_id"], "+447700900123 +447700900555")  # the same group chat
        self.assertEqual(len(self.phones.provider("F", "mms/addr")), 3)
        parts = {p["ct"]: p for p in self.phones.provider("F", "mms/part")}
        self.assertEqual(parts["text/plain"]["text"], "Kino, Moscow, 1988")
        self.assertEqual(base64.b64decode(parts["image/jpeg"]["_bin"]), PHOTO)
        self.assertEqual(parts["image/jpeg"]["name"], "gig.jpg")
        self.assertHelperGone()
        # The old phone is only read.
        for table, rows in self.before.items():
            self.assertEqual(self.phones.provider("S", table), rows, table)
        log = [e[-1] if isinstance(e[-1], str) else str(e) for e in self.phones.log("S")]
        self.assertFalse([e for e in log if "content insert" in e or "install" in e or " role " in e])

    def test_usb_shell_never_writes_to_the_new_phone(self):
        # The Fairphone 6 refuses `content insert` from USB debugging, so it's never used.
        self.copy()
        self.assertFalse([e for e in self.phones.log("F") if "content insert" in str(e)])

    def test_running_again_adds_nothing(self):
        self.copy()
        again = self.copy()
        self.assertEqual(
            {k: (r["copied"], r["already"]) for k, r in again.items()},
            {"contacts": (0, 2), "calls": (0, 2), "calendars": (0, 2), "messages": (0, 2)},
        )
        self.assertEqual(len(self.phones.provider("F", "com.android.contacts/raw_contacts")), 2)
        self.assertEqual(len(self.phones.provider("F", "com.android.calendar/calendars")), 1)
        self.assertEqual(len(self.phones.provider("F", "mms")), 1)

    def test_phone_that_wont_switch_sms_app(self):
        (self.phones.base / "F/phone/role_blocked").write_text("")
        results = self.copy()
        self.assertEqual(results["messages"]["status"], "not copied")
        self.assertIn("wouldn't let", summary_line(results["messages"]))
        self.assertEqual(results["contacts"]["copied"], 2)  # the others still go across
        self.assertEqual(self.phones.provider("F", "sms"), [])
        self.assertHelperGone()

    def test_phone_that_misreports_the_default_sms_app(self):
        # What the Fairphone 6 on Android 16 did: the switch works, but asking
        # Android which app is the default gives the wrong answer. That must not matter.
        (self.phones.base / "F/phone/default_lies").write_text("")
        r = texts.copy_messages(self.adb, "S", "F")
        self.assertEqual((r["copied"], r["failed"]), (2, 0))
        self.assertHelperGone()

    def test_phone_that_ignores_the_helper(self):
        # The switch seems to work but Android still ignores the helper's writes:
        # stopped by the test message, before any real message is tried.
        real = texts.Helper.__enter__

        def enter(h):
            real(h)
            (self.phones.base / "F/phone/sms_role").write_text("com.android.messaging\n")
            return h

        with patch.object(texts.Helper, "__enter__", enter):
            results = self.copy()
        line = summary_line(results["messages"])
        self.assertEqual(results["messages"]["status"], "not copied")
        self.assertIn("only accepts them from the default SMS app", line)
        self.assertIn("Android says the default SMS app is", line)
        self.assertEqual(self.phones.provider("F", "sms"), [])
        # Contacts, calls and calendars each hand the helper one file; texts never got that far.
        self.assertEqual(len([e for e in self.phones.log("F") if "-e file" in str(e)]), 3)
        self.assertHelperGone()

    def test_messages_go_in_several_batches(self):
        with patch.object(texts, "BATCH_BYTES", 300):
            r = texts.copy_messages(self.adb, "S", "F")
        self.assertEqual((r["copied"], r["failed"]), (2, 0))
        self.assertEqual(len(self.phones.provider("F", "mms/part")), 3)
        self.assertHelperGone()

    def test_run_cut_short_is_tidied_up_next_time(self):
        # As if the cable came out with the helper still the SMS app.
        with patch.object(texts, "restore", lambda *a, **k: None):
            texts.copy_messages(self.adb, "S", "F")
        self.assertEqual((self.phones.base / "F/phone/sms_role").read_text().strip(), texts.PACKAGE)
        self.assertTrue(texts.recover(self.adb, "F"))
        self.assertHelperGone()
        self.assertFalse(texts.recover(self.adb, "F"))

    def test_messages_the_helper_rejects_are_counted(self):
        bad = [{"kind": "sms", "body": "no address"}, {"kind": "mms", "mms": {"msg_box": 1, "date": 5}}]
        with patch.object(texts, "read_sms", lambda adb, s: bad[:1]), patch.object(
            texts, "read_mms", lambda *a: (bad[1:], 0)
        ):
            r = texts.copy_messages(self.adb, "S", "F")
        self.assertEqual((r["copied"], r["failed"]), (0, 2))
        self.assertIn("could not be added", summary_line(dict(r, status="partly copied")))
        self.assertHelperGone()

    def test_real_helper_app_is_packaged(self):
        with zipfile.ZipFile(texts.HELPER) as z:
            self.assertEqual(z.read("package.txt").decode().strip(), texts.PACKAGE)
            self.assertIn("classes.dex", z.namelist())


if __name__ == "__main__":
    unittest.main()
