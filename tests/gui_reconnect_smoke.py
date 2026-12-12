# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_source_backup import SourceFake, CHUNK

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
    fake.fail_second = True
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    wait(lambda: "" in app.listings)
    app.choose(["Music"])
    app.parent.set(t)
    app.preflight()
    wait(lambda: app.plan is not None and not app.busy)
    assert app.auto_reconnect.get()
    with patch("desktop.confirm", return_value=True):
        app.start()
    wait(lambda: not app.busy and "1 copied" in app.summary.get())
    assert music.read_bytes() == next(Path(t).glob("FP6/sdcard/Music/track with spaces.flac")).read_bytes()
    assert len(list(Path(t).glob("Android-migration-*"))) == 1
    assert len(list(Path(t).glob("Android-migration-*/resume-*.json"))) == 1
    assert [x[1] for x in fake.reads] == [0, CHUNK, CHUNK, 2 * CHUNK]
    assert fake.sent == [CHUNK, CHUNK // 2, CHUNK // 2 + 19]  # second chunk cut half-way, then resumed
    assert app.log_text().count("Same phone ready:") == 2
    fake.lost = True
    app.update_devices(fake.discover())
    assert app.target.get() == ""
    fake.lost = False
    app.update_devices(fake.discover())
    assert app.labels[app.target.get()] == "FP6"
    root.destroy()
    print(
        "GUI automatic recovery smoke passed: source and destination interruptions, original journals reused, verified media (simulated)."
    )
