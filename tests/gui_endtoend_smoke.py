# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing

"""The real GUI and ADB wrapper against fake phones running Android's shell.

Needs a display (or xvfb-run) and the tools listed in tests/fakephone.
"""

import hashlib
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App, CHECKLIST
from engine import USBADB
from fakephone import FakePhones, available

if not available():
    print("SKIPPED: needs mksh, toybox and unshare")
    raise SystemExit(0)


with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    phones = FakePhones(t / "phones")
    phones.add("R5CX10ABCDE", "samsung", "SM-S921B", "e1sxeea")
    phones.add("FP6A00000001", "Fairphone", "FP6", "FP6")
    cam = phones.sdcard("R5CX10ABCDE") / "DCIM/Camera"
    cam.mkdir(parents=True)
    photos = {f"IMG_{i}.jpg": os.urandom(50_000 + i) for i in range(40)}
    photos["VID_1.mp4"] = os.urandom(6 * 1024 * 1024)
    for name, body in photos.items():
        (cam / name).write_bytes(body)
        os.utime(cam / name, (1_650_000_000,) * 2)
    vault = t / "vault"
    vault.mkdir()
    root = window()
    app = App(root, USBADB(str(phones.adb)))
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    assert app.labels[app.source.get()] == "R5CX10ABCDE" and app.labels[app.target.get()] == "FP6A00000001"
    assert "Takeout" in CHECKLIST and app.checklist.get_sensitive()
    app.parent.set(str(vault))
    wait(lambda: "" in app.listings)
    app.choose(["DCIM"])
    assert app.layout.get() == "resume" and app.go.get_sensitive()
    # One button: check, confirm and transfer. The cable is pulled part-way through.
    phones.set(
        "FP6A00000001", fail_at=phones.get("FP6A00000001")["calls"] + 20, fail_mode="midway", return_after=2
    )
    with patch("desktop.confirm", return_value=True) as ask:
        app.transfer()
        wait(lambda: not app.busy and not app.auto_start)
    assert "Verified 41 files" in app.summary.get(), app.summary.get() + app.log_text()
    assert "Same phone ready" in app.log_text() and app.phase.get() == "Done"
    assert ask.call_count == 1  # only the confirmation; nothing unfinished to offer
    dest = phones.sdcard("FP6A00000001") / "DCIM/Camera"
    for name, body in photos.items():
        p = dest / name
        assert hashlib.sha256(p.read_bytes()).digest() == hashlib.sha256(body).digest(), name
        assert int(p.stat().st_mtime) == 1_650_000_000, name
    assert not list(phones.sdcard("FP6A00000001").rglob(".transltr*"))

    # A second transfer stops when the cable is pulled with automatic recovery off ...
    import shutil

    shutil.rmtree(phones.sdcard("FP6A00000001") / "DCIM")  # start the second transfer on an empty phone
    wait(lambda: not app.scanning)
    app.auto_reconnect.set(False)
    real_run = app.adb.run

    def run(*args, **kwargs):  # pull the cable on the first batch copied to the Fairphone
        if args[0] == "push" and not getattr(run, "done", False):
            run.done = True
            calls = phones.get("FP6A00000001")["calls"]
            phones.set("FP6A00000001", fail_at=calls + 1, fail_mode="midway", return_after=1)
        return real_run(*args, **kwargs)

    app.adb.run = run
    with patch("desktop.confirm", return_value=True):
        app.transfer()
        wait(lambda: not app.busy and not app.auto_start)
    assert app.phase.get() == "Stopped", app.phase.get()
    phones.set("FP6A00000001", connected=True, return_after=None)
    app.scan()
    wait(lambda: not app.scanning and len(app.labels) == 2)
    # ... and pressing Transfer again offers to continue it.
    with patch("desktop.confirm", return_value=True) as ask:
        app.transfer()
        wait(lambda: not app.busy)
    assert ask.call_args_list[0].args[1] == "Unfinished transfer"
    assert "reused" in app.summary.get() and "Verified 41 files" in app.summary.get(), app.summary.get()
    assert len(list(vault.glob("Android-migration-*"))) == 2  # continued, not started again
    root.destroy()
    print(
        "GUI end-to-end smoke passed: one-button transfer, cable pulled and recovered, stopped transfer continued, contents and dates verified."
    )
