# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_source_backup import SourceFake

# This test is about the chunked, byte-resumable path used for big videos.
patch("source_backup.BATCH_FILE", 0).start()
patch("resume.BATCH_FILE", 0).start()


with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = SourceFake(Path(t))
    app = App(root, fake)
    music = fake.path("S24", "/sdcard/Music/track with spaces.flac")
    music.write_bytes(b"x" * (9 * 1024**2))
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    wait(lambda: "" in app.listings)
    app.choose(["Music"])
    app.parent.set(t)
    assert app.layout.get() == "resume"
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "1 copied" in app.summary.get())
    assert fake.sent == [4 * 1024**2, 4 * 1024**2, 1024**2]
    assert app.transfer_status.get() == "Verification complete."
    assert app.progress.get_fraction() == 1.0
    assert list(Path(t).glob("Android-migration-*/resume-*.json"))
    assert music.read_bytes() == next(Path(t).glob("FP6/sdcard/Music/track with spaces.flac")).read_bytes()
    root.destroy()
    print(
        "GUI default chunked smoke test passed: backup, multi-chunk transfer, verified destination (simulated phones)."
    )
