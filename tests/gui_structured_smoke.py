# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import chosen, rows, select, wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_structured import ExportFake, BASE

with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = ExportFake(Path(t))
    app = App(root, fake)
    source = fake.path("S24", BASE + "contacts.vcf")
    source.write_text("BEGIN:VCARD\nFN:Example\nEND:VCARD\n")
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.structured.emit("clicked")
    app.data_dialog.find.emit("clicked")
    wait(lambda: app.export_chooser is not None)
    lb = app.export_chooser.list
    assert [r.export for r in rows(lb)] == ["contacts.vcf"]
    assert not chosen(lb)
    select(lb, 0)
    with patch("desktop.confirm", return_value=True):
        app.export_chooser.copy.emit("clicked")
    wait(lambda: not app.busy and "import it on the new phone" in app.summary.get().lower())
    assert app.progress.get_fraction() == 1.0
    assert len(list(Path(t).glob("FP6/sdcard/Download/Migration-*/contacts.vcf"))) == 1
    assert source.exists()
    root.destroy()
    print(
        "GUI structured smoke test passed: discovery, explicit file selection, verified export, import-pending status (simulated hardware)."
    )
