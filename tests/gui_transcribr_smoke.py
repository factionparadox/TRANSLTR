# SPDX-License-Identifier: GPL-3.0-or-later
"""The TRANSCRIBR window, opened from TRANSLTR: back a phone up to a file with a new
password, check the file, then restore it onto another phone."""

from gtkhelp import pump, wait, window  # also sets up GTK for testing
import os, tempfile
from pathlib import Path
from unittest.mock import patch
import archive, desktop
from desktop import App
from engine import USBADB
from fakephone import FakePhones, available

if not available():
    print("SKIPPED: needs mksh, toybox and unshare")
    raise SystemExit(0)

archive.SCRYPT = {"n": 2**10, "r": 8, "p": 1}  # quick password stretching for the test

with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    phones = FakePhones(t / "phones")
    phones.add("OLD", "Fairphone", "Fairphone 6", "FP6")
    phones.add("NEW", "samsung", "SM-S921Q", "e1s")
    s = phones.sdcard("OLD")
    (s / "DCIM").mkdir()
    photo = os.urandom(40_000)
    (s / "DCIM/a.jpg").write_bytes(photo)
    (s / "notes.txt").write_bytes(b"a file at the top of storage")
    phones.provider("OLD", "sms", [{"address": "123", "date": 1700000000000, "type": 1, "body": "hi"}])
    phones.add_app("OLD", "org.example.notes", ["base.apk"])
    vault = t / "vault"
    vault.mkdir()

    app = App(window(), USBADB(str(phones.adb)))
    app.parent.set(str(vault))
    wait(lambda: len(app.labels) == 2)
    app.backups.emit("clicked")
    w = app.transcribr
    assert w is not None and len(w.serials) == 2
    target = t / "backups" / "mine"  # no ending given: .transcribr is added
    w.file.set_text(str(target))
    w.phone.set_selected(w.serials.index("OLD"))

    # A new file asks for the password twice; two different answers create nothing.
    answers = iter(["one", "two"])
    told = []
    with patch.object(desktop, "ask_secret", lambda *a: next(answers)), patch.object(
        desktop, "error", lambda p, t_, m: told.append(m)
    ):
        w.backup()
    assert "different" in told[0] and not w.busy and not target.with_name("mine.transcribr").exists()

    with patch.object(desktop, "ask_secret", lambda *a: "pass phrase"):
        w.backup()
        assert w.busy and app.transcribr_busy and not app.ready_for(None)  # TRANSLTR waits its turn
        wait(lambda: not w.busy, 120)
    file = target.with_name("mine.transcribr")
    assert file.exists(), w.log_text()
    assert "Backed up Fairphone Fairphone 6: 2 files" in w.summary_text, w.summary_text
    assert "1 texts & picture messages" in w.summary_text and "1 apps" in w.summary_text, w.summary_text
    assert not app.transcribr_busy
    assert not [p for p in (vault / "TRANSCRIBR-work").rglob("*") if p.is_file() and p.name != ".source.lock"]

    # The password is remembered while the window is open: checking asks for nothing.
    w.verify()
    wait(lambda: not w.busy, 60)
    assert "intact" in w.summary_text, w.summary_text

    # Restore onto the other phone, after a y/n confirmation.
    w.phone.set_selected(w.serials.index("NEW"))
    asked = []
    with patch.object(desktop, "confirm", lambda p, title, text: asked.append(text) or True):
        w.restore()
        wait(lambda: not w.busy, 120)
    assert "onto Samsung SM-S921Q [NEW]" in asked[0] and "only adds" in asked[0], asked
    assert "Restored." in w.summary_text and "Files: 2 checked" in w.summary_text, (
        w.summary_text + w.log_text()
    )
    n = phones.sdcard("NEW")
    assert (n / "DCIM/a.jpg").read_bytes() == photo and (n / "notes.txt").exists()
    assert phones.provider("NEW", "sms")[0]["body"] == "hi"
    assert "org.example.notes" in phones.get("NEW")["packages"]

    # A wrong password is reported and asked for again next time.
    w.password = None
    told = []
    with patch.object(desktop, "ask_secret", lambda *a: "wrong"), patch.object(
        desktop, "error", lambda p, t_, m: told.append(m)
    ):
        w.restore()
    assert "password doesn't open" in told[0] and w.password is None, told
    assert w.on_close() is False and app.transcribr is None
    pump(0.1)
    print("GUI TRANSCRIBR smoke passed: back up to one file, check it, restore onto another phone.")
