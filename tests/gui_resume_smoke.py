# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_resume import ResumeFake
from migrate import save_json, tree_hash


def wait(root, condition):
    end = time.monotonic() + 12
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > end:
            raise AssertionError("GUI timeout")
    root.update()


with tempfile.TemporaryDirectory() as t:
    root = tk.Tk()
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
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    with (
        patch("desktop.filedialog.askdirectory", return_value=str(backup)),
        patch("desktop.messagebox.askyesnocancel", return_value=True),
        patch("desktop.messagebox.askyesno", return_value=True),
    ):
        app.resume.invoke()
    wait(root, lambda: not app.busy and "2 copied" in app.summary.get())
    journal = next(backup.glob("resume-*.json"))
    wait(root, lambda: not app.scanning)
    with (
        patch("desktop.filedialog.askdirectory", return_value=str(backup)),
        patch("desktop.filedialog.askopenfilename", return_value=str(journal)),
        patch("desktop.messagebox.askyesnocancel", return_value=False),
        patch("desktop.messagebox.askyesno", return_value=True),
    ):
        app.resume.invoke()
    wait(root, lambda: not app.busy and "2 reused" in app.summary.get())
    assert fake.pushes == 1  # both small files went in one batched push
    root.destroy()
    print("GUI resume smoke test passed: new restore and reuse of verified files (simulated hardware).")
