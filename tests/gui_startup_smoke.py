# SPDX-License-Identifier: GPL-3.0-or-later
"""Start-up: the window appears first, the vault question sits on top of it,
and closing that question explains itself instead of vanishing."""

from gtkhelp import pump, wait, window  # also sets up GTK for testing
import io, os, tempfile
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch
import desktop
from desktop import App
from test_engine import Fake

with tempfile.TemporaryDirectory() as t:
    t = Path(t)
    # 1. Cancelling the vault question: the app says why it closed, in the terminal and the log.
    seen = {}

    def no_vault(parent):
        seen["parent"] = parent
        seen["window_shown"] = parent is not None and parent.get_visible()
        return None

    err = io.StringIO()
    with patch.dict(os.environ, {"XDG_STATE_HOME": str(t / "state")}), patch(
        "desktop.open_vault", side_effect=no_vault
    ), patch("sys.argv", ["transltr"]), redirect_stderr(err):
        code = desktop.main()
    assert seen["window_shown"], "the main window must be on screen before the vault question"
    assert "no vault was opened" in err.getvalue(), err.getvalue()
    log = (t / "state/transltr/transltr.log").read_text()
    assert "starting" in log and "no vault was opened" in log

    # 2. Locked, then unlocked: nothing can start until the vault is open.
    class MockVault:
        def __init__(self, data):
            self.data = self.cipher = data

        def guard(self, path):
            return str(path)

        def close(self):
            pass

    data = t / "vault"
    data.mkdir()
    root = window()
    app = App(root, Fake(t), locked=True)
    pump(0.5)
    assert app.busy and not app.go.get_sensitive() and app.phase.get() == "Unlock your vault to begin"
    assert not app.devices  # no phone checks while locked
    app.unlocked(MockVault(data))
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    assert app.go.get_sensitive() and app.parent.get() == str(data) and not app.entry.get_editable()
    root.destroy()
    print(
        "GUI start-up smoke passed: window before vault prompt, cancelled prompt explained and logged, locked until unlocked."
    )
