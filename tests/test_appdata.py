# SPDX-License-Identifier: GPL-3.0-or-later
"""The built-in WebDAV server Seedvault backs up to, and the helpers that spare the
user typing anything on the phone. A real HTTP client talks to the real server."""

import base64
import http.client
import tempfile
import unittest
from pathlib import Path

import appdata
import webdav
from engine import MigrationError


class Dav(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name) / "served"
        self.server = webdav.Server(self.root, "me", "secret")
        self.addCleanup(self.server.stop)
        self.auth = {"Authorization": "Basic " + base64.b64encode(b"me:secret").decode()}

    def ask(self, method, path, body=None, headers=None, auth=True):
        c = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        c.request(method, path, body=body, headers={**(self.auth if auth else {}), **(headers or {})})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_a_backup_clients_conversation(self):
        self.assertEqual(self.ask("OPTIONS", "/")[0], 200)
        self.assertEqual(self.ask("MKCOL", "/.SeedVaultAndroidBackup")[0], 201)
        self.assertEqual(self.ask("MKCOL", "/.SeedVaultAndroidBackup")[0], 405)
        self.assertEqual(self.ask("MKCOL", "/a/b")[0], 409)
        blob = bytes(range(256)) * 5000
        self.assertEqual(self.ask("PUT", "/.SeedVaultAndroidBackup/blob.tmp", blob)[0], 201)
        self.assertEqual(
            self.ask(
                "MOVE",
                "/.SeedVaultAndroidBackup/blob.tmp",
                headers={
                    "Destination": f"http://127.0.0.1:{self.server.port}/.SeedVaultAndroidBackup/ab%20cd"
                },
            )[0],
            201,
        )
        self.assertEqual((self.root / ".SeedVaultAndroidBackup/ab cd").read_bytes(), blob)
        self.assertEqual(self.ask("GET", "/.SeedVaultAndroidBackup/ab%20cd"), (200, blob))
        self.assertEqual(self.ask("HEAD", "/.SeedVaultAndroidBackup/ab%20cd"), (200, b""))
        status, listing = self.ask("PROPFIND", "/.SeedVaultAndroidBackup/", headers={"Depth": "1"})
        self.assertEqual(status, 207)
        self.assertIn(b"<D:href>/.SeedVaultAndroidBackup/ab%20cd</D:href>", listing)
        self.assertIn(b"<D:getcontentlength>1280000</D:getcontentlength>", listing)
        self.assertIn(b"<D:collection/>", listing)
        self.assertEqual(self.ask("PROPFIND", "/nope")[0], 404)
        self.assertEqual(self.ask("PUT", "/.SeedVaultAndroidBackup/ab%20cd", b"new")[0], 204)
        self.assertEqual(self.ask("DELETE", "/.SeedVaultAndroidBackup")[0], 204)
        self.assertFalse((self.root / ".SeedVaultAndroidBackup").exists())
        self.assertGreaterEqual(self.server.writes, 4)

    def test_chunked_upload(self):
        c = http.client.HTTPConnection("127.0.0.1", self.server.port, timeout=10)
        c.request(
            "PUT",
            "/stream.bin",
            body=iter([b"abc", b"defgh", b"i" * 70000]),
            headers=self.auth,
            encode_chunked=True,
        )
        self.assertEqual(c.getresponse().status, 201)
        c.close()
        self.assertEqual((self.root / "stream.bin").read_bytes(), b"abcdefgh" + b"i" * 70000)

    def test_wrong_password_and_escaping_the_folder_are_refused(self):
        (self.root.parent / "outside.txt").write_text("private")
        self.assertEqual(self.ask("PROPFIND", "/", auth=False)[0], 401)
        self.assertEqual(self.ask("PUT", "/x", b"data", auth=False)[0], 401)
        self.assertFalse((self.root / "x").exists())
        bad = {"Authorization": "Basic " + base64.b64encode(b"me:guess").decode()}
        self.assertEqual(self.ask("GET", "/x", headers=bad, auth=False)[0], 401)
        self.assertEqual(self.ask("GET", "/../outside.txt")[0], 404)
        self.assertEqual(self.ask("PUT", "/%2e%2e/outside.txt", b"overwritten")[0], 403)
        self.assertEqual(self.ask("DELETE", "/")[0], 403)
        self.assertEqual((self.root.parent / "outside.txt").read_text(), "private")


class StubAdb:
    """Records what would be sent to the phone and answers with a canned screen."""

    def __init__(self, screen=""):
        self.sent, self.screen = [], screen

    def raw(self, serial, script, timeout=12):
        self.sent.append(script)
        return self.screen if "uiautomator" in script else ""

    def run(self, *args, serial=None, timeout=12):
        self.sent.append(" ".join(args))
        return ""


WORDS = "abandon ability able about above absent absorb abstract absurd abuse access accident"


class NoTyping(unittest.TestCase):
    def test_reads_the_12_words_off_the_screen(self):
        nodes = "".join(f'<node text="{i}" /><node text="{w}" />' for i, w in enumerate(WORDS.split(), 1))
        screen = (
            f'<hierarchy><node text="Your recovery code" />{nodes}<node text="Confirm code" /></hierarchy>'
        )
        self.assertEqual(appdata.read_words(StubAdb(screen), "F"), WORDS)
        self.assertIsNone(appdata.read_words(StubAdb('<node text="Settings" /><node text="backup" />'), "F"))

    def test_types_for_the_user(self):
        adb = StubAdb()
        appdata.type_text(adb, "F", "http://127.0.0.1:4000/")
        appdata.type_text(adb, "F", "it's a $HOME `pw`")
        self.assertEqual(adb.sent[0], "input text http://127.0.0.1:4000/")
        self.assertIn("%s", adb.sent[1])
        self.assertTrue(adb.sent[1].startswith("input text '"))  # quoted, so the phone's shell runs nothing
        with self.assertRaises(MigrationError):
            appdata.type_text(adb, "F", "naïve")
        adb = StubAdb()
        appdata.type_words(adb, "F", WORDS)
        self.assertEqual(len([s for s in adb.sent if s.startswith("input text")]), 12)
        self.assertEqual(len([s for s in adb.sent if s == "input keyevent 61"]), 11)
        with self.assertRaises(MigrationError):
            appdata.type_words(adb, "F", "only three words")

    def test_session_forwards_the_phone_to_the_server_and_tidies_up(self):
        with tempfile.TemporaryDirectory() as t:
            adb = StubAdb()
            s = appdata.Session(adb, "1c1fd205", t)
            self.assertEqual(adb.sent, [f"reverse tcp:{s.port} tcp:{s.port}"])
            self.assertTrue(s.url.startswith("http://127.0.0.1:") and len(s.password) >= 12)
            c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=5)
            c.request("OPTIONS", "/")
            self.assertEqual(c.getresponse().status, 200)
            c.close()
            s.stop()
            self.assertEqual(adb.sent[-1], f"reverse --remove tcp:{s.port}")
            self.assertTrue((Path(t) / "seedvault-1c1fd205").is_dir())


if __name__ == "__main__":
    unittest.main()
