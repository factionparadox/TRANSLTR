# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import chosen, rows, select, wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_extensions import AppFake

with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = AppFake(Path(t))
    app = App(root, fake)
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.list_apps()
    wait(lambda: app.app_chooser is not None)
    lb = app.app_chooser.list
    assert [r.package for r in rows(lb)] == ["org.example.app"]
    assert not chosen(lb)  # nothing chosen to begin with
    select(lb, 0)
    button = app.app_chooser.install
    with patch("desktop.confirm", return_value=True):
        button.emit("clicked")
    wait(lambda: not app.busy and "1 installed" in app.summary.get())
    assert fake.installs[0][0] == "FP6"
    assert app.progress.get_fraction() == 1.0
    wait(lambda: not app.scanning)
    app.layout.set("media")
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "Verified 1 files" in app.summary.get())
    backup = next(Path(t).glob("Android-migration-*"))
    wait(lambda: not app.scanning)
    app.layout.set("staged")
    app.invalidate()
    with (
        patch("desktop.pick_folder", return_value=str(backup)),
        patch("desktop.confirm", return_value=True),
    ):
        app.restore_backup()
    wait(lambda: not app.busy and bool(list(backup.glob("recovery-*.json"))))
    import json

    report = json.loads(next(backup.glob("recovery-*.json")).read_text())
    assert report["destinations"]["Music"].startswith("/sdcard/Download/Migration-")
    assert app.progress.get_fraction() == 1.0
    root.destroy()
    print(
        "GUI extension smoke test passed: app list, explicit selection, installation, backup recovery, progress (simulated hardware)."
    )
