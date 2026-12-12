# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing

"""Simulated vault guard and GUI transfer; this does not exercise real FUSE."""

import tempfile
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


with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    data = t / "vault"
    data.mkdir()
    v = MockVault(data)
    root = window()
    app = App(root, Fake(t), vault=v)
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    assert not app.entry.get_editable() and not app.browse.get_sensitive()
    with patch("desktop.error") as error:
        assert app.checked_path(t) is None
        error.assert_called_once()
    app.layout.set("media")
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    assert Path(app.plan.parent) == data
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "Verified 1 files" in app.summary.get())
    assert list(data.glob("Android-migration-*/result.json"))
    assert not list(t.glob("Android-migration-*/result.json"))
    app.on_close()
    assert v.closed
print("Vault GUI smoke passed: simulated vault path confinement, verified transfer and close.")
