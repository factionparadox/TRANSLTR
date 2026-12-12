# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import json, tempfile, time, tkinter as tk, zipfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from structured import ADAPTERS
from test_structured import ExportFake, BASE
from test_message_archive import SMS, MMS


def wait(root, cond):
    end = time.monotonic() + 15
    while not cond():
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
    src = fake.path("S24", BASE + "native.zip")

    def write(path, records):
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("messages.ndjson", "".join(json.dumps(r) + "\n" for r in records))
            z.writestr("data/image.png", b"synthetic bytes")

    write(src, [SMS, MMS])
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    app.structured.invoke()
    combo = next(
        w
        for w in descendants(root)
        if w.winfo_class() == "TCombobox" and ADAPTERS["messages"].label in w.cget("values")
    )
    combo.current(list(ADAPTERS).index("messages"))
    combo.event_generate("<<ComboboxSelected>>")
    button(root, "Find exports in source Download").invoke()
    wait(root, lambda: any(isinstance(w, tk.Listbox) for w in descendants(root)))
    lb = next(w for w in descendants(root) if isinstance(w, tk.Listbox))
    lb.selection_set(0)
    with patch("desktop.messagebox.askyesno", return_value=True):
        button(root, "Copy and verify selected export").invoke()
    wait(root, lambda: not app.busy and "import on the destination" in app.summary.get().lower())
    dst = next(Path(t).glob("FP6/sdcard/Download/Migration-*/native.zip"))
    assert dst.read_bytes() == src.read_bytes()
    wait(root, lambda: not app.scanning)
    app.structured.invoke()
    post = Path(t) / "fresh-export.zip"
    write(post, [SMS, MMS])
    with patch("desktop.filedialog.askopenfilename", side_effect=[str(src), str(post)]):
        button(root, "Compare pre/post-import SMS/MMS backups").invoke()
    wait(root, lambda: not app.busy and "2 matching, 0 missing, 0 additional" in app.summary.get())
    root.destroy()
    print(
        "GUI message handoff and local pre/post comparison passed (synthetic archives and simulated phones)."
    )
