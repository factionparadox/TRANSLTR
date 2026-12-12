# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing folders from the phone in the window: the list, the browser, and the transfer."""

from gtkhelp import pump, rows, wait, window  # also sets up GTK for testing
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
    phones.add("R5CX10ABCDE", "samsung", "SM-S921B", "e1s")
    phones.add("FP6A00000001", "Fairphone", "FP6", "FP6")
    s = phones.sdcard("R5CX10ABCDE")
    for name in (
        "DCIM/Camera/a.jpg",
        "DCIM/Screenshots/s.png",
        "FLAC Collection/b.flac",
        "Music/m.mp3",
        "Android/data/x",
    ):
        (s / name).parent.mkdir(parents=True, exist_ok=True)
        (s / name).write_bytes(os.urandom(2000))
    vault = t / "vault"
    vault.mkdir()
    root = window()
    app = App(root, USBADB(str(phones.adb)))
    app.parent.set(str(vault))
    wait(lambda: len(app.labels) == 2 and not app.sizes_unknown())
    listed = {r.folder: r.check.get_active() for r in rows(app.folder_list)}
    assert listed == {
        "DCIM": True,
        "FLAC Collection": False,
        "Music": True,
    }, listed  # no Android/, no standard
    # folders the phone doesn't have
    assert "about" in app.selected.get()
    app.vars["Music"].set_active(False)  # leave the music alone
    app.vars["FLAC Collection"].set_active(True)  # a folder outside the standard list

    # Browse into DCIM and take only Camera: DCIM as a whole is then unticked.
    app.browse_phone()
    wait(lambda: app.phone_browser is not None and app.phone_browser.state.get("ready"))
    app.phone_browser.go("DCIM")
    wait(lambda: app.phone_browser.state.get("path") == "DCIM" and app.phone_browser.state.get("ready"))
    camera = next(r for r in rows(app.phone_browser.list) if r.folder == "DCIM/Camera")
    camera.check.set_active(True)
    pump(0.2)
    assert not app.vars["DCIM"].get_active() and app.vars["DCIM/Camera"].get_active()
    app.phone_browser.window.close()
    pump(0.2)

    with patch("desktop.confirm", return_value=True):
        app.transfer()
        wait(lambda: not app.busy and not app.auto_start, 60)
    assert "Verified 2 files" in app.summary.get(), app.summary.get() + app.log_text()
    f = phones.sdcard("FP6A00000001")
    got = sorted(str(p.relative_to(f)) for p in f.rglob("*") if p.is_file())
    assert got == ["DCIM/Camera/a.jpg", "FLAC Collection/b.flac"], got
    root.destroy()
    print(
        "GUI folders smoke passed: phone's own folders listed with sizes, custom folder and one subfolder chosen, music left alone."
    )
