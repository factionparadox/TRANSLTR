# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from pathlib import Path
from unittest.mock import patch
from desktop import App
from test_structured import ExportFake, BASE


def wait(root, condition):
    end = time.monotonic() + 12
    while not condition():
        root.update()
        time.sleep(0.03)
        if time.monotonic() > end:
            raise AssertionError("GUI timeout")
    root.update()


def descendants(w):
    for child in w.winfo_children():
        yield child
        yield from descendants(child)


def button(root, text):
    return next(w for w in descendants(root) if w.winfo_class() == "TButton" and w.cget("text") == text)


with tempfile.TemporaryDirectory() as t:
    root = tk.Tk()
    fake = ExportFake(Path(t))
    app = App(root, fake)
    source = fake.path("S24", BASE + "contacts.vcf")
    source.write_text("BEGIN:VCARD\nFN:Example\nEND:VCARD\n")
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.structured.invoke()
    button(root, "Find exports in source Download").invoke()
    wait(root, lambda: any(isinstance(w, tk.Listbox) for w in descendants(root)))
    lb = next(w for w in descendants(root) if isinstance(w, tk.Listbox))
    assert lb.get(0) == "contacts.vcf"
    assert not lb.curselection()
    lb.selection_set(0)
    with patch("desktop.messagebox.askyesno", return_value=True):
        button(root, "Copy and verify selected export").invoke()
    wait(root, lambda: not app.busy and "import on the destination" in app.summary.get().lower())
    assert float(app.progress["value"]) == 100
    assert len(list(Path(t).glob("FP6/sdcard/Download/Migration-*/contacts.vcf"))) == 1
    assert source.exists()
    root.destroy()
    print(
        "GUI structured smoke test passed: discovery, explicit file selection, verified export, import-pending status (simulated hardware)."
    )
