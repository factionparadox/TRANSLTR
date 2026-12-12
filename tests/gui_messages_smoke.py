# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import select, wait, window  # also sets up GTK for testing
import json
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_structured import ExportFake, BASE
from test_message_archive import SMS, MMS

with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = ExportFake(Path(t))
    app = App(root, fake)
    src = fake.path("S24", BASE + "native.zip")

    def write(path, records):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("messages.ndjson", "".join(json.dumps(r) + "\n" for r in records))
            z.writestr("data/image.png", b"synthetic bytes")

    write(src, [SMS, MMS])
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.structured.emit("clicked")
    dialog = app.data_dialog
    dialog.choice.set_selected(dialog.keys.index("messages"))
    dialog.find.emit("clicked")
    wait(lambda: app.export_chooser is not None)
    select(app.export_chooser.list, 0)
    with patch("desktop.confirm", return_value=True):
        app.export_chooser.copy.emit("clicked")
    wait(lambda: not app.busy and "import it on the new phone" in app.summary.get().lower())
    dst = next(Path(t).glob("FP6/sdcard/Download/Migration-*/native.zip"))
    assert dst.read_bytes() == src.read_bytes()
    wait(lambda: not app.scanning)
    app.structured.emit("clicked")
    post = Path(t) / "fresh-export.zip"
    write(post, [SMS, MMS])
    with patch("desktop.pick_file", side_effect=[str(src), str(post)]):
        app.data_dialog.compare_messages.emit("clicked")
    wait(lambda: not app.busy and "2 matching, 0 missing, 0 additional" in app.summary.get())
    root.destroy()
    print(
        "GUI message handoff and local pre/post comparison passed (synthetic archives and simulated phones)."
    )
