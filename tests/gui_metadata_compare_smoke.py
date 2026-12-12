# SPDX-License-Identifier: GPL-3.0-or-later
from gtkhelp import chosen, rows, wait, window  # also sets up GTK for testing
import tempfile
from pathlib import Path
from unittest.mock import patch
from desktop import App
from app_metadata import AppInfo
from test_extensions import AppFake

with tempfile.TemporaryDirectory() as t:
    root = window()
    fake = AppFake(Path(t))
    app = App(root, fake)
    wait(lambda: len(app.labels) == 2 and not app.scanning)
    app.parent.set(t)
    # A real PNG fixture; metadata acquisition itself is simulated here.
    import struct, zlib

    def png(w, h, rgb):
        raw = b"".join(b"\0" + bytes(rgb) * w for _ in range(h))
        chunk = (
            lambda kind, data: struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data))
        )
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b"")
        )

    icon = png(24, 24, (0x12, 0x34, 0x56))
    with patch("desktop.metadata", return_value=[AppInfo("org.example.app", "Example App", icon)]):
        app.list_apps()
        wait(lambda: app.app_chooser is not None)
    lb = app.app_chooser.list
    (row,) = rows(lb)
    assert row.package == "org.example.app"
    line = row.get_child()
    image = row.check.get_next_sibling()
    assert image.get_paintable() is not None  # the app's own icon, not the generic one
    assert line.get_last_child().get_first_child().get_text() == "Example App"
    assert not chosen(lb)
    app.app_chooser.window.destroy()
    app.app_chooser = None
    app.structured.emit("clicked")
    before = Path(t) / "before.vcf"
    after = Path(t) / "after.vcf"
    card = "BEGIN:VCARD\nVERSION:3.0\nFN:Example\nTEL:123\nEND:VCARD\n"
    before.write_text(card)
    after.write_text(card)
    with patch("desktop.pick_file", side_effect=[str(before), str(after)]):
        app.data_dialog.compare_personal.emit("clicked")
    wait(lambda: not app.busy and "1 matching, 0 unmatched source" in app.summary.get())
    assert "Exact unfolded vCard" in app.log_text()
    root.destroy()
    print(
        "GUI application metadata display and contact export comparison passed (synthetic PNG and exports)."
    )
