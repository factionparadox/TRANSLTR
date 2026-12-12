# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from pathlib import Path
from unittest.mock import patch
from desktop import App
from source_backup import CHUNK
from test_source_backup import SourceFake

# This test is about the chunked, byte-resumable path used for big videos.
patch("source_backup.BATCH_FILE", 0).start()
patch("resume.BATCH_FILE", 0).start()


def wait(root, condition):
    end = time.monotonic() + 15
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > end:
            raise AssertionError("GUI timeout")
    root.update()


with tempfile.TemporaryDirectory() as t:
    root = tk.Tk()
    fake = SourceFake(Path(t))
    app = App(root, fake)
    music = fake.path("S24", "/sdcard/Music/track with spaces.flac")
    music.write_bytes(b"x" * (2 * CHUNK + 19))
    fake.fail_at = 2
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.auto_reconnect.set(False)
    app.preflight()
    wait(root, lambda: app.plan is not None and not app.busy)
    with patch("desktop.messagebox.askyesno", return_value=True):
        app.start()
    wait(root, lambda: not app.busy and "Stopped." in app.summary.get())
    backup = next(Path(t).glob("Android-migration-*"))
    assert not (backup / "manifest.json").exists()
    assert not fake.writes
    wait(root, lambda: not app.scanning)
    fake.fail_at = None
    fake.reads.clear()
    with (
        patch("desktop.filedialog.askdirectory", return_value=str(backup)),
        patch("desktop.messagebox.askyesno", return_value=True),
    ):
        app.source_resume.invoke()
    wait(root, lambda: not app.busy and "source files" in app.summary.get())
    assert (backup / "manifest.json").is_file()
    assert [x[1] for x in fake.reads] == [CHUNK, 2 * CHUNK]
    assert not fake.writes
    wait(root, lambda: not app.scanning)
    with (
        patch("desktop.filedialog.askdirectory", return_value=str(backup)),
        patch("desktop.messagebox.askyesnocancel", return_value=True),
        patch("desktop.messagebox.askyesno", return_value=True),
    ):
        app.resume.invoke()
    wait(root, lambda: not app.busy and "1 copied" in app.summary.get())
    assert (
        music.read_bytes()
        == next(Path(t).glob("FP6/sdcard/Music/Migration-*/track with spaces.flac")).read_bytes()
    )
    root.destroy()
    print(
        "GUI source recovery smoke test passed: source disconnect, journal selection, byte-offset resume and verified destination (simulated phones)."
    )
