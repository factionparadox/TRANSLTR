# SPDX-License-Identifier: GPL-3.0-or-later
"""One Transfer moves everything, Smart Switch style: files, contacts, call history,
calendars, text messages and apps. Also: From and To can never be the same phone."""

from gtkhelp import pump, wait, window  # also sets up GTK for testing
import os, tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from engine import USBADB
from fakephone import FakePhones, available

if not available():
    print("SKIPPED: needs mksh, toybox and unshare")
    raise SystemExit(0)

with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    phones = FakePhones(t / "phones")
    phones.add("RFCX30P47VP", "samsung", "SM-S921Q", "e1s")
    phones.add("1c1fd205", "Fairphone", "Fairphone 6", "FP6")
    S, F = "RFCX30P47VP", "1c1fd205"
    s = phones.sdcard(S)
    (s / "DCIM/Camera").mkdir(parents=True)
    (s / "DCIM/Camera/a.jpg").write_bytes(os.urandom(5000))
    phones.provider(S, "com.android.contacts/raw_contacts", [{"account_name": None}])
    phones.provider(
        S,
        "com.android.contacts/data",
        [{"raw_contact_id": 1, "mimetype": "vnd.android.cursor.item/name", "data1": "Viktor Tsoi"}],
    )
    phones.provider(S, "call_log/calls", [{"number": "123", "date": 1700000000000, "duration": 5, "type": 2}])
    phones.provider(
        S,
        "com.android.calendar/events",
        [{"title": "Gig", "dtstart": 1700000000000, "dtend": 1700003600000, "eventTimezone": "UTC"}],
    )
    phones.provider(S, "sms", [{"address": "123", "date": 1700000000000, "type": 1, "body": "hi"}])
    phones.add_app(S, "org.example.notes", ["base.apk"])
    vault = t / "vault"
    vault.mkdir()

    root = window()
    app = App(root, USBADB(str(phones.adb)))
    app.parent.set(str(vault))
    wait(lambda: len(app.labels) == 2 and "" in app.listings)
    assert app.labels[app.source.get()] == S and app.labels[app.target.get()] == F

    # The bug from a real screenshot: the Fairphone vanishes from the list for a
    # moment, and To used to fall back to the Samsung. It must come back as the Fairphone.
    phones.set(F, connected=False)
    app.scan()
    wait(lambda: not app.scanning and len(app.labels) == 1)
    assert app.labels.get(app.target.get()) != S
    phones.set(F, connected=True, return_after=None)
    app.scan()
    wait(lambda: not app.scanning and len(app.labels) == 2)
    assert (app.labels[app.source.get()], app.labels[app.target.get()]) == (S, F), (
        app.source.get(),
        app.target.get(),
    )
    # Choosing the same phone in both boxes swaps them instead.
    app.target.set(app.source.get())
    app.remember_selection(app.dst)
    pump(0.1)
    assert app.labels[app.source.get()] != app.labels[app.target.get()]
    if app.labels[app.source.get()] != S:
        app.swap()
    pump(0.1)
    assert (app.labels[app.source.get()], app.labels[app.target.get()]) == (S, F)

    # Everything is ticked by default apart from the files, which you choose.
    assert all(c.get_active() for c in app.extras.values())
    app.choose(["DCIM"])
    # The S24 drops off USB (as on 12 Dec): From must not become the Fairphone and
    # the ticks must survive, so it carries on when the S24 is back.
    phones.set(S, connected=False)
    app.scan()
    wait(lambda: not app.scanning and len(app.labels) == 1)
    assert app.remembered_pair == (S, F), app.remembered_pair
    assert app.labels.get(app.source.get()) != F and app.labels.get(app.target.get()) == F
    assert set(app.chosen) == {"DCIM"}, app.chosen
    phones.set(S, connected=True, return_after=None)
    app.scan()
    wait(lambda: not app.scanning and len(app.labels) == 2)
    assert (app.labels[app.source.get()], app.labels[app.target.get()]) == (S, F)
    assert set(app.chosen) == {"DCIM"}, app.chosen
    with patch("desktop.confirm", return_value=True):
        app.transfer()
        wait(lambda: not app.busy and not app.auto_start, 120)
    summary = app.summary.get()
    for line in (
        "Verified 1 files",
        "Contacts: 1 copied",
        "Call history: 1 copied",
        "Calendars: 1 copied",
        "Texts & picture messages: 1 copied",
        "Apps: 1 installed",
    ):
        assert line in summary, summary + "\n" + app.log_text()
    assert (phones.sdcard(F) / "DCIM/Camera/a.jpg").exists()
    assert phones.provider(F, "com.android.contacts/data")[0]["data1"] == "Viktor Tsoi"
    assert "org.example.notes" in phones.get(F)["packages"]
    assert phones.provider(F, "sms")[0]["body"] == "hi"
    assert (phones.base / F / "phone/sms_role").read_text().strip() == "com.android.messaging"
    assert "transltr.sms" not in (phones.base / F / "phone/packages").read_text()
    # An unfinished transfer is offered by Transfer even when nothing is ticked any
    # more (once, a dropped S24 wiped the ticks, and Transfer then skipped the files).
    import json

    unfinished_dir = vault / "Android-migration-000000000000"
    unfinished_dir.mkdir()
    (unfinished_dir / "source-journal.json").write_text(json.dumps({"source": S, "status": "indexing"}))
    app.clear_chosen()
    continued = []
    with patch("desktop.confirm", return_value=True), patch.object(
        app, "continue_transfer", continued.append
    ):
        app.transfer()
    assert continued and continued[0]["backup"] == str(unfinished_dir), continued
    root.destroy()
    print(
        "GUI everything smoke passed: files, contacts, calls, calendar, messages and apps in one Transfer; To never becomes the Samsung."
    )
