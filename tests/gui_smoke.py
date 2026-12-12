# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing

"""GUI integration smoke test with simulated phones; requires X display."""

import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_engine import Fake

with tempfile.TemporaryDirectory() as t:
    root = window()
    app = App(root, Fake(Path(t)))
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    assert app.labels[app.source.get()] == "S24" and app.labels[app.target.get()] == "FP6"
    app.parent.set(t)
    app.layout.set("media")
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    assert app.go.get_sensitive()
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "Verified 1 files" in app.summary.get())
    import json

    report = json.loads(next(Path(t).glob("Android-migration-*/result.json")).read_text())
    assert report["destinations"]["Music"].startswith("/sdcard/Music/Migration-")
    assert set(report["verified_folders"]) == {"Music", "Download"}
    root.destroy()
    print(
        "GUI smoke test passed: auto-detection, selections, preflight, confirmation and verified copy (simulated hardware)."
    )
