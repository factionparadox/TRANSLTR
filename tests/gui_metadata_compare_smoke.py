# SPDX-License-Identifier: GPL-3.0-or-later
import sys, pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import tempfile, time, tkinter as tk
from tkinter import ttk
from pathlib import Path
from unittest.mock import patch
from desktop import App
from app_metadata import AppInfo
from test_extensions import AppFake


def wait(root, condition):
    end = time.monotonic() + 15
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
    fake = AppFake(Path(t))
    app = App(root, fake)
    wait(root, lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    # A real PNG fixture; metadata acquisition itself is simulated here.
    photo = tk.PhotoImage(master=root, width=24, height=24)
    photo.put("#123456", to=(0, 0, 24, 24))
    p = Path(t) / "icon.png"
    photo.write(str(p), format="png")
    with patch("desktop.metadata", return_value=[AppInfo("org.example.app", "Example App", p.read_bytes())]):
        app.list_apps()
        wait(root, lambda: any(isinstance(w, ttk.Treeview) and w is not app.tree for w in descendants(root)))
    tree = next(w for w in descendants(root) if isinstance(w, ttk.Treeview) and w is not app.tree)
    assert tree.item("org.example.app", "text") == "Example App"
    assert len(tree.icons) == 2
    assert not tree.selection()
    tree.winfo_toplevel().destroy()
    app.structured.invoke()
    before = Path(t) / "before.vcf"
    after = Path(t) / "after.vcf"
    card = "BEGIN:VCARD\nVERSION:3.0\nFN:Example\nTEL:123\nEND:VCARD\n"
    before.write_text(card)
    after.write_text(card)
    with patch("desktop.filedialog.askopenfilename", side_effect=[str(before), str(after)]):
        button(root, "Compare pre/post-import contacts, calendar or calls").invoke()
    wait(root, lambda: not app.busy and "1 matching, 0 unmatched source" in app.summary.get())
    assert "Exact unfolded vCard" in app.log.get("1.0", "end")
    root.destroy()
    print(
        "GUI application metadata display and contact export comparison passed (synthetic PNG and exports)."
    )
