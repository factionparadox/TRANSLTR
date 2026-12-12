# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_resume import ResumeFake
from migrate import save_json, tree_hash

with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = ResumeFake(Path(t))
    app = App(root, fake)
    backup = Path(t) / "backup"
    d = backup / "files/Music"
    d.mkdir(parents=True)
    (d / "a.flac").write_bytes(b"a")
    (d / "b.flac").write_bytes(b"b")
    save_json(
        backup / "manifest.json",
        {"format": 1, "source": "S24", "folders": ["Music"], "files": tree_hash(backup / "files")},
    )
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    with (
        patch("desktop.pick_folder", return_value=str(backup)),
        patch("desktop.choose3", return_value=True),
        patch("desktop.confirm", return_value=True),
    ):
        app.resume.emit("clicked")
    wait(lambda: not app.busy and "2 copied" in app.summary.get())
    journal = next(backup.glob("resume-*.json"))
    wait(lambda: not app.scanning)
    with (
        patch("desktop.pick_folder", return_value=str(backup)),
        patch("desktop.pick_file", return_value=str(journal)),
        patch("desktop.choose3", return_value=False),
        patch("desktop.confirm", return_value=True),
    ):
        app.resume.emit("clicked")
    wait(lambda: not app.busy and "2 reused" in app.summary.get())
    assert fake.pushes == 1  # both small files went in one batched push
    root.destroy()
    print("GUI resume smoke test passed: new restore and reuse of verified files (simulated hardware).")
