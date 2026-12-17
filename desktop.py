#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""TRANSLTR's window (GTK 4). The transfer work itself lives in the other modules."""

import argparse
import json
import logging
import os
import queue
import sys
import threading
from datetime import datetime
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from app_metadata import find_tool, metadata  # noqa: E402
from chunks import check_tools  # noqa: E402
from engine import FOLDERS, USBADB, default_pair, execute, prepare  # noqa: E402
from export_compare import compare_exports  # noqa: E402
from extensions import packages, recover, transfer_apps  # noqa: E402
from message_archive import compare_messages  # noqa: E402
from reconnect import identity, journalled, phase_ready  # noqa: E402
from resume import resume_restore  # noqa: E402
from source_backup import phone_entries, source_backup  # noqa: E402
from structured import ADAPTERS, list_exports, transfer_export  # noqa: E402
from personal import copy_personal, summary_line  # noqa: E402
import texts  # noqa: E402
from vault import Vault, VaultError  # noqa: E402

APP_ID = "io.github.factionparadox.Transltr"

HELP = """Prepare both phones (normal Android, not recovery or fastboot):
S24: Settings → About phone → Software information → tap Build number 7 times. Settings → Developer options → USB debugging. If blocked, temporarily disable Auto Blocker in Security and privacy.
Fairphone: finish iodéOS setup. Settings → About phone → tap Build number 7 times. Settings → System → Developer options → USB debugging (search Settings if needed).
Use two USB data cables to the computer. Unlock both phones and approve the USB debugging prompt for this computer. Keep them connected. No root or bootloader change needed.
If no devices appear: check cable, USB port, debugging, Auto Blocker and Linux udev rules. On completion, disable debugging and re-enable Auto Blocker if changed."""

CHECKLIST = """Things that are not files on the S24, so no USB copy can move them. Sort these out before you wipe or sell the S24, and keep it until you have checked everything on the Fairphone.

Two-factor codes: if you use Google Authenticator or another code app, move the codes first (Google Authenticator can export accounts as QR codes; Aegis on the Fairphone can import them) or switch each account to the new phone. Losing these can lock you out of accounts.

Photos kept only in Google Photos: anything backed up and then removed from the phone is no longer on it. Download it with Google Takeout (takeout.google.com) and copy it into Pictures.

Google account data: contacts, calls and calendars stored on the phone move with Transfer, but Keep, Drive, saved passwords (export from Google Password Manager) and Gmail live in your Google account. Takeout downloads all of them.

Samsung apps: export Samsung Notes (share or save as PDF/text into Documents) and Samsung Health before leaving. Samsung Cloud data is not on the phone.

Chats: WhatsApp and Signal have their own phone-to-phone transfer. Telegram keeps chats online. Text and picture messages move with Transfer.

Banking and payment apps: expect to sign in and re-register on the new phone. Cards in Google Wallet or Samsung Wallet do not move.

eSIM: if your mobile plan is an eSIM, ask your carrier how to move it before resetting the S24."""


NAMES = {"DCIM": "Camera (DCIM)", "Download": "Downloads"}
EXTRAS = (
    ("contacts", "Contacts"),
    ("calls", "Call history"),
    ("calendars", "Calendars"),
    ("messages", "Texts & picture messages"),
    ("apps", "Apps"),
)
DEFAULT_FOLDERS = ("DCIM", "Pictures", "Movies", "Music", "Documents", "Download", "Recordings")


def gib(n):
    """A size people can read: MiB below a gigabyte, GiB above."""
    return f"{n / 1024**3:.2f} GiB" if n >= 1024**3 else f"{n / 1024**2:.1f} MiB"


def duration(seconds):
    m = int(seconds // 60)
    return f"{m // 60} h {m % 60} min" if m >= 60 else f"{max(m, 1)} min"


def unfinished(parent, source, target):
    """The newest interrupted transfer between these phones in this backup folder, if any.

    Returns kind "source" (backup incomplete), "restore" (journal incomplete)
    or "restore-new" (backup verified, restore never started).
    """
    found = []
    for root in Path(parent).glob("Android-migration-*"):
        if root.is_symlink() or not root.is_dir():
            continue
        try:
            journal = root / "source-journal.json"
            if not journal.is_file():
                continue
            state = json.loads(journal.read_text())
            if state.get("source") != source:
                continue
            when = datetime.fromtimestamp(journal.stat().st_mtime).strftime("%d %b %H:%M")
            if state.get("status") != "verified":
                found.append((journal.stat().st_mtime, {"kind": "source", "backup": str(root), "when": when}))
                continue
            restores = []
            for j in root.glob("resume-*.json"):
                r = json.loads(j.read_text())
                if r.get("target") == target:
                    restores.append((j.stat().st_mtime, j, r))
            if not restores:
                found.append(
                    (journal.stat().st_mtime, {"kind": "restore-new", "backup": str(root), "when": when})
                )
                continue
            mtime, j, r = max(restores, key=lambda x: x[0])
            if r.get("status") != "verified":
                when = datetime.fromtimestamp(mtime).strftime("%d %b %H:%M")
                found.append(
                    (mtime, {"kind": "restore", "backup": str(root), "journal": str(j), "when": when})
                )
        except (OSError, ValueError):
            continue
    return max(found, key=lambda x: x[0])[1] if found else None


# ---------------------------------------------------------------- dialogs
# Small synchronous dialogs. Each runs a nested main loop until answered, so
# the workflow code reads top to bottom. Tests replace these functions.


def _wait(window, result):
    loop = GLib.MainLoop()

    def done(*_):
        if loop.is_running():
            loop.quit()
        return False

    window.connect("close-request", done)
    window.connect("destroy", done)
    window.present()
    loop.run()
    return result.get("value")


def _keys(window, actions):
    """Keyboard shortcuts for a dialog: Escape closes; other keys run actions."""
    controller = Gtk.EventControllerKey()

    def pressed(_c, keyval, _code, _state):
        if keyval == Gdk.KEY_Escape:
            window.close()
            return True
        name = Gdk.keyval_name(keyval) or ""
        if name.lower() in actions:
            actions[name.lower()]()
            return True
        return False

    controller.connect("key-pressed", pressed)
    window.add_controller(controller)


def _dialog(parent, title, width=480):
    win = Gtk.Window(title=title, modal=True, default_width=width)
    if parent is not None:
        win.set_transient_for(parent)
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    for side in ("top", "bottom", "start", "end"):
        getattr(box, f"set_margin_{side}")(20)
    win.set_child(box)
    return win, box


def _message(parent, title, text, buttons, default):
    """buttons: (label, value, css class or None, shortcut key or None)."""
    result = {"value": None}
    win, box = _dialog(parent, title)
    win.set_resizable(False)
    box.append(Gtk.Label(label=text, wrap=True, xalign=0, max_width_chars=64))
    row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
    shortcuts = {}
    for label, value, style, key in buttons:
        button = Gtk.Button(label=label)
        if style:
            button.add_css_class(style)

        def choose(_b=None, v=value):
            result["value"] = v
            win.close()

        button.connect("clicked", choose)
        row.append(button)
        if key:
            shortcuts[key] = choose
        if value == default:
            win.set_default_widget(button)
    box.append(row)
    _keys(win, shortcuts)
    return _wait(win, result)


def confirm(parent, title, text):
    """Yes or no; the y and n keys answer too. Closing the window means no."""
    buttons = [("No", False, None, "n"), ("Yes", True, "suggested-action", "y")]
    return _message(parent, title, text, buttons, True) is True


def choose3(parent, title, text, yes="Yes", no="No"):
    """True, False, or None when cancelled."""
    buttons = [("Cancel", None, None, None), (no, False, None, "n"), (yes, True, "suggested-action", "y")]
    return _message(parent, title, text, buttons, True)


def inform(parent, title, text):
    _message(parent, title, text, [("OK", True, "suggested-action", None)], True)


def error(parent, title, text):
    _message(parent, title, text, [("OK", True, None, None)], True)


def ask_secret(parent, title, text):
    """A passphrase, or None when cancelled. Never stored."""
    result = {"value": None}
    win, box = _dialog(parent, title, 440)
    box.append(Gtk.Label(label=text, wrap=True, xalign=0, max_width_chars=56))
    entry = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
    box.append(entry)
    row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
    cancel, ok = Gtk.Button(label="Cancel"), Gtk.Button(label="OK")
    ok.add_css_class("suggested-action")

    def accept(*_):
        result["value"] = entry.get_text()
        win.close()

    cancel.connect("clicked", lambda *_: win.close())
    ok.connect("clicked", accept)
    entry.connect("activate", accept)
    row.append(cancel)
    row.append(ok)
    box.append(row)
    win.set_default_widget(ok)
    _keys(win, {})
    value = _wait(win, result)
    entry.set_text("")
    return value


def _file(start, finish, parent):
    loop, out = GLib.MainLoop(), {}

    def done(dialog, result):
        try:
            f = finish(result)
            out["value"] = f.get_path() if f else None
        except GLib.Error:
            out["value"] = None
        loop.quit()

    start(parent, None, done)
    loop.run()
    return out.get("value")


def pick_folder(parent, title, initial=None):
    dialog = Gtk.FileDialog(title=title, modal=True)
    if initial and Path(initial).is_dir():
        dialog.set_initial_folder(Gio.File.new_for_path(str(initial)))
    return _file(dialog.select_folder, dialog.select_folder_finish, parent)


def pick_file(parent, title, initial=None, patterns=()):
    dialog = Gtk.FileDialog(title=title, modal=True)
    if initial and Path(initial).is_dir():
        dialog.set_initial_folder(Gio.File.new_for_path(str(initial)))
    if patterns:
        name, globs = patterns
        f = Gtk.FileFilter(name=name)
        for g in globs:
            f.add_pattern(g)
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(f)
        dialog.set_filters(store)
        dialog.set_default_filter(f)
    return _file(dialog.open, dialog.open_finish, parent)


# ---------------------------------------------------------------- small widgets


class Value:
    """Readable, settable UI state: a label's text, an entry, a choice."""

    def __init__(self, get, set):
        self.get, self.set = get, set


def label(text="", css=None, dim=False, wrap=True):
    w = Gtk.Label(label=text, xalign=0, wrap=wrap)
    w.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if css:
        w.add_css_class(css)
    if dim:
        w.add_css_class("dim-label")
    return w


def text_value(widget):
    return Value(widget.get_text, lambda v: widget.set_text(str(v)))


def section(parent, title):
    parent.append(label(title, "section"))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.add_css_class("card")
    parent.append(box)
    return box


def button(text, action, css=None):
    b = Gtk.Button(label=text)
    b.connect("clicked", lambda *_: action())
    if css:
        b.add_css_class(css)
    return b


def list_rows(listbox):
    out, i = [], 0
    while (row := listbox.get_row_at_index(i)) is not None:
        out.append(row)
        i += 1
    return out


def run_in_background(work):
    threading.Thread(target=work, daemon=True).start()


# ---------------------------------------------------------------- main window


class App:
    def __init__(self, window, adb=None, vault=None, locked=False):
        self.window = window
        self.vault = vault
        self.adb = adb or USBADB()
        self.q = queue.Queue()
        self.busy = self.scanning = self.initialized = self.auto_start = False
        self.devices, self.labels, self.plan = [], {}, None
        self.stop = threading.Event()
        self.remembered_pair = (None, None)
        self._updating = False
        self.app_chooser = self.data_dialog = self.export_chooser = None
        install_css()
        window.set_title("TRANSLTR")
        window.set_default_size(920, 820)
        window.set_icon_name("transltr")
        window.connect("close-request", self.on_close)
        header = Gtk.HeaderBar()
        header.set_title_widget(label("TRANSLTR · v0.19.0", "heading", wrap=False))
        window.set_titlebar(header)
        self.help_button = button("How to connect", lambda: inform(self.window, "Phone preparation", HELP))
        header.pack_end(self.help_button)

        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(page, f"set_margin_{side}")(18)
        # The page scrolls rather than growing past a small screen.
        # The page scrolls rather than growing past a small screen; the footer stays put.
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        outer.set_child(page)
        frame.append(outer)
        footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("bottom", "start", "end"):
            getattr(footer, f"set_margin_{side}")(18)
        footer.set_margin_top(8)
        frame.append(footer)
        window.set_child(frame)
        page.append(label("TRANSLTR", "app-title"))
        page.append(
            label(
                "Move your phone to a new one over USB. Encrypted on this computer. Nothing is deleted.",
                dim=True,
            )
        )

        # 1  Phones
        phones = section(page, "1   Phones")
        row = Gtk.Box(spacing=8)
        self.src = Gtk.DropDown.new_from_strings([])
        self.dst = Gtk.DropDown.new_from_strings([])
        for w in (self.src, self.dst):
            w.set_hexpand(True)
            w.connect("notify::selected", self.remember_selection)
        self.swap_button = button("⇄", self.swap)
        self.swap_button.set_tooltip_text("Swap From and To")
        row.append(label("From", wrap=False))
        row.append(self.src)
        row.append(self.swap_button)
        row.append(label("To", wrap=False))
        row.append(self.dst)
        phones.append(row)
        self.source, self.target = self._choice(self.src), self._choice(self.dst)
        bar = Gtk.Box(spacing=8)
        status = label("Looking for phones…")
        status.set_hexpand(True)
        self.status = text_value(status)
        self.refresh = button("Refresh", self.scan)
        bar.append(status)
        bar.append(self.refresh)
        phones.append(bar)
        detail = label("", dim=True)
        detail.set_visible(False)
        # Only shown when a phone needs attention.
        self.device_detail = Value(
            detail.get_text, lambda v: (detail.set_text(v), detail.set_visible(bool(v)))
        )
        phones.append(detail)

        # 2  What to move
        data = section(page, "2   What to move")
        # A browser of the source phone's storage: open folders, tick folders or files.
        self.chosen = {}  # path -> (is_folder, bytes or None)
        self.chosen_for = {}  # serial -> what was ticked on that phone
        self.reading = set()  # (serial, path) being read now
        self.listings = {}  # path -> entries, read once per phone
        self.listed_for = None
        self.browse_path = ""
        self.browser_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        bar = Gtk.Box(spacing=8)
        self.up = button("‹ Up", lambda: self.open_path(PurePosixPath(self.browse_path).parent.as_posix()))
        crumbs = label("", "heading", wrap=False)
        crumbs.set_hexpand(True)
        crumbs.set_ellipsize(Pango.EllipsizeMode.START)
        self.crumbs = text_value(crumbs)
        self.reread = button("Read again", lambda: self.open_path(self.browse_path, again=True))
        bar.append(self.up)
        bar.append(crumbs)
        bar.append(self.reread)
        self.browser_box.append(bar)
        self.entry_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.entry_list.add_css_class("boxed-list")
        self.entry_list.connect("row-activated", self.activate_entry)
        entries = Gtk.ScrolledWindow(
            min_content_height=230, max_content_height=320, propagate_natural_height=True
        )
        entries.set_child(self.entry_list)
        self.browser_box.append(entries)
        row = Gtk.Box(spacing=8)
        selected = label("", dim=True)
        selected.set_hexpand(True)
        self.selected = text_value(selected)
        self.clear_button = button("Untick all", self.clear_chosen)
        row.append(selected)
        row.append(self.clear_button)
        self.browser_box.append(row)
        data.append(self.browser_box)
        extras = Gtk.Box(spacing=14)
        extras.append(label("Also move:", wrap=False))
        self.extras = {}
        for key, text in EXTRAS:
            check = Gtk.CheckButton(label=text, active=True)
            check.connect("toggled", lambda *_: self.invalidate())
            extras.append(check)
            self.extras[key] = check
        data.append(extras)
        where = label("", dim=True)
        self.where = text_value(where)
        data.append(where)

        # 3  Transfer
        run = section(page, "3   Transfer")
        run.set_vexpand(True)
        controls = Gtk.Box(spacing=10)
        self.go = button("Transfer", self.transfer, "suggested-action")
        self.go.add_css_class("transfer")
        self.go.set_sensitive(False)
        self.cancel = button("Stop", self.request_stop)
        self.cancel.set_sensitive(False)
        self.cancel.set_valign(Gtk.Align.CENTER)
        controls.append(self.go)
        controls.append(self.cancel)
        run.append(controls)
        phase = label("", "phase")
        self.phase = text_value(phase)
        run.append(phase)
        self.progress = Gtk.ProgressBar()
        run.append(self.progress)
        stats = label("", dim=True)
        self.transfer_status = text_value(stats)
        run.append(stats)
        summary = label("Connect both phones. TRANSLTR picks the Samsung as the source.")
        summary.set_selectable(True)
        self.summary = text_value(summary)
        run.append(summary)
        self.log = Gtk.TextView(
            editable=False, cursor_visible=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR
        )
        scroller = Gtk.ScrolledWindow(vexpand=True, min_content_height=90)
        scroller.set_child(self.log)
        run.append(scroller)

        # More, and the hidden advanced tools
        more = Gtk.Box(spacing=8)
        self.apps = button("Apps…", self.list_apps)
        self.structured = button("Contacts, messages & more…", self.structured_dialog)
        self.checklist = button(
            "Leaving Google: checklist", lambda: inform(self.window, "Before you leave the S24", CHECKLIST)
        )
        # TRANSCRIBR: phone-to-file backups, in a window of its own.
        self.transcribr = None
        self.transcribr_busy = False
        self.backups = button("TRANSCRIBR: back up to a file…", self.open_transcribr)
        for w in (self.apps, self.structured, self.checklist, self.backups):
            more.append(w)
        spacer = Gtk.Box(hexpand=True)
        more.append(spacer)
        self.advanced_toggle = Gtk.ToggleButton(label="Advanced")
        self.advanced_toggle.connect("toggled", lambda b: self.advanced.set_reveal_child(b.get_active()))
        more.append(self.advanced_toggle)
        footer.append(more)

        self.advanced = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        adv = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        adv.add_css_class("card")
        self.advanced.set_child(adv)
        footer.append(self.advanced)
        loc = Gtk.Box(spacing=6)
        self.location_label = label("", wrap=False)
        loc.append(self.location_label)
        self.entry = Gtk.Entry(hexpand=True)
        self.parent = text_value(self.entry)
        self.entry.connect("changed", lambda *_: (self.invalidate(), self.show_where()))
        self.browse = button("Browse…", self.browse_dir)
        loc.append(self.entry)
        loc.append(self.browse)
        adv.append(loc)
        modes = Gtk.Box(spacing=12)
        self.layouts = []
        first = None
        for text, value in (
            ("Resumable, original folders (recommended)", "resume"),
            ("Folder copy, standard folders", "media"),
            ("Folder copy, one Download folder", "staged"),
        ):
            radio = Gtk.CheckButton(label=text, active=value == "resume")
            radio.mode = value
            if first:
                radio.set_group(first)
            first = first or radio
            radio.connect("toggled", lambda *_: self.invalidate())
            modes.append(radio)
            self.layouts.append(radio)
        adv.append(modes)
        self.layout = Value(
            lambda: next(r.mode for r in self.layouts if r.get_active()),
            lambda v: next(r for r in self.layouts if r.mode == v).set_active(True),
        )
        self.reconnect_check = Gtk.CheckButton(
            label="Carry on automatically when a cable is unplugged and the same phone returns", active=True
        )
        self.auto_reconnect = Value(self.reconnect_check.get_active, self.reconnect_check.set_active)
        adv.append(self.reconnect_check)
        tools = Gtk.Box(spacing=6)
        self.pre = button("Check only", self.preflight)
        self.source_resume = button("Resume a backup…", self.source_resume_dialog)
        self.resume = button("Resume a restore…", self.resume_dialog)
        self.recovery = button("Restore a backup (folder copy)…", self.restore_backup)
        for w in (self.pre, self.source_resume, self.resume, self.recovery):
            tools.append(w)
        adv.append(tools)
        self.show_message("Connect the phones to see what is on the old one.")
        self.show_chosen()
        self.set_vault(vault)
        window.present()
        GLib.timeout_add(100, self.poll)
        self.locked = locked
        if locked:
            # Waiting for the vault: nothing can start until it is unlocked.
            self.set_busy(True)
            self.phase.set("Unlock your vault to begin")
            self.where.set("Your backups go into the encrypted vault once it is unlocked.")
            self.status.set("TRANSLTR looks for phones once the vault is unlocked.")
            self.summary.set(
                "TRANSLTR keeps the backup of your phone in an encrypted vault on this computer."
            )
        else:
            GLib.timeout_add(50, self._scan_once)

    def set_vault(self, vault):
        """Use this vault (None means unencrypted backups in a folder you choose)."""
        self.vault = vault
        self.location_label.set_text(
            "Encrypted vault workspace:" if vault else "Backup folder (not encrypted):"
        )
        self.entry.set_text(str(vault.data if vault else Path.home()))
        self.entry.set_editable(not vault)
        self.browse.set_sensitive(not vault and not self.busy)
        self.show_where()

    def unlocked(self, vault):
        """The vault is open: enable everything and look for phones."""
        self.locked = False
        self.set_vault(vault)
        self.set_busy(False)
        self.phase.set("")
        self.summary.set("Connect both phones. TRANSLTR picks the Samsung as the source.")
        self.scan()

    # ------------------------------------------------------------ helpers

    def _choice(self, dropdown):
        def get():
            item = dropdown.get_selected_item()
            return item.get_string() if item is not None else ""

        def set(text):
            model = dropdown.get_model()
            names = [model.get_string(i) for i in range(model.get_n_items())]
            dropdown.set_selected(names.index(text) if text in names else Gtk.INVALID_LIST_POSITION)

        return Value(get, set)

    def _scan_once(self):
        self.scan()
        return False

    def after(self, ms, action):
        GLib.timeout_add(ms, lambda: (action(), False)[1])

    def logline(self, s):
        buf = self.log.get_buffer()
        buf.insert(buf.get_end_iter(), s + "\n")
        self.log.scroll_to_mark(buf.get_insert(), 0, False, 0, 0)

    def log_text(self):
        buf = self.log.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def show_where(self):
        if self.vault:
            self.where.set(
                f"Backups are kept, encrypted, in your vault ({getattr(self.vault, 'cipher', self.parent.get())})."
            )
        else:
            self.where.set(f"Backups are kept in {self.parent.get()} (not encrypted).")

    def ready_for(self, action):
        """Actions wait for a running transfer. A background phone check is read-only, so it never blocks."""
        return not self.busy and not self.transcribr_busy

    def open_transcribr(self):
        """Show the TRANSCRIBR window, making it the first time."""
        if self.transcribr is None:
            # Imported here because that module uses this one's dialogs and widgets.
            from transcribr_window import TranscribrWindow

            self.transcribr = TranscribrWindow(self)
        else:
            self.transcribr.refresh_phones()
            self.transcribr.window.present()

    def pair(self):
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        return (a, b) if a and b and a != b else (None, None)

    def invalidate(self):
        self.plan = None
        self.go.set_sensitive(bool(self.pair()[0]) and not self.busy)

    def checked_path(self, path):
        if not self.vault:
            return path
        try:
            return self.vault.guard(path)
        except (VaultError, OSError) as e:
            error(self.window, "Encrypted vault", str(e))
            return None

    def browse_dir(self):
        if self.vault:
            return
        p = pick_folder(self.window, "Choose a backup folder", self.parent.get())
        if p:
            self.parent.set(p)

    def swap(self):
        if self.busy:
            return
        a, b = self.source.get(), self.target.get()
        self._updating = True
        self.source.set(b)
        self.target.set(a)
        self._updating = False
        self.remember_selection()

    # ------------------------------------------------------------ choosing what to move

    def phone_changed(self, serial):
        """A different source phone: show its storage, with whatever was ticked on it before."""
        if self.listed_for:
            self.chosen_for[self.listed_for] = dict(self.chosen)
        self.listed_for = serial
        self.listings.clear()
        self.chosen.clear()
        self.chosen.update(self.chosen_for.get(serial, {}))
        self.open_path("")

    def open_path(self, path, again=False):
        path = "" if path in (".", "") else path
        self.browse_path = path
        self.crumbs.set("Phone storage" + (" › " + path.replace("/", " › ") if path else ""))
        self.up.set_sensitive(bool(path) and not self.busy)
        if again:
            self.listings.pop(path, None)
        if path in self.listings:
            self.fill_entries(path)
            return
        self.show_message("Reading the phone…")
        serial = self.listed_for
        self.reading.add((serial, path))

        def job():
            try:
                self.q.put(("entries", (serial, path, phone_entries(self.adb, serial, path))))
            except Exception as e:
                self.q.put(("entries", (serial, path, None)))
                self.q.put(("log", "Could not read the phone's storage: " + str(e).split("\n")[0]))

        run_in_background(job)

    def show_message(self, text):
        while (row := self.entry_list.get_row_at_index(0)) is not None:
            self.entry_list.remove(row)
        self.entry_list.append(label(text, dim=True))

    def covering(self, path):
        """The chosen folder that already includes this path, if any."""
        return next((c for c in self.chosen if path.startswith(c + "/")), None)

    def fill_entries(self, path):
        entries = self.listings[path]
        while (row := self.entry_list.get_row_at_index(0)) is not None:
            self.entry_list.remove(row)
        if not entries:
            self.entry_list.append(label("Nothing here.", dim=True))
        covered = self.covering(path + "/x") if path else None
        for rel, folder, size in entries:
            row = Gtk.ListBoxRow(activatable=True)
            row.path, row.folder, row.size = rel, folder, size
            line = Gtk.Box(spacing=10, margin_top=3, margin_bottom=3, margin_start=6, margin_end=10)
            row.check = Gtk.CheckButton(active=rel in self.chosen or bool(covered))
            row.check.set_sensitive(not covered and not self.busy)
            row.check.connect("toggled", lambda c, r=row: self.toggle_entry(r, c.get_active()))
            icon = Gtk.Image.new_from_icon_name("folder" if folder else "text-x-generic")
            name = label(PurePosixPath(rel).name + ("  ›" if folder else ""), wrap=False)
            name.set_hexpand(True)
            name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            line.append(row.check)
            line.append(icon)
            line.append(name)
            line.append(label(gib(size) if size is not None else "", dim=True, wrap=False))
            row.set_child(line)
            if folder:
                row.set_tooltip_text("Click to open; tick to copy all of it")
            self.entry_list.append(row)
        self.show_chosen()

    def activate_entry(self, _list, row):
        if row.folder:
            self.open_path(row.path)
        elif row.check.get_sensitive():
            row.check.set_active(not row.check.get_active())

    def toggle_entry(self, row, active):
        if active:
            # A chosen folder includes everything inside it.
            for c in [c for c in self.chosen if c.startswith(row.path + "/")]:
                del self.chosen[c]
            self.chosen[row.path] = (row.folder, row.size)
        else:
            self.chosen.pop(row.path, None)
        self.invalidate()
        self.show_chosen()

    def choose(self, paths):
        """Tick exactly these folders or files (as if ticked in the browser)."""
        self.chosen = {p: (True, None) for p in paths}
        if self.browse_path in self.listings:
            self.fill_entries(self.browse_path)
        self.invalidate()
        self.show_chosen()

    def clear_chosen(self):
        self.chosen.clear()
        if self.browse_path in self.listings:
            self.fill_entries(self.browse_path)
        self.invalidate()
        self.show_chosen()

    def show_chosen(self):
        if not self.chosen:
            self.selected.set(
                "Nothing ticked yet. Tick the folders and files to copy; click a folder to open it."
            )
            return
        names = sorted(self.chosen, key=str.casefold)
        shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
        sizes = [size for _, size in self.chosen.values()]
        total = "" if None in sizes else f" · about {gib(sum(sizes))}"
        self.selected.set(f"Ticked: {shown}{total}")

    def standard_choices(self):
        """When the phone's storage can't be read: offer the usual folders. They are only
        ticked when nothing else is, so the person's own choices are never changed."""
        self.listings[""] = [(f, True, None) for f in FOLDERS]
        if not self.chosen:
            for f in DEFAULT_FOLDERS:
                self.chosen[f] = (True, None)
        if self.browse_path == "":
            self.fill_entries("")
        self.invalidate()

    # ------------------------------------------------------------ devices

    def scan(self):
        if self.busy or self.scanning:
            return
        self.scanning = True
        self.refresh.set_sensitive(False)

        def job():
            try:
                self.q.put(("devices", self.adb.discover()))
            except Exception as e:
                self.q.put(("scanerror", str(e)))

        run_in_background(job)

    def remember_selection(self, dropdown=None, *_):
        if self._updating:
            return
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        if a and a == b:
            # The same phone in both: the other box takes the phone this one had.
            old_src, old_dst = self.remembered_pair
            self._updating = True
            if dropdown is self.dst:
                self.source.set({v: k for k, v in self.labels.items()}.get(old_dst, ""))
            else:
                self.target.set({v: k for k, v in self.labels.items()}.get(old_src, ""))
            self._updating = False
        source = self.labels.get(self.source.get())
        if source and source != self.listed_for and not self.busy:
            self.phone_changed(source)
        self.remembered_pair = (
            self.labels.get(self.source.get()) or self.remembered_pair[0],
            self.labels.get(self.target.get()) or self.remembered_pair[1],
        )
        self.invalidate()

    def update_devices(self, devices):
        # The remembered choice is the truth; the drop-downs only show it. (A drop-down
        # that loses its phone for a moment jumps to the first one, which once made
        # From and To the same phone.)
        old_pair = self.remembered_pair
        old = {(d.serial, d.state, d.model, d.manufacturer) for d in self.devices}
        self.devices = devices
        if old != {(d.serial, d.state, d.model, d.manufacturer) for d in devices}:
            self.plan = None
        self.labels = {
            f"{d.label} [{d.serial}]": d.serial
            for d in devices
            if d.ready and sum(x.serial == d.serial for x in devices) == 1
        }
        reverse = {v: k for k, v in self.labels.items()}
        if not self.initialized and len(self.labels) >= 2:
            auto = default_pair(devices)
            if all(s in reverse for s in auto):
                old_pair = auto
                self.initialized = True
        ready_serials = list(reverse)
        src, dst = old_pair
        # A chosen phone that drops out stays chosen: its box shows nothing until it
        # comes back, and the other phone never moves into it.
        if not src:
            src = default_pair(devices)[0] or next((x for x in ready_serials if x != dst), None)
        if not dst or dst == src:
            auto = default_pair(devices)[1]
            dst = auto if auto and auto != src else next((x for x in ready_serials if x != src), None)
        old_pair = (src, dst)
        self.remembered_pair = old_pair
        names = list(self.labels)
        self._updating = True
        for dropdown, serial in ((self.src, old_pair[0]), (self.dst, old_pair[1])):
            current = [dropdown.get_model().get_string(i) for i in range(dropdown.get_model().get_n_items())]
            if current != names:
                dropdown.set_model(Gtk.StringList.new(names))
            wanted = reverse.get(serial, "")
            dropdown.set_selected(names.index(wanted) if wanted in names else Gtk.INVALID_LIST_POSITION)
        self._updating = False
        ready = len(self.labels)
        if not devices:
            self.status.set("No phones found. Plug both in with USB debugging on (see How to connect).")
        elif ready < 2:
            self.status.set(f"{len(devices)} phone(s) found, {ready} ready. Both need to be ready.")
        else:
            self.status.set("Both phones ready. Check From and To, then press Transfer.")
        self.device_detail.set("\n".join(f"{d.label}: {d.detail}" for d in devices if not d.ready))
        self.pre.set_sensitive(ready >= 2 and not self.busy)
        source = self.labels.get(self.source.get())
        if source and source != self.listed_for and not self.busy:
            self.phone_changed(source)
        elif source and "" not in self.listings and not self.busy and (source, "") not in self.reading:
            self.open_path(self.browse_path if self.browse_path in self.listings else "")  # it's back
        self.invalidate()

    def set_busy(self, value):
        self.busy = value
        for w in (
            [self.browser_box]
            + list(self.extras.values())
            + self.layouts
            + [
                self.reconnect_check,
                self.browse,
                self.pre,
                self.refresh,
                self.swap_button,
                self.apps,
                self.recovery,
                self.structured,
                self.resume,
                self.source_resume,
                self.src,
                self.dst,
            ]
        ):
            w.set_sensitive(not value)
        if self.vault:
            self.browse.set_sensitive(False)
        self.cancel.set_sensitive(False)
        if value:
            self.go.set_sensitive(False)
            self.progress.set_fraction(0)
            self.transfer_status.set("")
        else:
            self.invalidate()

    def begin(self, message):
        self.set_busy(True)
        self.stop.clear()
        self.cancel.set_sensitive(True)
        self.summary.set(message)

    def recovery_options(self):
        return dict(
            enabled=self.auto_reconnect.get(), stop=self.stop.is_set, report=lambda s: self.q.put(("log", s))
        )

    # ------------------------------------------------------------ transfer

    def preflight(self):
        if not self.ready_for(self.preflight):
            return
        a, b = self.pair()
        if not a:
            error(self.window, "Choose phones", "Choose two different ready phones.")
            self.auto_start = False
            return
        folders = list(self.chosen)
        if not folders:
            error(self.window, "Nothing ticked", "Tick at least one folder or file to copy.")
            self.auto_start = False
            return
        parent = self.checked_path(self.parent.get())
        if not parent:
            self.auto_start = False
            return
        self.initialized = True
        self.invalidate()
        self.set_busy(True)
        self.phase.set("Checking both phones…")
        self.summary.set("Checking the phones, measuring what to copy and checking free space…")

        def job():
            try:
                plan = prepare(self.adb, a, b, folders, parent)
                for serial in (a, b):
                    check_tools(self.adb, serial)
                self.q.put(("plan", plan))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def transfer(self):
        """The one button: offer to finish an interrupted transfer, else check and start."""
        if not self.ready_for(self.transfer):
            return
        a, b = self.pair()
        if not a:
            error(self.window, "Choose phones", "Choose two different ready phones.")
            return
        parent = self.checked_path(self.parent.get())
        if not parent:
            return
        found = unfinished(parent, a, b)
        if found and confirm(
            self.window,
            "Unfinished transfer",
            f"An earlier transfer between these phones did not finish ({found['when']}).\n\n"
            "Continue it? It carries on with the folders ticked then; files already copied and checked "
            "are not copied again.\nChoose No to start a new transfer.",
        ):
            return self.continue_transfer(found)
        if not self.chosen and not self.extras_chosen():
            error(self.window, "Nothing ticked", "Tick at least one folder, file or kind of data to move.")
            return
        if not self.chosen:
            src = next(d for d in self.devices if d.serial == a)
            dst = next(d for d in self.devices if d.serial == b)
            if confirm(
                self.window,
                "Start the transfer?",
                f"Copy your {self.extras_text()} from {src.label} to {dst.label}. "
                "Nothing on either phone is changed or deleted; records already on the new phone are not copied twice.",
            ):
                self.begin("Transferring…")
                self.run_phases(src, dst, None, None, files=False)
            return
        self.auto_start = True
        self.preflight()

    def extras_chosen(self):
        return [k for k, check in self.extras.items() if check.get_active()]

    def extras_text(self):
        names = [text.lower() for key, text in EXTRAS if key in self.extras_chosen()]
        return ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1] if names else ""

    def continue_transfer(self, found):
        a, b = self.pair()
        src = next(d for d in self.devices if d.serial == a)
        dst = next(d for d in self.devices if d.serial == b)
        self.begin("Continuing the unfinished transfer…")
        self.run_phases(
            src, dst, found["backup"], found.get("journal"), backup_done=found["kind"] != "source"
        )

    def start(self):
        p = self.plan
        if not p or self.busy:
            return
        if not self.checked_path(p.parent):
            return
        layout = self.layout.get()
        location = {
            "resume": "the same folders they are in now (Camera, Music, Downloads…)",
            "media": "new Migration folders inside its usual folders",
            "staged": "one new folder in Downloads",
        }[layout]
        if not confirm(
            self.window,
            "Start the transfer?",
            f"Copy about {gib(p.size)} from {p.source.label} to {p.target.label}.\n\n"
            f"Files go into {location}. Nothing on the {p.source.label} is changed or deleted, "
            "and nothing already on the new phone is overwritten: if a different file has the same name, "
            'the copy is saved alongside it as "name (2)".\n\n'
            + (f"Then your {self.extras_text()} are copied too.\n\n" if self.extras_chosen() else "")
            + "Keep both phones plugged in and unlocked. If a cable comes out, plug it back in and it carries on.",
        ):
            self.phase.set("")
            return
        self.begin("Transferring…")
        if layout == "resume":
            self.run_phases(p.source, p.target, None, None, plan=p)
            return
        self.phase.set("Copying folders and reading them back to check them")

        def job():
            try:
                log = lambda s: self.q.put(("log", s))
                prog = lambda n, t: self.q.put(("progress", (n, t)))
                self.q.put(("complete", execute(self.adb, p, log, self.stop.is_set, prog, layout=layout)))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def run_phases(self, src, dst, backup, journal, backup_done=False, plan=None, files=True):
        """Files: back up the source into the vault, then restore to the destination.
        Then contacts, call history, calendars, text messages and apps, phone to phone."""
        options = self.recovery_options()
        extras = self.extras_chosen()
        parent = self.checked_path(self.parent.get())
        log = lambda s: self.q.put(("log", s))
        prog = lambda n, t: self.q.put(("progress", (n, t)))
        tele = lambda data: self.q.put(("telemetry", data))
        steps = (2 if files else 0) + (1 if extras else 0)

        def job():
            outcome = {"files": None, "extras": {}, "apps": None}
            try:
                if files:
                    folder = backup
                    if not backup_done:
                        self.q.put(
                            ("phase", f"Step 1 of {steps} · Copying from the {src.label} to this computer")
                        )
                        phase_ready(self.adb, identity(src), **options)
                        result = journalled(
                            lambda session, created: source_backup(
                                self.adb,
                                src.serial,
                                plan.parent if plan else None,
                                plan.folders if plan else (),
                                plan.missing if plan else (),
                                session=session,
                                report=log,
                                progress=prog,
                                stop=self.stop.is_set,
                                telemetry=tele,
                                on_created=created,
                            ),
                            self.adb,
                            identity(src),
                            session=backup,
                            **options,
                        )
                        folder = result["backup"]
                        if result.get("not_included"):
                            self.q.put(("notincluded", len(result["not_included"])))
                    prog(0, 1)
                    self.q.put(
                        ("phase", f"Step 2 of {steps} · Copying to the {dst.label} and checking every file")
                    )
                    phase_ready(self.adb, identity(dst), **options)
                    outcome["files"] = journalled(
                        lambda session, created: resume_restore(
                            self.adb,
                            dst.serial,
                            folder,
                            session=session,
                            report=log,
                            progress=prog,
                            stop=self.stop.is_set,
                            telemetry=tele,
                            on_created=created,
                        ),
                        self.adb,
                        identity(dst),
                        session=journal,
                        **options,
                    )
                try:  # an earlier message copy that was cut short: put the SMS app back first
                    texts.recover(self.adb, dst.serial, log)
                except Exception as e:
                    log(str(e))
                if extras:
                    self.q.put(("phase", f"Step {steps} of {steps} · Copying your {self.extras_text()}"))
                    prog(0, 1)
                    phase_ready(self.adb, identity(src), **options)
                    phase_ready(self.adb, identity(dst), **options)
                    personal = [k for k in extras if k != "apps"]
                    outcome["extras"] = copy_personal(
                        self.adb, src.serial, dst.serial, personal, report=log, stop=self.stop.is_set
                    )
                    if "apps" in extras and not self.stop.is_set():
                        try:
                            missing = sorted(
                                packages(self.adb, src.serial, True) - packages(self.adb, dst.serial)
                            )
                            log(f"Apps: {len(missing)} on the old phone that the new one doesn't have.")
                            outcome["apps"] = {"results": {}}
                            if missing:
                                outcome["apps"] = transfer_apps(
                                    self.adb,
                                    src.serial,
                                    dst.serial,
                                    missing,
                                    parent,
                                    log,
                                    prog,
                                    self.stop.is_set,
                                )
                        except Exception as e:  # reported; the files and other data are already done
                            log("Apps: not copied — " + str(e).split("\n")[0])
                            outcome["apps"] = {"results": {}, "error": str(e).split("\n")[0]}
                self.q.put(("everythingdone", outcome))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    # ------------------------------------------------------------ apps

    def list_apps(self):
        if not self.ready_for(self.list_apps):
            return
        a, b = self.pair()
        if not a:
            error(self.window, "Choose phones", "Choose two different ready phones.")
            return
        temp_root = self.checked_path(self.parent.get())
        if not temp_root:
            return
        tool = find_tool()
        self.begin(
            "Reading installed app names and icons…"
            if tool
            else "Reading the app list (optional aapt2 not found)…"
        )

        def job():
            try:
                self.adb.require_pair(a, b)
                available = sorted(packages(self.adb, a, True) - packages(self.adb, b))
                info = metadata(
                    self.adb,
                    a,
                    available,
                    tool=tool,
                    report=lambda x: self.q.put(("log", x)),
                    stop=self.stop.is_set,
                    temp_root=temp_root if self.vault else None,
                )
                self.q.put(("appchoices", (a, b, info)))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def choose_apps(self, a, b, available):
        self.set_busy(False)
        if not available:
            inform(self.window, "Apps", "Every third-party app on the source is already on the destination.")
            self.after(100, self.scan)
            return
        win, box = _dialog(self.window, "Choose apps to copy", 680)
        win.set_default_size(680, 520)
        box.append(
            label(
                "Choose apps to install on the new phone. Nothing is selected to begin with. Only the apps are copied, "
                "not their data or sign-ins. Leave out Google and Samsung apps you no longer want; some apps need "
                "Google services and may not work on iodéOS."
            )
        )
        # Tick boxes, not list selection: nothing may be chosen until the user ticks it.
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        listbox.connect("row-activated", lambda _l, row: row.check.set_active(not row.check.get_active()))
        for info in available:
            row = Gtk.ListBoxRow(activatable=True)
            row.package = info.package
            line = Gtk.Box(spacing=10, margin_top=4, margin_bottom=4, margin_start=6, margin_end=6)
            row.check = Gtk.CheckButton()
            line.append(row.check)
            image = Gtk.Image.new_from_icon_name("application-x-executable")
            if info.icon:
                try:
                    image = Gtk.Image.new_from_paintable(
                        Gdk.Texture.new_from_bytes(GLib.Bytes.new(info.icon))
                    )
                except GLib.Error:
                    pass
            image.set_pixel_size(32)
            line.append(image)
            names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            names.append(label(info.label, wrap=False))
            extra = [x for x in (info.package if info.label != info.package else "", info.note) if x]
            if extra:
                names.append(label(" · ".join(extra), dim=True, wrap=False))
            line.append(names)
            row.set_child(line)
            listbox.append(row)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(listbox)
        box.append(scroller)

        def submit():
            chosen = [r.package for r in list_rows(listbox) if r.check.get_active()]
            if not chosen:
                return
            if not confirm(
                win,
                "Install these apps?",
                f"Install {len(chosen)} app(s) on the new phone? Apps already there are skipped. No app data is copied.",
            ):
                return
            parent = self.checked_path(self.parent.get())
            if not parent:
                return
            win.destroy()
            self.app_chooser = None
            self.begin("Installing apps…")

            def job():
                try:
                    result = transfer_apps(
                        self.adb,
                        a,
                        b,
                        chosen,
                        parent,
                        lambda x: self.q.put(("log", x)),
                        lambda n, t: self.q.put(("progress", (n, t))),
                        self.stop.is_set,
                    )
                    self.q.put(("appdone", result))
                except Exception as e:
                    self.q.put(("error", str(e)))

            run_in_background(job)

        install = button("Install selected apps", submit, "suggested-action")
        install.set_halign(Gtk.Align.END)
        box.append(install)
        win.connect("close-request", lambda *_: (self.after(100, self.scan), False)[1])
        self.app_chooser = SimpleNamespace(window=win, list=listbox, install=install)
        win.present()

    # ------------------------------------------------------------ personal data

    def structured_dialog(self):
        if not self.ready_for(self.structured_dialog):
            return
        a, b = self.pair()
        if not a:
            error(self.window, "Choose phones", "Choose two different ready phones.")
            return
        win, box = _dialog(self.window, "Contacts, messages and app backups", 760)
        box.append(
            label(
                "Export on the old phone first; TRANSLTR then copies the export over USB and checks it. You import it on "
                "the new phone yourself. TRANSLTR never changes either phone's databases."
            )
        )
        keys = [k for k in ADAPTERS if not k.startswith("companion_")]
        choice = Gtk.DropDown.new_from_strings([ADAPTERS[k].label for k in keys])
        choice.set_halign(Gtk.Align.START)
        box.append(choice)
        instruction = label("")
        instruction.set_selectable(True)
        box.append(instruction)

        def update(*_):
            adapter = ADAPTERS[keys[choice.get_selected()]]
            instruction.set_text(
                "On the old phone: "
                + adapter.export
                + "\n\nOn the new phone: "
                + adapter.restore
                + "\n\nMore help: "
                + adapter.upstream
            )

        choice.connect("notify::selected", update)
        update()

        def find():
            key = keys[choice.get_selected()]
            win.destroy()
            self.data_dialog = None
            self.invalidate()
            self.set_busy(True)

            def job():
                try:
                    self.adb.require_pair(a, b)
                    self.q.put(("exportchoices", (a, b, key, list_exports(self.adb, a, key))))
                except Exception as e:
                    self.q.put(("error", str(e)))

            run_in_background(job)

        find_button = button("Find exports in the old phone's Download folder", find, "suggested-action")
        compare_messages_button = button(
            "Compare SMS/MMS exports from before and after importing",
            lambda: self.compare_message_dialog(win),
        )
        compare_personal_button = button(
            "Compare contacts, calendar or call exports from before and after importing",
            lambda: self.compare_personal_dialog(win, keys[choice.get_selected()]),
        )
        whatsapp = button(
            "WhatsApp",
            lambda: inform(
                win,
                "WhatsApp — its own transfer",
                "Use WhatsApp’s built-in Android-to-Android chat transfer: start it on the old phone and scan the "
                "QR code on the new one. TRANSLTR does not read or restore WhatsApp data. Keep the old phone until "
                "your chats and media are on the new one.\n\nhttps://faq.whatsapp.com/209942271778103/",
            ),
        )
        for w in (find_button, compare_messages_button, compare_personal_button, whatsapp):
            w.set_halign(Gtk.Align.START)
            box.append(w)
        self.data_dialog = SimpleNamespace(
            window=win,
            choice=choice,
            keys=keys,
            find=find_button,
            compare_messages=compare_messages_button,
            compare_personal=compare_personal_button,
        )
        win.present()

    def compare_personal_dialog(self, w, key):
        if key not in ("contacts", "calendar", "calls"):
            inform(w, "Choose a data type", "Choose contacts, calendar or call history in the list first.")
            return
        before = pick_file(w, "Choose the original export from the old phone", self.parent.get())
        before = before and self.checked_path(before)
        if not before:
            return
        after = pick_file(w, "Choose a fresh export made on the new phone after importing", self.parent.get())
        after = after and self.checked_path(after)
        if not after:
            return
        w.destroy()
        self.data_dialog = None
        self.set_busy(True)
        self.summary.set("Comparing the exports…")

        def job():
            try:
                self.q.put(("personalcompare", compare_exports(key, before, after)))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def compare_message_dialog(self, w):
        zips = ("ZIP archives", ["*.zip"])
        before = pick_file(w, "Choose the message export from the old phone", self.parent.get(), zips)
        before = before and self.checked_path(before)
        if not before:
            return
        after = pick_file(w, "Choose a fresh message export made on the new phone", self.parent.get(), zips)
        after = after and self.checked_path(after)
        if not after:
            return
        if Path(before).resolve() == Path(after).resolve():
            error(
                w,
                "Choose two different exports",
                "Choose a fresh export from the new phone, not the original.",
            )
            return
        w.destroy()
        self.data_dialog = None
        self.set_busy(True)
        self.summary.set("Comparing the message exports…")

        def job():
            try:
                self.q.put(("messagecompare", compare_messages(before, after)))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def choose_export(self, a, b, key, names):
        self.set_busy(False)
        if not names:
            inform(
                self.window,
                "No exports found",
                "No matching files in the old phone's Download folder. Finish the export on the phone, then try again.",
            )
            return
        win, box = _dialog(self.window, "Choose the export", 700)
        win.set_default_size(700, 440)
        box.append(
            label(
                ADAPTERS[key].label
                + ": choose the export you made. The list only matches file types, so check the name."
            )
        )
        # Radio buttons, not list selection: nothing is chosen until the user picks one.
        listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        listbox.add_css_class("boxed-list")
        listbox.connect("row-activated", lambda _l, row: row.check.set_active(True))
        group = None
        for name in names:
            row = Gtk.ListBoxRow(activatable=True)
            row.export = name
            row.check = Gtk.CheckButton(label=name)
            if group:
                row.check.set_group(group)
            group = group or row.check
            row.set_child(row.check)
            listbox.append(row)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(listbox)
        box.append(scroller)

        def submit():
            row = next((r for r in list_rows(listbox) if r.check.get_active()), None)
            if row is None:
                return
            name = row.export
            if not confirm(
                win,
                "Copy this export?",
                f"Copy {name} to the new phone? A private copy stays in your vault; you import it on the phone "
                "afterwards. Nothing already there is replaced.",
            ):
                return
            parent = self.checked_path(self.parent.get())
            if not parent:
                return
            win.destroy()
            self.export_chooser = None
            self.begin("Copying the export…")

            def job():
                try:
                    result = transfer_export(
                        self.adb,
                        a,
                        b,
                        key,
                        name,
                        parent,
                        lambda x: self.q.put(("log", x)),
                        lambda n, t: self.q.put(("progress", (n, t))),
                        self.stop.is_set,
                    )
                    self.q.put(("exportdone", result))
                except Exception as e:
                    self.q.put(("error", str(e)))

            run_in_background(job)

        copy = button("Copy and check this export", submit, "suggested-action")
        copy.set_halign(Gtk.Align.END)
        box.append(copy)
        self.export_chooser = SimpleNamespace(window=win, list=listbox, copy=copy)
        win.present()

    # ------------------------------------------------------------ advanced recovery

    def restore_backup(self):
        if not self.ready_for(self.restore_backup):
            return
        b = self.labels.get(self.target.get())
        if not b:
            error(self.window, "Choose the new phone", "Choose a ready destination phone.")
            return
        path = pick_folder(self.window, "Choose a complete TRANSLTR backup", self.parent.get())
        path = path and self.checked_path(path)
        if not path:
            return
        layout = self.layout.get()
        location = (
            "new folders inside its usual folders"
            if layout in ("media", "resume")
            else "one new Download folder"
        )
        if not confirm(
            self.window,
            "Restore this backup?",
            f"Restore the backup to {b}, into {location}? Earlier partial copies are left alone.",
        ):
            return
        self.invalidate()
        self.begin("Restoring the backup…")

        def job():
            try:
                result = recover(
                    self.adb,
                    b,
                    path,
                    lambda x: self.q.put(("log", x)),
                    lambda n, t: self.q.put(("progress", (n, t))),
                    self.stop.is_set,
                    layout=("media" if layout == "resume" else layout),
                )
                self.q.put(("complete", result))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def source_resume_dialog(self):
        if not self.ready_for(self.source_resume_dialog):
            return
        a = self.labels.get(self.source.get())
        if not a:
            error(self.window, "Choose the old phone", "Choose the phone the backup came from.")
            return
        path = pick_folder(self.window, "Choose the unfinished backup folder", self.parent.get())
        path = path and self.checked_path(path)
        if not path:
            return
        if not confirm(
            self.window,
            "Resume the backup?",
            f"Carry on backing up from {a} into {path}? This only reads from the phone.",
        ):
            return
        expected = identity(next(d for d in self.devices if d.serial == a))
        options = self.recovery_options()
        self.invalidate()
        self.begin("Resuming the backup…")

        def job():
            try:
                result = journalled(
                    lambda session, created: source_backup(
                        self.adb,
                        a,
                        Path(path).parent,
                        session=session,
                        report=lambda x: self.q.put(("log", x)),
                        progress=lambda n, t: self.q.put(("progress", (n, t))),
                        stop=self.stop.is_set,
                        telemetry=lambda x: self.q.put(("telemetry", x)),
                        on_created=created,
                    ),
                    self.adb,
                    expected,
                    session=path,
                    **options,
                )
                self.q.put(("backupdone", result))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    def resume_dialog(self):
        if not self.ready_for(self.resume_dialog):
            return
        b = self.labels.get(self.target.get())
        if not b:
            error(self.window, "Choose the new phone", "Choose a ready destination phone.")
            return
        path = pick_folder(self.window, "Choose a checked TRANSLTR backup", self.parent.get())
        path = path and self.checked_path(path)
        if not path:
            return
        mode = choose3(
            self.window,
            "Restore",
            "Start a new restore of this backup, or continue an earlier one?",
            yes="New restore",
            no="Continue earlier",
        )
        if mode is None:
            return
        journal = None
        if not mode:
            journal = pick_file(
                self.window,
                "Choose the restore journal (resume-….json)",
                path,
                ("Restore journals", ["resume-*.json"]),
            )
            journal = journal and self.checked_path(journal)
            if not journal:
                return
        if not confirm(
            self.window,
            "Restore to the new phone?",
            f"Restore to {b}? Files already there are checked against the backup first; any difference stops the restore.",
        ):
            return
        expected = identity(next(d for d in self.devices if d.serial == b))
        options = self.recovery_options()
        self.invalidate()
        self.begin("Restoring…")

        def job():
            try:
                result = journalled(
                    lambda session, created: resume_restore(
                        self.adb,
                        b,
                        path,
                        session,
                        lambda x: self.q.put(("log", x)),
                        lambda n, t: self.q.put(("progress", (n, t))),
                        self.stop.is_set,
                        lambda data: self.q.put(("telemetry", data)),
                        on_created=created,
                    ),
                    self.adb,
                    expected,
                    session=journal,
                    **options,
                )
                self.q.put(("resumedone", result))
            except Exception as e:
                self.q.put(("error", str(e)))

        run_in_background(job)

    # ------------------------------------------------------------ stop, close, events

    def request_stop(self):
        self.stop.set()
        self.cancel.set_sensitive(False)
        self.logline("Stopping after the current step…")

    def on_close(self, *_):
        """Returning True keeps the window open."""
        if (self.busy or self.transcribr_busy) and not self.locked:
            inform(self.window, "Still working", "Press Stop and wait for it to finish before closing.")
            return True
        if self.vault:
            try:
                self.vault.close()
            except (VaultError, OSError) as e:
                error(self.window, "The vault could not be locked", str(e))
                return True
        return False

    def finish(self, summary):
        self.set_busy(False)
        self.invalidate()
        self.summary.set(summary)
        self.after(100, self.scan)

    def poll(self):
        try:
            while True:
                kind, value = self.q.get_nowait()
                self.handle(kind, value)
        except queue.Empty:
            pass
        return True

    def handle(self, kind, value):
        if kind in ("devices", "scanerror"):
            self.scanning = False
            self.refresh.set_sensitive(not self.busy)
            if kind == "devices":
                self.update_devices(value)
            else:
                self.update_devices([])
                self.status.set(value)
            self.after(3500, self.scan)
        elif kind == "log":
            self.logline(value)
        elif kind == "progress":
            self.progress.set_fraction(min(1.0, value[0] / max(1, value[1])))
        elif kind == "telemetry":
            left = "" if not value["eta"] else f" · about {duration(value['eta'])} left"
            self.transfer_status.set(
                f"{gib(value['bytes'])} of {gib(value['total'])} · {value['rate'] / 1024**2:.1f} MiB/s{left}"
            )
        elif kind == "entries":
            serial, path, entries = value
            self.reading.discard((serial, path))
            if serial != self.listed_for:
                pass
            elif entries is None and path == "" and "" in self.listings:
                pass  # a late failure (the phone dropped out): keep what was read already
            elif entries is None and path == "" and serial not in self.labels.values():
                self.show_message("Waiting for the phone to come back, then its storage is read again…")
            elif entries is None and path == "":
                self.standard_choices()
            elif entries is None:
                self.show_message("Could not read this folder.")
            else:
                self.listings[path] = entries
                if path == self.browse_path:
                    self.fill_entries(path)
        elif kind == "phase":
            self.phase.set(value)
        elif kind == "notincluded":
            self.logline(
                f"{value} file(s) arrived on the source during the backup and were not included. "
                "Run another transfer later to bring them across."
            )
        elif kind == "appchoices":
            self.choose_apps(*value)
        elif kind == "exportchoices":
            self.choose_export(*value)
        elif kind == "backupdone":
            self.transfer_status.set("Source backup verified.")
            self.logline("Local backup: " + value["backup"])
            self.finish(
                f'Verified {value["files"]} source files. Use Resume a restore to copy them to the new phone.'
            )
        elif kind == "resumedone":
            self.transfer_status.set("Verification complete.")
            self.phase.set("Done")
            self.progress.set_fraction(1.0)
            self.logline("Resume journal: " + value["journal"])
            self.finish(
                f'Verified {value["files"]} files; {value["reused"]} reused; {value["newly_copied"]} copied.\n'
                + (
                    "Every file on the new phone matches the original and is back in its original folder."
                    if value["destination"] == "their original folders"
                    else "Every file on the new phone matches the original. Look for the folders named "
                    f'{value["destination"].split(" / ")[-1]} in Camera (DCIM), Music and the other folders you chose.'
                )
            )
        elif kind == "everythingdone":
            lines = []
            files = value["files"]
            if files:
                self.logline("Resume journal: " + files["journal"])
                lines.append(
                    f'Files: Verified {files["files"]} files; {files["reused"]} reused; {files["newly_copied"]} copied, '
                    "each back in its original folder."
                )
            for key, result in value["extras"].items():
                lines.append(f"{dict(EXTRAS)[key]}: {summary_line(result)}")
            if value["apps"] is not None:
                counts = {}
                for r in value["apps"]["results"].values():
                    counts[r["status"]] = counts.get(r["status"], 0) + 1
                if value["apps"].get("error"):
                    lines.append("Apps: not copied — " + value["apps"]["error"])
                else:
                    lines.append(
                        "Apps: "
                        + (", ".join(f"{v} {k}" for k, v in counts.items()) or "none needed")
                        + " (apps only, not their data or sign-ins)"
                    )
            blocked = [k for k, r in value["extras"].items() if r["status"] == "not copied"]
            if blocked:
                lines.append("Anything not copied can still be moved with Contacts, messages & more….")
            self.transfer_status.set("Verification complete." if files else "Done.")
            self.phase.set("Done")
            self.progress.set_fraction(1.0)
            self.finish("\n".join(lines))
        elif kind == "personalcompare":
            self.logline(value["scope"])
            self.finish(
                f'Export comparison ({value["kind"]}): {value["matching"]} matching, {value["missing"]} unmatched source, '
                f'{value["additional"]} unmatched destination. See the details below for what was compared.'
            )
        elif kind == "messagecompare":
            self.logline(value["scope"])
            self.finish(
                f'Message comparison: {value["matching"]} matching, {value["missing"]} missing, '
                f'{value["additional"]} additional. Selected fields only.'
            )
        elif kind == "exportdone":
            self.logline("Destination: " + value["destination"])
            self.logline("Local backup: " + value["backup"])
            self.logline(ADAPTERS[value["adapter"]].restore)
            self.finish("Export copied and checked. Now import it on the new phone.")
        elif kind == "appdone":
            counts = {
                k: sum(x["status"] == k for x in value["results"].values())
                for k in ("installed", "skipped", "failed", "not attempted")
            }
            self.logline("APK backup and results: " + value["backup"])
            self.finish("Apps: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
        elif kind == "plan":
            self.set_busy(False)
            self.plan = value
            self.go.set_sensitive(True)
            self.phase.set("")
            self.summary.set(
                f"About {gib(value.size)} to copy · this computer has {gib(value.host_free)} free "
                f"(needs {gib(value.host_needed)}) · new phone has {gib(value.target_free)} free. "
                f'Folders not on the old phone: {", ".join(value.missing) or "none"}.'
            )
            self.logline(f"Checked: {value.source.label} → {value.target.label}.")
            if self.auto_start:
                self.auto_start = False
                self.start()
            else:
                self.after(3500, self.scan)
        elif kind == "complete":
            self.logline(f'Local backup kept: {value["backup"]}')
            self.finish(f'Verified {value["files"]} files. Destination: {value["destination"]}')
        elif kind == "error":
            self.auto_start = False
            self.transfer_status.set("Stopped or failed; see the details below.")
            self.phase.set("Stopped")
            self.logline(value)
            self.finish(
                "Stopped. Nothing is lost: press Transfer again to carry on from where it stopped. "
                "The details below say why it stopped."
            )


CSS = b"""
.app-title { font-size: 22pt; font-weight: 800; }
.section { font-weight: 700; font-size: 12pt; margin-top: 4px; }
.phase { font-weight: 700; font-size: 13pt; }
.transfer { font-size: 14pt; font-weight: 700; padding: 10px 36px; }
.card { padding: 12px; border-radius: 10px; background-color: alpha(currentColor, 0.045); }
"""


def install_css():
    display = Gdk.Display.get_default()
    if display is None or getattr(install_css, "done", False):
        return
    # Dark by default: easier on the eyes for a long transfer.
    settings = Gtk.Settings.get_default()
    if settings is not None:
        settings.set_property("gtk-application-prefer-dark-theme", True)
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS, -1)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    install_css.done = True


# ---------------------------------------------------------------- start-up


def config_file():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "transltr" / "config.json"


def remembered_vault():
    """The vault folder used last time (only its location is stored, never the passphrase)."""
    try:
        folder = Path(json.loads(config_file().read_text())["vault"])
        return folder if (folder / "gocryptfs.conf").is_file() else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def remember_vault(folder):
    try:
        path = config_file()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(json.dumps({"vault": str(folder)}) + "\n")
    except OSError:
        pass


def open_vault(parent=None):
    """Unlock the remembered vault, or create or choose one. None means the user gave up."""
    folder = remembered_vault()
    create = False
    if folder is None:
        choice = choose3(
            parent,
            "Encrypted backups",
            "TRANSLTR keeps the backup of your phone in an encrypted vault on this computer.",
            yes="Create a new vault",
            no="Open my vault",
        )
        if choice is None:
            return None
        create = choice
        default = Path.home() / "TRANSLTR-vault"
        if (
            create
            and not default.exists()
            and confirm(
                parent,
                "New vault",
                f"Create the vault in {default}?\n\nChoose No to pick another empty folder.",
            )
        ):
            folder = default
        else:
            picked = pick_folder(
                parent,
                (
                    "Choose an empty folder for the vault (not a cloud-synced folder)"
                    if create
                    else "Choose your TRANSLTR vault folder"
                ),
                Path.home(),
            )
            if not picked:
                return None
            folder = Path(picked)
    for _attempt in range(3):
        if create:
            password = ask_secret(
                parent,
                "New vault passphrase",
                "Choose a passphrase of at least 12 characters (several words work well). It is never stored. "
                "If you lose it, the backup cannot be opened.",
            )
            if password is not None and password != ask_secret(
                parent, "Confirm passphrase", "Type it again:"
            ):
                error(parent, "Vault", "The passphrases do not match. Try again.")
                continue
        else:
            password = ask_secret(parent, "Unlock vault", f"Passphrase for the vault in {folder}:")
        if password is None:
            return None
        vault = Vault(folder)
        try:
            vault.open(password, create)
        except (VaultError, OSError) as e:
            error(parent, "Vault not opened", str(e))
            continue
        finally:
            del password
        remember_vault(vault.cipher)
        return vault
    return None


def log_path():
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "transltr" / "transltr.log"


def setup_logging():
    """Errors always land in a log file, so a closed terminal never loses them."""
    path = log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        handler = logging.FileHandler(path, encoding="utf-8")
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    def hook(kind, value, tb):
        logging.error("Unexpected error", exc_info=(kind, value, tb))
        sys.__excepthook__(kind, value, tb)
        say(f"TRANSLTR hit an unexpected error. Details are in {path}")

    sys.excepthook = hook
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    return path


def say(message):
    """A line in the terminal and the log."""
    print(message, file=sys.stderr, flush=True)
    logging.info(message)


def main():
    parser = argparse.ArgumentParser(description="TRANSLTR — move an Android phone to a new one over USB")
    parser.add_argument(
        "--unencrypted",
        action="store_true",
        help="Keep backups unencrypted (only if the disk is already encrypted)",
    )
    args = parser.parse_args()
    os.umask(0o077)
    path = setup_logging()
    say(f"TRANSLTR 0.19.0 starting. Log: {path}")
    GLib.set_prgname("transltr")
    application = Gtk.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
    state = {}

    def activate(app):
        # The window comes first, so there is always something on screen; the
        # vault prompt then appears on top of it.
        window = Gtk.ApplicationWindow(application=app)
        state["app"] = App(window, locked=True)
        GLib.idle_add(lambda: (unlock(window), False)[1])

    def unlock(window):
        if args.unencrypted:
            if confirm(
                window,
                "Backups will not be encrypted",
                "Only use this if this computer's disk is already encrypted. Continue?",
            ):
                state["app"].unlocked(None)
                return
            say("Closed: unencrypted mode was not confirmed.")
        else:
            vault = open_vault(window)
            if vault is not None:
                state["vault"] = vault
                say(f"Vault unlocked: {vault.cipher}")
                state["app"].unlocked(vault)
                return
            say("Closed: no vault was opened (the vault question was cancelled or closed).")
        window.destroy()

    application.connect("activate", activate)
    try:
        code = application.run([sys.argv[0]])
        say("TRANSLTR closed.")
        return code
    finally:
        vault = state.get("vault")
        if vault and vault.mount is not None:
            vault.close()


if __name__ == "__main__":
    raise SystemExit(main())
