# SPDX-License-Identifier: GPL-3.0-or-later
"""Driving the GTK window from tests: pump the main loop until something is true."""

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("GSK_RENDERER", "cairo")  # no GPU needed under Xvfb
os.environ.setdefault("GDK_BACKEND", "x11")

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

CONTEXT = GLib.MainContext.default()


def window():
    return Gtk.Window()


def pump(seconds=0.05):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        CONTEXT.iteration(False)
        time.sleep(0.005)


def wait(condition, limit=30):
    end = time.monotonic() + limit
    while not condition():
        pump(0.03)
        if time.monotonic() > end:
            raise AssertionError("GUI timeout")
    pump(0.03)


def select(listbox, index):
    """Tick the app, or pick the export, in row `index`."""
    listbox.get_row_at_index(index).check.set_active(True)


def chosen(listbox):
    return [r for r in rows(listbox) if r.check.get_active()]


def rows(listbox):
    out, i = [], 0
    while (row := listbox.get_row_at_index(i)) is not None:
        out.append(row)
        i += 1
    return out
