# SPDX-License-Identifier: GPL-3.0-or-later
"""The TRANSCRIBR window: back a phone up into one file, or restore a phone from one.

Opened from the TRANSLTR window, which lends it the phone connection, the list
of connected phones and the unlocked vault (used as the working folder, so
nothing personal is ever on disk unencrypted while a backup or restore runs).
"""

import json
import queue
import threading
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import appdata  # noqa: E402
import desktop  # noqa: E402
import transcribr  # noqa: E402
from archive import Archive, WrongPassword  # noqa: E402
from engine import MigrationError  # noqa: E402
from source_backup import phone_entries  # noqa: E402

# The tick boxes, in order: (key, label). "files" is the phone's storage; the rest match transcribr.KINDS.
CHOICES = [
    ("files", "Files"),
    ("contacts", "Contacts"),
    ("calls", "Call history"),
    ("calendars", "Calendars"),
    ("messages", "Texts & picture messages"),
    ("apps", "Apps"),
]


def remembered_file():
    """The backup file used last time, or a sensible first suggestion."""
    try:
        return json.loads(desktop.config_file().with_name("transcribr.json").read_text())["file"]
    except (OSError, ValueError, KeyError, TypeError):
        return str(Path.home() / "TRANSCRIBR" / "phone.transcribr")


def remember_file(path):
    """Remember where the backup file is. Only its location is stored, never the password."""
    try:
        target = desktop.config_file().with_name("transcribr.json")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_text(json.dumps({"file": str(path)}) + "\n")
    except OSError:
        pass


class TranscribrWindow:
    def __init__(self, app):
        self.app = app  # the TRANSLTR window's App: its adb, devices and vault are shared
        self.q = queue.Queue()  # messages from the working thread to the window
        self.stop = threading.Event()
        self.busy = False
        self.password = None  # kept only while this window is open, so it is asked for once
        self.session = None  # the app-data server, while it is running
        self.code = None  # Seedvault's 12 words, once read from the phone
        self.summary_text = ""

        win = self.window = Gtk.Window(title="TRANSCRIBR", default_width=760, default_height=640)
        win.set_transient_for(app.window)
        win.connect("close-request", self.on_close)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for side in ("top", "bottom", "start", "end"):
            getattr(outer, f"set_margin_{side}")(18)
        win.set_child(outer)
        outer.append(desktop.label("TRANSCRIBR", "app-title"))
        outer.append(
            desktop.label(
                "Back a phone up into one encrypted file. Plug in any phone and restore it.", dim=True
            )
        )

        # Which phone.
        box = desktop.section(outer, "Phone")
        row = Gtk.Box(spacing=8)
        self.phone = Gtk.DropDown.new_from_strings([])
        self.phone.set_hexpand(True)
        row.append(self.phone)
        row.append(desktop.button("Refresh", self.refresh_phones))
        box.append(row)

        # Which file.
        box = desktop.section(outer, "Backup file")
        row = Gtk.Box(spacing=8)
        self.file = Gtk.Entry(hexpand=True)
        self.file.set_text(remembered_file())
        row.append(self.file)
        row.append(desktop.button("Choose…", self.choose_file))
        box.append(row)
        self.where = desktop.label("", dim=True)
        box.append(self.where)

        # What to include.
        box = desktop.section(outer, "Include")
        row = Gtk.Box(spacing=14)
        self.ticks = {}
        for key, text in CHOICES:
            tick = Gtk.CheckButton(label=text, active=True)
            self.ticks[key] = tick
            row.append(tick)
        box.append(row)
        box.append(
            desktop.label(
                "Files means everything in the phone's storage. A later backup into the same file only adds what changed.",
                dim=True,
            )
        )

        # Actions.
        row = Gtk.Box(spacing=8)
        self.do_backup = desktop.button("Back Up", self.backup, "suggested-action")
        self.do_restore = desktop.button("Restore…", self.restore)
        self.do_verify = desktop.button("Check backup", self.verify)
        self.do_appdata = desktop.button("App data…", self.appdata_dialog)
        self.do_stop = desktop.button("Stop", self.request_stop)
        self.do_stop.set_sensitive(False)
        for w in (self.do_backup, self.do_restore, self.do_verify, self.do_appdata, self.do_stop):
            row.append(w)
        outer.append(row)

        self.phase = desktop.label("", "phase")
        outer.append(self.phase)
        self.bar = Gtk.ProgressBar()
        outer.append(self.bar)
        self.log = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(self.log)
        outer.append(scroller)

        self.refresh_phones()
        self.show_where()
        self.timer = GLib.timeout_add(100, self.poll)
        win.present()

    # ------------------------------------------------------------ small things

    def work(self):
        """The working folder: inside the vault when TRANSLTR has one unlocked."""
        return Path(self.app.parent.get()) / "TRANSCRIBR-work"

    def show_where(self):
        if self.app.vault:
            self.where.set_text("While it works, files pass through your encrypted vault only.")
        else:
            self.where.set_text(
                "No vault is unlocked: while it works, files pass through an ordinary folder, unencrypted."
            )

    def refresh_phones(self):
        """Fill the phone list from the phones TRANSLTR currently sees as ready."""
        self.serials = [d.serial for d in self.app.devices if d.ready]
        names = [f"{d.label} [{d.serial}]" for d in self.app.devices if d.ready]
        self.phone.set_model(
            Gtk.StringList.new(names or ["No phone ready. Plug one in, then press Refresh."])
        )

    def serial(self):
        i = self.phone.get_selected()
        return self.serials[i] if 0 <= i < len(self.serials) else None

    def logline(self, text):
        buf = self.log.get_buffer()
        buf.insert(buf.get_end_iter(), text + "\n")
        self.log.scroll_to_mark(buf.get_insert(), 0, False, 0, 0)

    def log_text(self):
        buf = self.log.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def choose_file(self):
        start = Path(self.file.get_text()).parent
        picked = desktop.pick_file(
            self.window, "Choose a TRANSCRIBR backup file", start, ("TRANSCRIBR backups", ["*.transcribr"])
        )
        if picked:
            self.file.set_text(picked)

    def path(self):
        """The backup file's path, with the .transcribr ending added if it was left off."""
        text = self.file.get_text().strip()
        if not text:
            return None
        p = Path(text).expanduser()
        return p if p.suffix == ".transcribr" else p.with_name(p.name + ".transcribr")

    def ask_password(self, new):
        """The file's password: remembered for this window, else asked for (twice for a new file)."""
        if self.password and not new:
            return self.password
        if new:
            first = desktop.ask_secret(
                self.window,
                "New backup file",
                "Choose a password for this backup file.\n\nIt is the only way to open the file: "
                "if it is forgotten, the backup cannot be recovered by anyone.",
            )
            if not first:
                return None
            if desktop.ask_secret(self.window, "New backup file", "Type the same password again.") != first:
                desktop.error(
                    self.window, "TRANSCRIBR", "Those two passwords were different. Nothing was created."
                )
                return None
            self.password = first
        else:
            self.password = (
                desktop.ask_secret(self.window, "Backup password", "Password for this backup file:") or None
            )
        return self.password

    def can_start(self):
        """Common checks before any action. Returns (serial or None, path) or None after telling the user why not."""
        if self.busy or self.app.busy:
            desktop.error(
                self.window,
                "TRANSCRIBR",
                "Something is already running. Wait for it to finish, or press Stop.",
            )
            return None
        path = self.path()
        if path is None:
            desktop.error(
                self.window, "TRANSCRIBR", "Say where the backup file is, or where a new one should go."
            )
            return None
        return self.serial(), path

    # ------------------------------------------------------------ running work

    def run(self, title, work):
        """Run `work(report, progress)` on a thread, keeping the window alive. It returns the closing summary."""
        self.busy = self.app.transcribr_busy = True
        self.stop.clear()
        self.summary_text = ""
        self.phase.set_text(title)
        self.bar.set_fraction(0)
        for w in (self.do_backup, self.do_restore, self.do_verify, self.do_appdata):
            w.set_sensitive(False)
        self.do_stop.set_sensitive(True)

        def thread():
            try:
                self.q.put(
                    (
                        "done",
                        work(lambda s: self.q.put(("log", s)), lambda a, b: self.q.put(("progress", (a, b)))),
                    )
                )
            except WrongPassword as e:
                self.password = None  # ask again next time
                self.q.put(("failed", str(e)))
            except Exception as e:  # shown to the user, never a silent stop
                self.q.put(("failed", str(e) or type(e).__name__))

        threading.Thread(target=thread, daemon=True).start()

    def poll(self):
        """Apply everything the working thread has said since the last look."""
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind == "log":
                    self.logline(value)
                elif kind == "progress":
                    done, total = value
                    self.bar.set_fraction(min(1.0, done / total) if total else 0)
                else:
                    self.busy = self.app.transcribr_busy = False
                    for w in (self.do_backup, self.do_restore, self.do_verify, self.do_appdata):
                        w.set_sensitive(True)
                    self.do_stop.set_sensitive(False)
                    self.bar.set_fraction(1.0 if kind == "done" else 0)
                    self.phase.set_text("Finished" if kind == "done" else "Stopped")
                    self.summary_text = value if kind == "done" else "Not finished: " + value
                    self.logline(self.summary_text)
        except queue.Empty:
            pass
        return True

    def request_stop(self):
        self.stop.set()
        self.phase.set_text("Stopping…")

    def on_close(self, *_):
        if self.busy:
            desktop.error(
                self.window,
                "TRANSCRIBR",
                "A backup or restore is running. Press Stop first, or let it finish.",
            )
            return True  # keep the window
        if self.session:
            self.session.stop()
            self.session = None
        GLib.source_remove(self.timer)
        self.app.transcribr = None
        return False

    # ------------------------------------------------------------ the actions

    def backup(self):
        ready = self.can_start()
        if not ready:
            return
        serial, path = ready
        if serial is None:
            return desktop.error(
                self.window, "TRANSCRIBR", "No phone is ready. Plug it in, unlock it, and press Refresh."
            )
        chosen = {k for k, t in self.ticks.items() if t.get_active()}
        if not chosen:
            return desktop.error(self.window, "TRANSCRIBR", "Tick at least one thing to include.")
        new = not path.exists()
        password = self.ask_password(new)
        if not password:
            return
        remember_file(path)
        adb, work, stop, code = self.app.adb, self.work(), self.stop.is_set, self.code

        def job(report, progress):
            path.parent.mkdir(parents=True, exist_ok=True)
            folders = []
            if "files" in chosen:
                # Everything at the top of the phone's storage (apps' own Android/ folder and hidden items aside).
                folders = [name for name, _folder, _size in phone_entries(adb, serial)]
            s = transcribr.backup(
                adb,
                serial,
                path,
                password,
                work,
                folders=folders,
                kinds=[k for k in transcribr.KINDS if k in chosen],
                apps="apps" in chosen,
                seedvault_code=code,
                report=report,
                progress=progress,
                stop=stop,
            )
            parts = [f"{s['files']} files ({desktop.gib(s['bytes'])})"] if s["files"] else []
            parts += [f"{n} {transcribr.TITLES[k].lower()}" for k, n in s["data"].items()]
            parts += [f"{s['apps']} apps"] if s["apps"] else []
            parts += ["app data"] if s["appdata"] else []
            text = (
                f"Backed up {s['device']}: "
                + ", ".join(parts)
                + f". The backup file is now {desktop.gib(s['size'])}."
            )
            for kind, why in s["skipped"].items():
                text += f"\n{transcribr.TITLES[kind]} could not be read: {why}"
            return text

        self.run("Backing up", job)

    def pick_backup(self, path, password):
        """Which backup in the file to use: the only one, or the user's choice. None if cancelled."""
        found = transcribr.list_backups(path, password)
        if not found:
            desktop.error(self.window, "TRANSCRIBR", "That file doesn't hold a backup yet.")
            return None
        if len(found) == 1:
            return found[0]
        result = {"value": None}
        win, box = desktop._dialog(self.window, "Which backup?")
        box.append(desktop.label("This file holds several backups. Restore which one?"))
        names = [f"{b['when']}: {b['device']}, {b['files']} files, {b['apps']} apps" for b in found]
        drop = Gtk.DropDown.new_from_strings(names)
        box.append(drop)

        def accept():
            result["value"] = found[drop.get_selected()]
            win.close()

        row = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        row.append(desktop.button("Cancel", win.close))
        row.append(desktop.button("Choose", accept, "suggested-action"))
        box.append(row)
        desktop._keys(win, {})
        return desktop._wait(win, result)

    def restore(self):
        ready = self.can_start()
        if not ready:
            return
        serial, path = ready
        if serial is None:
            return desktop.error(
                self.window, "TRANSCRIBR", "No phone is ready. Plug it in, unlock it, and press Refresh."
            )
        if not path.exists():
            return desktop.error(self.window, "TRANSCRIBR", f"There is no backup file at {path}.")
        password = self.ask_password(False)
        if not password:
            return
        try:
            chosen_backup = self.pick_backup(path, password)
        except WrongPassword as e:
            self.password = None
            return desktop.error(self.window, "TRANSCRIBR", str(e))
        except MigrationError as e:
            return desktop.error(self.window, "TRANSCRIBR", str(e))
        if not chosen_backup:
            return
        phone = self.phone.get_selected_item().get_string()
        if not desktop.confirm(
            self.window,
            "Restore",
            f"Restore the backup of {chosen_backup['device']} from {chosen_backup['when']} onto {phone}?\n\n"
            "It only adds: nothing on the phone is replaced or removed, and nothing is added twice.",
        ):
            return
        remember_file(path)
        chosen = {k for k, t in self.ticks.items() if t.get_active()}
        adb, work, stop = self.app.adb, self.work(), self.stop.is_set

        def job(report, progress):
            lines = transcribr.restore(
                adb,
                serial,
                path,
                password,
                work,
                at=chosen_backup["at"],
                files="files" in chosen,
                kinds=[k for k in transcribr.KINDS if k in chosen],
                apps="apps" in chosen,
                report=report,
                progress=progress,
                stop=stop,
            )
            return "Restored.\n" + "\n".join(lines)

        self.run("Restoring", job)

    def verify(self):
        ready = self.can_start()
        if not ready:
            return
        _serial, path = ready
        if not path.exists():
            return desktop.error(self.window, "TRANSCRIBR", f"There is no backup file at {path}.")
        password = self.ask_password(False)
        if not password:
            return

        def job(report, progress):
            checked = transcribr.verify(path, password, progress=progress)
            return (
                f"The newest backup is intact: every item was read back and matched ({desktop.gib(checked)})."
            )

        self.run("Checking the backup", job)

    # ------------------------------------------------------------ app data (experimental)

    def appdata_dialog(self):
        """Seedvault, pointed at TRANSCRIBR down the cable. Each button types for the user or reads the screen."""
        ready = self.can_start()
        if not ready:
            return
        serial, path = ready
        if serial is None:
            return desktop.error(
                self.window, "TRANSCRIBR", "No phone is ready. Plug it in, unlock it, and press Refresh."
            )
        adb, work = self.app.adb, self.work()
        code = self.code
        # Restoring: Seedvault's backup and its 12 words come out of the backup file first.
        if path.exists() and desktop.confirm(
            self.window,
            "App data",
            "Put the app data from the backup file back within Seedvault's reach, to restore it onto this phone?\n\n"
            "Choose No to make a new app-data backup instead.",
        ):
            password = self.ask_password(False)
            if not password:
                return
            try:
                with Archive.open(path, password) as archive:
                    snap = archive.snapshot()
                    if not transcribr.restore_seedvault(archive, snap, work, serial):
                        return desktop.error(
                            self.window, "TRANSCRIBR", "The newest backup in that file holds no app data."
                        )
                    code = snap["contents"].get("seedvault_code")
            except WrongPassword as e:
                self.password = None
                return desktop.error(self.window, "TRANSCRIBR", str(e))
            except MigrationError as e:
                return desktop.error(self.window, "TRANSCRIBR", str(e))
        try:
            session = self.session = appdata.Session(adb, serial, work)
            appdata.open_backup_settings(adb, serial)
        except MigrationError as e:
            return desktop.error(self.window, "TRANSCRIBR", str(e))

        win, box = desktop._dialog(self.window, "App data (experimental)", 560)
        box.append(
            desktop.label(
                "Seedvault, the phone's own backup, is the only thing allowed to read apps' data. This points it at "
                "TRANSCRIBR through the USB cable, so the data lands in your backup file and never touches Wi-Fi.\n\n"
                "On the phone: Backup → Backup location → WebDAV. Tap a box on the phone, then press the button here "
                "that fills it in. You never type anything."
            )
        )
        status = desktop.label("", dim=True)

        def act(what):
            """Run one small phone action and say what happened, without ever blocking the dialog."""
            try:
                if what == "words":
                    found = appdata.read_words(adb, serial)
                    if found:
                        self.code = found
                        status.set_text(
                            "Read the 12 words from the phone. They will be kept inside your backup file."
                        )
                    else:
                        status.set_text(
                            "The 12 words aren't on the phone's screen right now (or the phone hides that screen)."
                        )
                elif what == "type words":
                    words = self.code or code
                    if not words:
                        return status.set_text("TRANSCRIBR doesn't have the 12 words yet.")
                    appdata.type_words(adb, serial, words)
                    status.set_text("Typed the 12 words.")
                else:
                    appdata.type_text(adb, serial, what)
                    status.set_text("Typed it into the selected box on the phone.")
            except MigrationError as e:
                status.set_text(str(e).splitlines()[0])

        for text, what in [
            ("Fill in the address", session.url),
            ("Fill in the user name", session.user),
            ("Fill in the password", session.password),
            ("Read the 12 words from the phone's screen", "words"),
            ("Fill in the 12 words", "type words"),
        ]:
            box.append(desktop.button(text, lambda w=what: act(w)))
        box.append(status)
        received = desktop.label("", dim=True)
        box.append(received)

        def tick():
            """Show that Seedvault is talking to us."""
            if self.session is not session:
                return False
            received.set_text(f"Seedvault has stored {session.activity} items here so far.")
            return True

        GLib.timeout_add(500, tick)

        def finish():
            session.stop()
            self.session = None
            win.close()
            self.logline(
                "App data: the link to the phone is closed. Press Back Up to put what Seedvault stored into the backup file."
                if session.activity
                else "App data: the link to the phone is closed. Seedvault stored nothing."
            )

        win.connect("close-request", lambda *_: (finish() if self.session is session else None, False)[1])
        box.append(desktop.button("Finished", finish, "suggested-action"))
        win.present()
