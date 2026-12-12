# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from pathlib import Path
from unittest.mock import patch
from desktop import App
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
    music.write_bytes(b"x" * (9 * 1024**2))
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    assert app.layout.get() == "resume"
    app.preflight()
    wait(root, lambda: app.plan is not None and not app.busy)
    with patch("desktop.messagebox.askyesno", return_value=True):
        app.start()
    wait(root, lambda: not app.busy and "1 copied" in app.summary.get())
    assert fake.sent == [4 * 1024**2, 4 * 1024**2, 1024**2]
    assert app.transfer_status.get() == "Verification complete."
    assert float(app.progress["value"]) == 100
    assert list(Path(t).glob("Android-migration-*/resume-*.json"))
    assert (
        music.read_bytes()
        == next(Path(t).glob("FP6/sdcard/Music/Migration-*/track with spaces.flac")).read_bytes()
    )
    root.destroy()
    print(
        "GUI default chunked smoke test passed: backup, multi-chunk transfer, verified destination (simulated phones)."
    )
