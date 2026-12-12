# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, zipfile, json
from pathlib import Path
from message_archive import inspect_messages, compare_messages
from engine import MigrationError
from structured import validate, transfer_export, BASE
from test_structured import ExportFake

SMS = {"type": "1", "date": "1700000000000", "address": "+440000000000", "body": "Synthetic test only"}
MMS = {
    "msg_box": "1",
    "date": "1700000000",
    "sub": "Test",
    "__sender_address": {"type": "137", "address": "sender"},
    "__recipient_addresses": [{"type": "151", "address": "recipient"}],
    "__parts": [
        {"ct": "text/plain", "text": "Test text"},
        {"ct": "image/png", "_data": "/old/path/image.png"},
    ],
}


class TestMessageArchive(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def make(self, name, records, files=None):
        p = self.root / name
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("messages.ndjson", "".join(json.dumps(r) + "\n" for r in records))
            for n, data in (files or {}).items():
                z.writestr(n, data)
        return p

    def test_native_archive(self):
        p = self.make("a.zip", [SMS, MMS], {"data/image.png": b"\x00\xffimage"})
        r = validate("companion_messages", p)
        self.assertEqual((r["sms"], r["mms"], r["attachments"]), (1, 1, 1))

    def test_missing_attachment(self):
        p = self.make("a.zip", [MMS])
        for key in ("messages", "companion_messages"):
            with self.assertRaisesRegex(MigrationError, "attachment missing"):
                validate(key, p)

    def test_unsafe_archive(self):
        p = self.make("a.zip", [SMS], {"data/../bad": b"bad"})
        with self.assertRaisesRegex(MigrationError, "unexpected ZIP"):
            inspect_messages(p)

    def test_unreferenced_strict(self):
        p = self.make("a.zip", [SMS], {"data/extra": b"x"})
        with self.assertRaisesRegex(MigrationError, "unreferenced"):
            inspect_messages(p, True)
        self.assertEqual(inspect_messages(p)[0]["unreferenced_attachments"], 1)

    def test_missing_metadata(self):
        p = self.make("a.zip", [{"type": 1}])
        self.assertEqual(inspect_messages(p)[0]["uncomparable_records"], 1)
        with self.assertRaises(MigrationError):
            inspect_messages(p, True)

    def test_comparison_preserves_multiplicity(self):
        a = self.make("a.zip", [SMS, SMS, MMS], {"data/image.png": b"a"})
        b = self.make("b.zip", [SMS, MMS], {"data/image.png": b"b"})
        r = compare_messages(a, b)
        self.assertEqual((r["matching"], r["missing"], r["additional"]), (1, 2, 1))

    def test_different_provider_id_attachment_name(self):
        a = self.make("a.zip", [MMS], {"data/image.png": b"a"})
        m = json.loads(json.dumps(MMS))
        m["_id"] = "42"
        m["__parts"][1]["_data"] = "/new/location/x.bin"
        b = self.make("b.zip", [m], {"data/x.bin": b"a"})
        self.assertEqual(compare_messages(a, b)["matching"], 1)

    def test_corrupt_binary(self):
        p = self.make("a.zip", [MMS], {"data/image.png": b"unique raw attachment"})
        data = p.read_bytes()
        self.assertIn(b"unique raw attachment", data)
        p.write_bytes(data.replace(b"unique raw attachment", b"Xnique raw attachment"))
        with self.assertRaises(MigrationError):
            inspect_messages(p, True)

    def test_native_handoff(self):
        p = self.make("a.zip", [SMS, MMS], {"data/image.png": b"a"})
        adb = ExportFake(self.root)
        src = adb.path("S24", BASE + "native.zip")
        src.write_bytes(p.read_bytes())
        r = transfer_export(adb, "S24", "FP6", "companion_messages", "native.zip", self.root)
        self.assertEqual(r["status"], "file verified; import pending")
        self.assertEqual(r["validation"]["attachments"], 1)
        self.assertTrue(all(x[0] == "FP6" for x in adb.writes))
        self.assertEqual(src.read_bytes(), p.read_bytes())
