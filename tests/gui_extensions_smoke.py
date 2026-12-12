# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from tkinter import ttk
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_extensions import AppFake


def wait(root, condition):
    deadline = time.monotonic() + 12
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > deadline:
            raise AssertionError("GUI timeout")
    root.update()


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


with tempfile.TemporaryDirectory() as t:
    root = tk.Tk()
    fake = AppFake(Path(t))
    app = App(root, fake)
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.list_apps()
    wait(root, lambda: any(isinstance(w, ttk.Treeview) and w is not app.tree for w in descendants(root)))
    lb = next(w for w in descendants(root) if isinstance(w, ttk.Treeview) and w is not app.tree)
    assert lb.get_children() == ("org.example.app",)
    assert not lb.selection()
    lb.selection_set("org.example.app")
    button = next(
        w
        for w in descendants(root)
        if w.winfo_class() == "TButton" and w.cget("text") == "Install selected apps"
    )
    with patch("desktop.messagebox.askyesno", return_value=True):
        button.invoke()
    wait(root, lambda: not app.busy and "1 installed" in app.summary.get())
    assert fake.installs[0][0] == "FP6"
    assert float(app.progress["value"]) == 100
    wait(root, lambda: not app.scanning)
    app.layout.set("media")
    app.preflight()
    wait(root, lambda: app.plan is not None and not app.busy)
    with patch("desktop.messagebox.askyesno", return_value=True):
        app.start()
    wait(root, lambda: not app.busy and "Verified 1 files" in app.summary.get())
    backup = next(Path(t).glob("Android-migration-*"))
    wait(root, lambda: not app.scanning)
    app.layout.set("staged")
    app.invalidate()
    with (
        patch("desktop.filedialog.askdirectory", return_value=str(backup)),
        patch("desktop.messagebox.askyesno", return_value=True),
    ):
        app.restore_backup()
    wait(root, lambda: not app.busy and bool(list(backup.glob("recovery-*.json"))))
    import json

    report = json.loads(next(backup.glob("recovery-*.json")).read_text())
    assert report["destinations"]["Music"].startswith("/sdcard/Download/Migration-")
    assert float(app.progress["value"]) == 100
    root.destroy()
    print(
        "GUI extension smoke test passed: app list, explicit selection, installation, backup recovery, progress (simulated hardware)."
    )
