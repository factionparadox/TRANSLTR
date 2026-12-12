# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from source_backup import CHUNK
from test_source_backup import SourceFake

# This test is about the chunked, byte-resumable path used for big videos.
patch("source_backup.BATCH_FILE", 0).start()
patch("resume.BATCH_FILE", 0).start()


with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = SourceFake(Path(t))
    app = App(root, fake)
    music = fake.path("S24", "/sdcard/Music/track with spaces.flac")
    music.write_bytes(b"x" * (2 * CHUNK + 19))
    fake.fail_at = 2
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    wait(lambda: "" in app.listings)
    app.choose(["Music"])
    app.parent.set(t)
    app.auto_reconnect.set(False)
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "Stopped." in app.summary.get())
    backup = next(Path(t).glob("Android-migration-*"))
    assert not (backup / "manifest.json").exists()
    assert not fake.writes
    wait(lambda: not app.scanning)
    fake.fail_at = None
    fake.reads.clear()
    with (
        patch("desktop.pick_folder", return_value=str(backup)),
        patch("desktop.confirm", return_value=True),
    ):
        app.source_resume.emit("clicked")
    wait(lambda: not app.busy and "source files" in app.summary.get())
    assert (backup / "manifest.json").is_file()
    assert [x[1] for x in fake.reads] == [CHUNK, 2 * CHUNK]
    assert not fake.writes
    wait(lambda: not app.scanning)
    with (
        patch("desktop.pick_folder", return_value=str(backup)),
        patch("desktop.choose3", return_value=True),
        patch("desktop.confirm", return_value=True),
    ):
        app.resume.emit("clicked")
    wait(lambda: not app.busy and "1 copied" in app.summary.get())
    assert music.read_bytes() == next(Path(t).glob("FP6/sdcard/Music/track with spaces.flac")).read_bytes()
    root.destroy()
    print(
        "GUI source recovery smoke test passed: source disconnect, journal selection, byte-offset resume and verified destination (simulated phones)."
    )
