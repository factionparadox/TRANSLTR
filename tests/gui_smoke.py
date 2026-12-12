# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI integration smoke test with simulated phones; requires X display."""

import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tkinter as tk, tempfile, time
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_engine import Fake


def wait(root, condition):
    deadline = time.monotonic() + 10
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > deadline:
            raise AssertionError("GUI operation timed out")
    root.update()


with tempfile.TemporaryDirectory() as t:
    root = tk.Tk()
    app = App(root, Fake(Path(t)))
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    assert app.labels[app.source.get()] == "S24" and app.labels[app.target.get()] == "FP6"
    app.parent.set(t)
    app.layout.set("media")
    app.preflight()
    wait(root, lambda: app.plan is not None and not app.busy)
    assert str(app.go["state"]) == "normal"
    with patch("desktop.messagebox.askyesno", return_value=True):
        app.start()
    wait(root, lambda: not app.busy and "Verified 1 files" in app.summary.get())
    import json

    report = json.loads(next(Path(t).glob("Android-migration-*/result.json")).read_text())
    assert report["destinations"]["Music"].startswith("/sdcard/Music/Migration-")
    assert set(report["verified_folders"]) == {"Music", "Download"}
    root.destroy()
    print(
        "GUI smoke test passed: auto-detection, selections, preflight, confirmation and verified copy (simulated hardware)."
    )
