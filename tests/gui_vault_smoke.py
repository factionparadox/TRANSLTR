# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulated vault guard and GUI transfer; this does not exercise real FUSE."""

import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tkinter as tk, tempfile, time
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_engine import Fake
from vault import VaultError


class MockVault:
    def __init__(self, data):
        self.data = data
        self.closed = False

    def guard(self, path):
        p = Path(path).resolve()
        if not p.is_relative_to(self.data):
            raise VaultError("Outside simulated vault")
        return str(p)

    def close(self):
        self.closed = True


def wait(root, condition):
    end = time.monotonic() + 12
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > end:
            raise AssertionError("GUI timeout")
    root.update()


with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    data = t / "vault"
    data.mkdir()
    v = MockVault(data)
    root = tk.Tk()
    app = App(root, Fake(t), vault=v)
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    assert str(app.entry["state"]) == "readonly" and str(app.browse["state"]) == "disabled"
    with patch("desktop.messagebox.showerror") as error:
        assert app.checked_path(t) is None
        error.assert_called_once()
    app.layout.set("media")
    app.preflight()
    wait(root, lambda: app.plan is not None and not app.busy)
    assert Path(app.plan.parent) == data
    with patch("desktop.messagebox.askyesno", return_value=True):
        app.start()
    wait(root, lambda: not app.busy and "Verified 1 files" in app.summary.get())
    assert list(data.glob("Android-migration-*/result.json"))
    assert not list(t.glob("Android-migration-*/result.json"))
    app.close()
    assert v.closed
print("Vault GUI smoke passed: simulated vault path confinement, verified transfer and close.")
