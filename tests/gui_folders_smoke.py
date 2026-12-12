# SPDX-License-Identifier: GPL-3.0-or-later
"""Choosing what to move by browsing the phone's storage: folders and single files."""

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
        "Tax return 2025.pdf",
    ):
        (s / name).parent.mkdir(parents=True, exist_ok=True)
        (s / name).write_bytes(os.urandom(2000))
    vault = t / "vault"
    vault.mkdir()
    root = window()
    app = App(root, USBADB(str(phones.adb)))
    app.parent.set(str(vault))
    wait(lambda: len(app.labels) == 2 and "" in app.listings)
    pump(0.2)
    top = {r.path: (r.folder, r.check.get_active()) for r in rows(app.entry_list)}
    # The phone's real root through Android's /sdcard link: its folders and loose files,
    # nothing ticked to begin with, no Android/.
    assert top == {
        "DCIM": (True, False),
        "FLAC Collection": (True, False),
        "Music": (True, False),
        "Tax return 2025.pdf": (False, False),
    }, top
    assert not app.go.get_sensitive() or not app.chosen
    by = {r.path: r for r in rows(app.entry_list)}
    by["FLAC Collection"].check.set_active(True)
    by["Tax return 2025.pdf"].check.set_active(True)

    # Clicking a folder opens it; tick only Camera inside DCIM.
    app.activate_entry(app.entry_list, by["DCIM"])
    wait(lambda: app.browse_path == "DCIM" and "DCIM" in app.listings)
    pump(0.2)
    camera = next(r for r in rows(app.entry_list) if r.path == "DCIM/Camera")
    camera.check.set_active(True)
    assert sorted(app.chosen) == ["DCIM/Camera", "FLAC Collection", "Tax return 2025.pdf"]
    assert "Ticked:" in app.selected.get() and "about" in app.selected.get()

    # Inside a ticked folder, everything shows as included and can't be unticked separately.
    app.activate_entry(app.entry_list, camera)
    wait(lambda: app.browse_path == "DCIM/Camera" and "DCIM/Camera" in app.listings)
    pump(0.2)
    (inner,) = rows(app.entry_list)
    assert inner.check.get_active() and not inner.check.get_sensitive()
    app.up.emit("clicked")
    wait(lambda: app.browse_path == "DCIM")

    with patch("desktop.confirm", return_value=True):
        app.transfer()
        wait(lambda: not app.busy and not app.auto_start, 60)
    assert "Verified 3 files" in app.summary.get(), app.summary.get() + app.log_text()
    f = phones.sdcard("FP6A00000001")
    got = sorted(str(p.relative_to(f)) for p in f.rglob("*") if p.is_file())
    assert got == ["DCIM/Camera/a.jpg", "FLAC Collection/b.flac", "Tax return 2025.pdf"], got
    root.destroy()
    print(
        "GUI folders smoke passed: phone storage browsed from its root, folders and a single file chosen, music left alone."
    )
