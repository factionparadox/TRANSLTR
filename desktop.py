#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphical local migration application (Linux, Python/Tk)."""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from pathlib import Path
import queue, threading, base64, argparse, os, json
from datetime import datetime
from vault import Vault, VaultError
from engine import USBADB, default_pair, prepare, execute, FOLDERS
from extensions import packages, transfer_apps, recover
from structured import ADAPTERS, list_exports, transfer_export
from resume import resume_restore
from source_backup import source_backup
from message_archive import compare_messages
from export_compare import compare_exports
from reconnect import journalled, identity, phase_ready
from app_metadata import metadata, find_tool
from chunks import check_tools

HELP = """Prepare both phones (normal Android, not recovery or fastboot):
S24: Settings → About phone → Software information → tap Build number 7 times. Settings → Developer options → USB debugging. If blocked, temporarily disable Auto Blocker in Security and privacy.
Fairphone: finish iodéOS setup. Settings → About phone → tap Build number 7 times. Settings → System → Developer options → USB debugging (search Settings if needed).
Use two USB data cables to the computer. Unlock both phones and approve the USB debugging prompt for this computer. Keep them connected. No root or bootloader change needed.
If no devices appear: check cable, USB port, debugging, Auto Blocker and Linux udev rules. On completion, disable debugging and re-enable Auto Blocker if changed."""

CHECKLIST = """Things that are not files on the S24, so no USB copy can move them. Sort these out before you wipe or sell the S24, and keep it until you have checked everything on the Fairphone.

Two-factor codes: if you use Google Authenticator or another code app, move the codes first (Google Authenticator can export accounts as QR codes; Aegis on the Fairphone can import them) or switch each account to the new phone. Losing these can lock you out of accounts.

Photos kept only in Google Photos: anything backed up and then removed from the phone is no longer on it. Download it with Google Takeout (takeout.google.com) and copy it into Pictures.

Google account data: Contacts, Calendar, Keep, Drive, saved passwords (export from Google Password Manager) and Gmail live in your Google account. Takeout downloads all of them.

Samsung apps: export Samsung Notes (share or save as PDF/text into Documents) and Samsung Health before leaving. Samsung Cloud data is not on the phone.

Chats: WhatsApp and Signal have their own phone-to-phone transfer. Telegram keeps chats online. SMS/MMS: use SMS Import / Export (Personal data & app backups).

Banking and payment apps: expect to sign in and re-register on the new phone. Cards in Google Wallet or Samsung Wallet do not move.

eSIM: if your mobile plan is an eSIM, ask your carrier how to move it before resetting the S24."""


NAMES = {"DCIM": "Camera (DCIM)", "Download": "Downloads"}


def gib(n):
    return f"{n/1024**3:.2f} GiB"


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


class App:
    def __init__(self, root, adb=None, vault=None):
        self.vault = vault
        self.root = root
        self.adb = adb or USBADB()
        self.q = queue.Queue()
        self.busy = self.scanning = self.initialized = False
        self.devices = []
        self.labels = {}
        self.plan = None
        self.auto_start = False
        self.stop = threading.Event()
        self.remembered_pair = (None, None)
        self.tree = None  # devices are shown as plain text, not a table
        root.title("TRANSLTR · v0.12.0")
        root.geometry("900x800")
        root.minsize(760, 600)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 20, "bold"))
        style.configure("Phase.TLabel", font=("TkDefaultFont", 12, "bold"))
        style.configure("Big.TButton", font=("TkDefaultFont", 13, "bold"), padding=(26, 10))
        shell = ttk.Frame(root, padding=16)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="TRANSLTR", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            shell,
            text="Move your phone to a new one over USB. Encrypted on this computer. Nothing is deleted.",
        ).pack(anchor="w", pady=(0, 10))

        phones = ttk.LabelFrame(shell, text="1   Phones", padding=10)
        phones.pack(fill="x")
        row = ttk.Frame(phones)
        row.pack(fill="x")
        row.columnconfigure(1, weight=1)
        row.columnconfigure(4, weight=1)
        self.source, self.target = tk.StringVar(), tk.StringVar()
        ttk.Label(row, text="From").grid(row=0, column=0, padx=(0, 6))
        self.src = ttk.Combobox(row, textvariable=self.source, state="readonly")
        self.src.grid(row=0, column=1, sticky="ew")
        self.swap_button = ttk.Button(row, text="⇄", width=3, command=self.swap)
        self.swap_button.grid(row=0, column=2, padx=8)
        ttk.Label(row, text="To").grid(row=0, column=3, padx=(0, 6))
        self.dst = ttk.Combobox(row, textvariable=self.target, state="readonly")
        self.dst.grid(row=0, column=4, sticky="ew")
        for w in (self.src, self.dst):
            w.bind("<<ComboboxSelected>>", self.remember_selection)
        bar = ttk.Frame(phones)
        bar.pack(fill="x", pady=(6, 0))
        self.status = tk.StringVar(value="Looking for phones…")
        ttk.Label(bar, textvariable=self.status, wraplength=560, justify="left").pack(
            side="left", fill="x", expand=True
        )
        ttk.Button(
            bar,
            text="How to connect",
            command=lambda: messagebox.showinfo("Phone preparation", HELP, parent=root),
        ).pack(side="right")
        self.refresh = ttk.Button(bar, text="Refresh", command=self.scan)
        self.refresh.pack(side="right", padx=6)
        self.device_detail = tk.StringVar(value="")
        ttk.Label(phones, textvariable=self.device_detail, wraplength=820, justify="left").pack(fill="x")

        data = ttk.LabelFrame(shell, text="2   What to move", padding=10)
        data.pack(fill="x", pady=10)
        self.vars = {
            f: tk.BooleanVar(
                value=f in ("DCIM", "Pictures", "Movies", "Music", "Documents", "Download", "Recordings")
            )
            for f in FOLDERS
        }
        self.checks = []
        for i, (f, v) in enumerate(self.vars.items()):
            w = ttk.Checkbutton(data, text=NAMES.get(f, f), variable=v, command=self.invalidate)
            w.grid(row=i // 4, column=i % 4, sticky="w", padx=5, pady=1)
            self.checks.append(w)
        self.parent = tk.StringVar(value=str(vault.data if vault else Path.home()))
        self.where = tk.StringVar()
        ttk.Label(data, textvariable=self.where, foreground="#555").grid(
            row=3, column=0, columnspan=4, sticky="w", pady=(6, 0)
        )
        self.parent.trace_add("write", lambda *a: (self.invalidate(), self.show_where()))
        self.show_where()

        run = self.run_frame = ttk.LabelFrame(shell, text="3   Transfer", padding=10)
        run.pack(fill="both", expand=True)
        controls = ttk.Frame(run)
        controls.pack(fill="x")
        self.go = ttk.Button(
            controls, text="Transfer", style="Big.TButton", command=self.transfer, state="disabled"
        )
        self.go.pack(side="left")
        self.cancel = ttk.Button(controls, text="Stop", command=self.request_stop, state="disabled")
        self.cancel.pack(side="left", padx=10)
        self.phase = tk.StringVar(value="")
        ttk.Label(run, textvariable=self.phase, style="Phase.TLabel").pack(anchor="w", pady=(10, 2))
        self.progress = ttk.Progressbar(run, mode="determinate", maximum=100)
        self.progress.pack(fill="x")
        self.transfer_status = tk.StringVar(value="")
        ttk.Label(run, textvariable=self.transfer_status, wraplength=820).pack(
            anchor="w", fill="x", pady=(4, 0)
        )
        self.summary = tk.StringVar(value="Connect both phones. TRANSLTR picks the Samsung as the source.")
        ttk.Label(run, textvariable=self.summary, wraplength=820, justify="left").pack(
            anchor="w", fill="x", pady=(4, 6)
        )
        logframe = ttk.Frame(run)
        logframe.pack(fill="both", expand=True)
        self.log = tk.Text(logframe, height=5, wrap="word", state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(logframe, command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set)

        more = ttk.Frame(shell)
        # Packed at the bottom before the transfer area, so it never gets squeezed out.
        more.pack(fill="x", pady=(10, 0), side="bottom", before=run)
        self.apps = ttk.Button(more, text="Apps…", command=self.list_apps)
        self.apps.pack(side="left")
        self.structured = ttk.Button(more, text="Contacts, messages & more…", command=self.structured_dialog)
        self.structured.pack(side="left", padx=6)
        self.checklist = ttk.Button(
            more,
            text="Leaving Google: checklist",
            command=lambda: messagebox.showinfo("Before you leave the S24", CHECKLIST, parent=root),
        )
        self.checklist.pack(side="left")
        self.advanced_shown = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            more, text="Advanced", variable=self.advanced_shown, command=self.toggle_advanced
        ).pack(side="right")

        # Advanced and recovery tools, hidden until asked for.
        self.advanced = ttk.LabelFrame(shell, text="Advanced and recovery", padding=8)
        loc = ttk.Frame(self.advanced)
        loc.pack(fill="x")
        ttk.Label(loc, text="Encrypted vault workspace:" if vault else "Backup folder (not encrypted):").pack(
            side="left"
        )
        self.entry = ttk.Entry(loc, textvariable=self.parent)
        self.entry.pack(side="left", fill="x", expand=True, padx=5)
        self.browse = ttk.Button(loc, text="Browse…", command=self.browse_dir)
        self.browse.pack(side="left")
        if vault:
            self.entry.configure(state="readonly")
            self.browse.configure(state="disabled")
        self.layout = tk.StringVar(value="resume")
        self.layouts = []
        opts = ttk.Frame(self.advanced)
        opts.pack(fill="x", pady=4)
        for label, value in (
            ("Resumable, standard folders (recommended)", "resume"),
            ("Folder copy, standard folders", "media"),
            ("Folder copy, one Download folder", "staged"),
        ):
            w = ttk.Radiobutton(opts, text=label, value=value, variable=self.layout, command=self.invalidate)
            w.pack(side="left", padx=(0, 10))
            self.layouts.append(w)
        self.auto_reconnect = tk.BooleanVar(value=True)
        self.reconnect_check = ttk.Checkbutton(
            self.advanced,
            text="Carry on automatically when a cable is unplugged and the same phone returns",
            variable=self.auto_reconnect,
        )
        self.reconnect_check.pack(anchor="w")
        tools = ttk.Frame(self.advanced)
        tools.pack(fill="x", pady=(4, 0))
        self.pre = ttk.Button(tools, text="Check only", command=self.preflight)
        self.pre.pack(side="left")
        self.source_resume = ttk.Button(tools, text="Resume a backup…", command=self.source_resume_dialog)
        self.source_resume.pack(side="left", padx=6)
        self.resume = ttk.Button(tools, text="Resume a restore…", command=self.resume_dialog)
        self.resume.pack(side="left")
        self.recovery = ttk.Button(tools, text="Restore a backup (folder copy)…", command=self.restore_backup)
        self.recovery.pack(side="left", padx=6)
        self.root.after(100, self.poll)
        self.root.after(50, self.scan)

    def toggle_advanced(self):
        if self.advanced_shown.get():
            self.advanced.pack(fill="x", pady=(10, 0), side="bottom", before=self.run_frame)
        else:
            self.advanced.pack_forget()

    def show_where(self):
        where = self.parent.get()
        self.where.set(
            f"Backups are kept, encrypted, in your vault ({getattr(self.vault, 'cipher', where)})."
            if self.vault
            else f"Backups are kept in {where} (not encrypted)."
        )

    def swap(self):
        if self.busy:
            return
        a, b = self.source.get(), self.target.get()
        self.source.set(b)
        self.target.set(a)
        self.remember_selection()

    def logline(self, s):
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def pair(self):
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        return (a, b) if a and b and a != b else (None, None)

    def invalidate(self):
        self.plan = None
        self.go.configure(state="normal" if self.pair()[0] and not self.busy else "disabled")

    def checked_path(self, path):
        if not self.vault:
            return path
        try:
            return self.vault.guard(path)
        except (VaultError, OSError) as e:
            messagebox.showerror("Encrypted vault", str(e), parent=self.root)
            return None

    def browse_dir(self):
        if self.vault:
            return
        p = filedialog.askdirectory(initialdir=self.parent.get(), parent=self.root)
        if p:
            self.parent.set(p)

    def scan(self):
        if self.busy or self.scanning:
            return
        self.scanning = True
        self.refresh.configure(state="disabled")

        def job():
            try:
                self.q.put(("devices", self.adb.discover()))
            except Exception as e:
                self.q.put(("scanerror", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def remember_selection(self, _=None):
        self.remembered_pair = (
            self.labels.get(self.source.get()) or self.remembered_pair[0],
            self.labels.get(self.target.get()) or self.remembered_pair[1],
        )
        self.invalidate()

    def update_devices(self, devices):
        old_pair = (
            self.labels.get(self.source.get()) or self.remembered_pair[0],
            self.labels.get(self.target.get()) or self.remembered_pair[1],
        )
        old_ready = {(d.serial, d.state, d.model, d.manufacturer) for d in self.devices}
        self.devices = devices
        new_ready = {(d.serial, d.state, d.model, d.manufacturer) for d in devices}
        if old_ready != new_ready:
            self.invalidate()
        self.labels = {
            f"{d.label} [{d.serial}]": d.serial
            for d in devices
            if d.ready and sum(x.serial == d.serial for x in devices) == 1
        }
        reverse = {v: k for k, v in self.labels.items()}
        self.src.configure(values=list(self.labels))
        self.dst.configure(values=list(self.labels))
        if not self.initialized and len(self.labels) >= 2:
            auto = default_pair(devices)
            if all(s in reverse for s in auto):
                old_pair = auto
                self.initialized = True
        self.remembered_pair = old_pair
        self.source.set(reverse.get(old_pair[0], ""))
        self.target.set(reverse.get(old_pair[1], ""))
        ready = len(self.labels)
        if not devices:
            self.status.set("No phones found. Plug both in with USB debugging on (see How to connect).")
        elif ready < 2:
            self.status.set(f"{len(devices)} phone(s) found, {ready} ready. Both need to be ready.")
        else:
            self.status.set("Both phones ready. Check From and To, then press Transfer.")
        waiting = [f"{d.label}: {d.detail}" for d in devices if not d.ready]
        self.device_detail.set("\n".join(waiting))
        self.pre.configure(state="normal" if ready >= 2 else "disabled")
        self.invalidate()

    def set_busy(self, value):
        self.busy = value
        for w in (
            self.checks
            + self.layouts
            + [
                self.reconnect_check,
                self.entry,
                self.browse,
                self.pre,
                self.refresh,
                self.swap_button,
                self.apps,
                self.recovery,
                self.structured,
                self.resume,
                self.source_resume,
            ]
        ):
            w.configure(state="disabled" if value else "normal")
        for w in (self.src, self.dst):
            w.configure(state="disabled" if value else "readonly")
        if self.vault:
            self.entry.configure(state="disabled" if value else "readonly")
            self.browse.configure(state="disabled")
        self.cancel.configure(state="disabled")
        if value:
            self.go.configure(state="disabled")
            self.progress.configure(value=0)
            self.transfer_status.set("")
        else:
            self.invalidate()

    def preflight(self):
        if self.busy or self.scanning:
            return
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        if not a or not b or a == b:
            messagebox.showerror("Select phones", "Choose two different ready devices.", parent=self.root)
            return
        folders = [f for f, v in self.vars.items() if v.get()]
        parent = self.checked_path(self.parent.get())
        if not parent:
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

        threading.Thread(target=job, daemon=True).start()

    def recovery_options(self):
        return dict(
            enabled=self.auto_reconnect.get(), stop=self.stop.is_set, report=lambda s: self.q.put(("log", s))
        )

    def transfer(self):
        """The one button: offer to finish an interrupted transfer, else check and start."""
        if self.busy or self.scanning:
            return
        a, b = self.pair()
        if not a:
            messagebox.showerror("Choose phones", "Choose two different ready phones.", parent=self.root)
            return
        parent = self.checked_path(self.parent.get())
        if not parent:
            return
        found = unfinished(parent, a, b)
        if found and messagebox.askyesno(
            "Unfinished transfer",
            f"An earlier transfer between these phones did not finish ({found['when']}).\n\n"
            "Continue it? Files already copied and checked are not copied again.\n"
            "Choose No to start a new transfer.",
            parent=self.root,
        ):
            return self.continue_transfer(found)
        self.auto_start = True
        self.preflight()

    def continue_transfer(self, found):
        a, b = self.pair()
        src = next(d for d in self.devices if d.serial == a)
        dst = next(d for d in self.devices if d.serial == b)
        self.begin("Continuing the unfinished transfer…")
        self.run_phases(
            src, dst, found["backup"], found.get("journal"), backup_done=found["kind"] != "source"
        )

    def begin(self, message):
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")
        self.summary.set(message)

    def start(self):
        p = self.plan
        if not p or self.busy or self.scanning:
            return
        if not self.checked_path(p.parent):
            return
        layout = self.layout.get()
        location = (
            "new Migration folders inside its usual folders (Camera, Music…)"
            if layout in ("media", "resume")
            else "one new folder in Downloads"
        )
        if not messagebox.askyesno(
            "Start the transfer?",
            f"Copy about {gib(p.size)} from {p.source.label} to {p.target.label}.\n\n"
            f"Files go into {location}. Nothing on the {p.source.label} is changed or deleted, "
            "and nothing already on the new phone is overwritten.\n\n"
            "Keep both phones plugged in and unlocked. If a cable comes out, plug it back in and it carries on.",
            parent=self.root,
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

        threading.Thread(target=job, daemon=True).start()

    def run_phases(self, src, dst, backup, journal, backup_done=False, plan=None):
        """Step 1: back up the source into the vault. Step 2: restore to the destination."""
        options = self.recovery_options()
        log = lambda s: self.q.put(("log", s))
        prog = lambda n, t: self.q.put(("progress", (n, t)))
        tele = lambda data: self.q.put(("telemetry", data))

        def job():
            try:
                folder = backup
                if not backup_done:
                    self.q.put(("phase", f"Step 1 of 2 · Copying from the {src.label} to this computer"))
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
                self.q.put(("phase", f"Step 2 of 2 · Copying to the {dst.label} and checking every file"))
                phase_ready(self.adb, identity(dst), **options)
                self.q.put(
                    (
                        "resumedone",
                        journalled(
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
                        ),
                    )
                )
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def list_apps(self):
        if self.busy or self.scanning:
            return
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        if not a or not b or a == b:
            messagebox.showerror("Select phones", "Choose two different ready devices.", parent=self.root)
            return
        temp_root = self.checked_path(self.parent.get())
        if not temp_root:
            return
        tool = find_tool()
        self.invalidate()
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")
        self.summary.set(
            "Reading installed app names and icons…"
            if tool
            else "Reading package list (optional aapt2 not found)…"
        )

        def job():
            try:
                self.adb.require_pair(a, b)
                available = sorted(packages(self.adb, a, True) - packages(self.adb, b))
                self.q.put(
                    (
                        "appchoices",
                        (
                            a,
                            b,
                            metadata(
                                self.adb,
                                a,
                                available,
                                tool=tool,
                                report=lambda x: self.q.put(("log", x)),
                                stop=self.stop.is_set,
                                temp_root=temp_root if self.vault else None,
                            ),
                        ),
                    )
                )
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def choose_apps(self, a, b, available):
        self.set_busy(False)
        if not available:
            messagebox.showinfo(
                "Applications", "No missing third-party applications found.", parent=self.root
            )
            self.root.after(100, self.scan)
            return
        w = tk.Toplevel(self.root)
        w.title("Select applications")
        w.geometry("680x480")
        w.transient(self.root)
        w.grab_set()
        ttk.Label(
            w,
            text="Choose apps to copy. No selection by default. APKs only, not app data.\nSkip Google/Samsung apps you do not want. Some apps may not run on iodéOS.",
            wraplength=640,
        ).pack(padx=10, pady=10)
        frame = ttk.Frame(w)
        frame.pack(fill="both", expand=True, padx=10)
        tree = ttk.Treeview(
            frame, columns=("package", "note"), selectmode="extended", height=10, style="Apps.Treeview"
        )
        tree.heading("#0", text="Application")
        tree.heading("package", text="Package ID")
        tree.heading("note", text="Metadata")
        tree.column("#0", width=190)
        tree.column("package", width=205)
        tree.column("note", width=235)
        tree.pack(side="left", fill="both", expand=True)
        sb = ttk.Scrollbar(frame, command=tree.yview)
        sb.pack(side="right", fill="y")
        tree.configure(yscrollcommand=sb.set)
        ttk.Style(w).configure("Apps.Treeview", rowheight=34)
        generic = tk.PhotoImage(master=w, width=28, height=28)
        generic.put("#60758a", to=(3, 3, 25, 25))
        generic.put("#e2e8f0", to=(8, 8, 20, 20))
        tree.icons = [generic]
        for info in available:
            image = generic
            if info.icon:
                try:
                    image = tk.PhotoImage(master=w, data=base64.b64encode(info.icon).decode("ascii"))
                    tree.icons.append(image)
                except tk.TclError:
                    pass
            tree.insert(
                "", "end", iid=info.package, text=info.label, image=image, values=(info.package, info.note)
            )

        def submit():
            chosen = list(tree.selection())
            if not chosen:
                return
            if not messagebox.askyesno(
                "Confirm installations",
                f"Install {len(chosen)} selected packages on {b} from {a}? Existing packages are checked and skipped. No app data is copied.",
                parent=w,
            ):
                return
            parent = self.checked_path(self.parent.get())
            if not parent:
                return
            w.destroy()
            self.set_busy(True)
            self.stop.clear()
            self.cancel.configure(state="normal")

            def job():
                try:
                    self.q.put(
                        (
                            "appdone",
                            transfer_apps(
                                self.adb,
                                a,
                                b,
                                chosen,
                                parent,
                                lambda x: self.q.put(("log", x)),
                                lambda n, t: self.q.put(("progress", (n, t))),
                                self.stop.is_set,
                            ),
                        )
                    )
                except Exception as e:
                    self.q.put(("error", str(e)))

            threading.Thread(target=job, daemon=True).start()

        ttk.Button(w, text="Install selected apps", command=submit).pack(pady=8)

        def close():
            w.destroy()
            self.root.after(100, self.scan)

        w.protocol("WM_DELETE_WINDOW", close)

    def restore_backup(self):
        if self.busy or self.scanning:
            return
        b = self.labels.get(self.target.get())
        if not b:
            messagebox.showerror("Select destination", "Select a ready destination phone.", parent=self.root)
            return
        path = filedialog.askdirectory(
            parent=self.root, title="Choose complete TRANSLTR backup", initialdir=self.parent.get()
        )
        if not path:
            return
        path = self.checked_path(path)
        if not path:
            return
        layout = self.layout.get()
        location = (
            "new subfolders inside standard Android folders"
            if layout in ("media", "resume")
            else "one new Download folder"
        )
        if not messagebox.askyesno(
            "Confirm recovery",
            f"Restore verified backup to {b}? Restore into {location}. Prior partial copies remain untouched.",
            parent=self.root,
        ):
            return
        self.invalidate()
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")

        def job():
            try:
                self.q.put(
                    (
                        "complete",
                        recover(
                            self.adb,
                            b,
                            path,
                            lambda x: self.q.put(("log", x)),
                            lambda n, t: self.q.put(("progress", (n, t))),
                            self.stop.is_set,
                            layout=("media" if layout == "resume" else layout),
                        ),
                    )
                )
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def structured_dialog(self):
        if self.busy or self.scanning:
            return
        a, b = self.labels.get(self.source.get()), self.labels.get(self.target.get())
        if not a or not b or a == b:
            messagebox.showerror("Select phones", "Choose two different ready devices.", parent=self.root)
            return
        w = tk.Toplevel(self.root)
        w.title("Personal data and app backups")
        w.geometry("760x500")
        w.transient(self.root)
        w.grab_set()
        ttk.Label(
            w,
            text="Export on the source first, then copy and verify the backup over USB. Import on the destination yourself. No database is changed by the desktop app.",
            wraplength=680,
        ).pack(padx=12, pady=10, anchor="w")
        keys = [k for k in ADAPTERS if not k.startswith("companion_")]
        combo = ttk.Combobox(w, values=[ADAPTERS[k].label for k in keys], state="readonly", width=48)
        combo.pack(anchor="w", padx=12)
        instruction = tk.StringVar()
        label = ttk.Label(w, textvariable=instruction, wraplength=680, justify="left")
        label.pack(anchor="w", padx=12, pady=14)

        def update(_=None):
            adapter = ADAPTERS[keys[combo.current()]]
            instruction.set(
                "SOURCE: "
                + adapter.export
                + "\n\nDESTINATION: "
                + adapter.restore
                + "\n\nDocumentation: "
                + adapter.upstream
            )

        combo.current(0)
        combo.bind("<<ComboboxSelected>>", update)
        update()

        def find():
            index = combo.current()
            if not 0 <= index < len(keys):
                messagebox.showerror("Select data type", "Choose a supported data category.", parent=w)
                return
            key = keys[index]
            w.destroy()
            self.invalidate()
            self.set_busy(True)

            def job():
                try:
                    self.adb.require_pair(a, b)
                    self.q.put(("exportchoices", (a, b, key, list_exports(self.adb, a, key))))
                except Exception as e:
                    self.q.put(("error", str(e)))

            threading.Thread(target=job, daemon=True).start()

        ttk.Button(w, text="Find exports in source Download", command=find).pack(anchor="w", padx=12, pady=6)
        ttk.Button(
            w, text="Compare pre/post-import SMS/MMS backups", command=lambda: self.compare_message_dialog(w)
        ).pack(anchor="w", padx=12, pady=6)
        ttk.Button(
            w,
            text="Compare pre/post-import contacts, calendar or calls",
            command=lambda: self.compare_personal_dialog(w, keys[combo.current()]),
        ).pack(anchor="w", padx=12, pady=6)
        ttk.Button(
            w,
            text="WhatsApp migration instructions",
            command=lambda: messagebox.showinfo(
                "WhatsApp — separate migration",
                "Use WhatsApp’s built-in Android-to-Android chat transfer on the old phone and scan the QR code on the new phone. Follow WhatsApp’s setup and permission prompts. This desktop app does not read or restore WhatsApp databases. Keep the old phone intact until chats and media are checked.\n\nhttps://faq.whatsapp.com/209942271778103/",
                parent=w,
            ),
        ).pack(anchor="w", padx=12)

    def compare_personal_dialog(self, w, key):
        if key not in ("contacts", "calendar", "calls"):
            messagebox.showinfo(
                "Select data type",
                "Select contacts, calendar or call history in the dropdown first.",
                parent=w,
            )
            return
        before = filedialog.askopenfilename(
            parent=w, initialdir=self.parent.get(), title="Choose original source export"
        )
        if not before:
            return
        before = self.checked_path(before)
        if not before:
            return
        after = filedialog.askopenfilename(
            parent=w, initialdir=self.parent.get(), title="Choose fresh export after importing on destination"
        )
        if not after:
            return
        after = self.checked_path(after)
        if not after:
            return
        w.destroy()
        self.set_busy(True)
        self.summary.set("Comparing local export records…")

        def job():
            try:
                self.q.put(("personalcompare", compare_exports(key, before, after)))
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def compare_message_dialog(self, w):
        before = filedialog.askopenfilename(
            parent=w,
            initialdir=self.parent.get(),
            title="Choose source message archive",
            filetypes=[("ZIP archives", "*.zip")],
        )
        if not before:
            return
        before = self.checked_path(before)
        if not before:
            return
        after = filedialog.askopenfilename(
            parent=w,
            initialdir=self.parent.get(),
            title="Choose freshly exported destination message archive",
            filetypes=[("ZIP archives", "*.zip")],
        )
        if not after:
            return
        after = self.checked_path(after)
        if not after:
            return
        if Path(before).resolve() == Path(after).resolve():
            messagebox.showerror(
                "Choose distinct backups",
                "Select a fresh export from the destination, not the original backup.",
                parent=w,
            )
            return
        w.destroy()
        self.set_busy(True)
        self.summary.set("Comparing local message archives…")

        def job():
            try:
                self.q.put(("messagecompare", compare_messages(before, after)))
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def choose_export(self, a, b, key, names):
        self.set_busy(False)
        if not names:
            messagebox.showinfo(
                "No matching exports",
                "No matching files in the source internal Download folder. Finish the export on the phone, then try again.",
                parent=self.root,
            )
            return
        w = tk.Toplevel(self.root)
        w.title("Select a source export")
        w.geometry("700x420")
        w.transient(self.root)
        w.grab_set()
        ttk.Label(
            w,
            text=ADAPTERS[key].label
            + " — select the exact export you created. The list is filtered by file extension, not provenance.",
            wraplength=650,
        ).pack(padx=12, pady=10)
        lb = tk.Listbox(w, exportselection=False)
        lb.pack(fill="both", expand=True, padx=12)
        for name in names:
            lb.insert("end", name)

        def submit():
            if not lb.curselection():
                return
            name = names[lb.curselection()[0]]
            if not messagebox.askyesno(
                "Confirm export copy",
                f"Copy {name} FROM {a} TO {b}? A private local backup is retained; import is a separate action. No existing files are replaced.",
                parent=w,
            ):
                return
            parent = self.checked_path(self.parent.get())
            if not parent:
                return
            w.destroy()
            self.set_busy(True)
            self.stop.clear()
            self.cancel.configure(state="normal")

            def job():
                try:
                    self.q.put(
                        (
                            "exportdone",
                            transfer_export(
                                self.adb,
                                a,
                                b,
                                key,
                                name,
                                parent,
                                lambda x: self.q.put(("log", x)),
                                lambda n, t: self.q.put(("progress", (n, t))),
                                self.stop.is_set,
                            ),
                        )
                    )
                except Exception as e:
                    self.q.put(("error", str(e)))

            threading.Thread(target=job, daemon=True).start()

        ttk.Button(w, text="Copy and verify selected export", command=submit).pack(pady=10)

    def source_resume_dialog(self):
        if self.busy or self.scanning:
            return
        a = self.labels.get(self.source.get())
        if not a:
            messagebox.showerror("Select source", "Select the original source phone.", parent=self.root)
            return
        path = filedialog.askdirectory(
            parent=self.root, title="Choose interrupted source backup directory", initialdir=self.parent.get()
        )
        if not path:
            return
        path = self.checked_path(path)
        if not path:
            return
        if not messagebox.askyesno(
            "Resume backup",
            f"Read-only backup from {a} into {path}? No destination writes will occur.",
            parent=self.root,
        ):
            return
        expected = identity(next(d for d in self.devices if d.serial == a))
        options = self.recovery_options()
        self.invalidate()
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")

        def job():
            try:
                self.q.put(
                    (
                        "backupdone",
                        journalled(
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
                        ),
                    )
                )
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def resume_dialog(self):
        if self.busy or self.scanning:
            return
        b = self.labels.get(self.target.get())
        if not b:
            messagebox.showerror("Select destination", "Select a ready destination phone.", parent=self.root)
            return
        path = filedialog.askdirectory(
            parent=self.root, title="Choose verified local TRANSLTR backup", initialdir=self.parent.get()
        )
        if not path:
            return
        path = self.checked_path(path)
        if not path:
            return
        mode = messagebox.askyesnocancel(
            "Resumable restore",
            "Start a new resumable restore?\nYes: new import folders and journal.\nNo: resume an existing journal.\nCancel: do nothing.",
            parent=self.root,
        )
        if mode is None:
            return
        journal = None
        if not mode:
            journal = filedialog.askopenfilename(
                parent=self.root,
                initialdir=path,
                title="Select resume journal",
                filetypes=[("Resume journals", "resume-*.json")],
            )
            if not journal:
                return
            journal = self.checked_path(journal)
            if not journal:
                return
        if not messagebox.askyesno(
            "Confirm resumable restore",
            f"Restore to {b} using standard media folders? Existing files in the session are hashed before reuse; conflicts stop the transfer. Interrupted files resume from a verified byte offset; conflicting partials are retained.",
            parent=self.root,
        ):
            return
        expected = identity(next(d for d in self.devices if d.serial == b))
        options = self.recovery_options()
        self.invalidate()
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")

        def job():
            try:
                self.q.put(
                    (
                        "resumedone",
                        journalled(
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
                        ),
                    )
                )
            except Exception as e:
                self.q.put(("error", str(e)))

        threading.Thread(target=job, daemon=True).start()

    def request_stop(self):
        self.stop.set()
        self.cancel.configure(state="disabled")
        self.logline("Stop requested. Current ADB operation must finish first.")

    def close(self):
        if self.busy:
            messagebox.showinfo(
                "Operation in progress",
                "Stop after the current operation and wait for it to finish before closing.",
                parent=self.root,
            )
        else:
            if self.vault:
                try:
                    self.vault.close()
                except (VaultError, OSError) as e:
                    messagebox.showerror("Vault could not lock", str(e), parent=self.root)
                    return
            self.root.destroy()

    def poll(self):
        try:
            while True:
                kind, value = self.q.get_nowait()
                if kind in ("devices", "scanerror"):
                    self.scanning = False
                    self.refresh.configure(state="normal")
                    if kind == "devices":
                        self.update_devices(value)
                    else:
                        self.update_devices([])
                        self.status.set(value)
                    self.root.after(3500, self.scan)
                elif kind == "log":
                    self.logline(value)
                elif kind == "progress":
                    self.progress.configure(value=min(100, 100 * value[0] / max(1, value[1])))
                elif kind == "telemetry":
                    left = "" if not value["eta"] else f" · about {duration(value['eta'])} left"
                    self.transfer_status.set(
                        f"{gib(value['bytes'])} of {gib(value['total'])} · {value['rate'] / 1024**2:.1f} MiB/s{left}"
                    )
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
                    self.set_busy(False)
                    self.invalidate()
                    self.transfer_status.set("Source backup verified.")
                    self.summary.set(
                        f'Verified {value["files"]} source files. Use Resumable file restore to copy to destination.'
                    )
                    self.logline("Local backup: " + value["backup"])
                    self.root.after(100, self.scan)
                elif kind == "resumedone":
                    self.set_busy(False)
                    self.transfer_status.set("Verification complete.")
                    self.phase.set("Done")
                    self.progress.configure(value=100)
                    self.invalidate()
                    self.summary.set(
                        f'Verified {value["files"]} files; {value["reused"]} reused; {value["newly_copied"]} copied.\n'
                        f'Every file on the new phone matches the original. Look for the folders named {value["destination"].split(" / ")[-1]} '
                        "in Camera (DCIM), Music and the other folders you chose."
                    )
                    self.logline("Resume journal: " + value["journal"])
                    self.root.after(100, self.scan)
                elif kind == "personalcompare":
                    self.set_busy(False)
                    self.invalidate()
                    self.summary.set(
                        f'Export comparison ({value["kind"]}): {value["matching"]} matching, {value["missing"]} unmatched source, {value["additional"]} unmatched destination. See scope in log.'
                    )
                    self.logline(value["scope"])
                    self.root.after(100, self.scan)
                elif kind == "messagecompare":
                    self.set_busy(False)
                    self.invalidate()
                    self.summary.set(
                        f'Message comparison: {value["matching"]} matching, {value["missing"]} missing, {value["additional"]} additional. Selected fields only.'
                    )
                    self.logline(value["scope"])
                    self.root.after(100, self.scan)
                elif kind == "exportdone":
                    self.set_busy(False)
                    self.invalidate()
                    self.summary.set("Export file verified. Import on the destination is still pending.")
                    self.logline("Destination: " + value["destination"])
                    self.logline("Local backup: " + value["backup"])
                    self.logline(ADAPTERS[value["adapter"]].restore)
                    self.root.after(100, self.scan)
                elif kind == "appdone":
                    self.set_busy(False)
                    self.invalidate()
                    counts = {
                        k: sum(x["status"] == k for x in value["results"].values())
                        for k in ("installed", "skipped", "failed", "not attempted")
                    }
                    self.summary.set("Apps: " + ", ".join(f"{v} {k}" for k, v in counts.items()))
                    self.logline("APK backup and results: " + value["backup"])
                    self.root.after(100, self.scan)
                elif kind == "plan":
                    self.set_busy(False)
                    self.plan = value
                    self.go.configure(state="normal")
                    self.phase.set("")
                    self.summary.set(
                        f'{gib(value.size)} estimated · PC: {gib(value.host_free)} free (needs {gib(value.host_needed)}) · Phone: {gib(value.target_free)} free. Missing folders: {", ".join(value.missing) or "none"}.'
                    )
                    self.logline(f"Preflight passed: {value.source.label} → {value.target.label}.")
                    if self.auto_start:
                        self.auto_start = False
                        self.start()
                    else:
                        self.root.after(3500, self.scan)
                elif kind == "complete":
                    self.set_busy(False)
                    self.invalidate()
                    self.summary.set(f'Verified {value["files"]} files. Destination: {value["destination"]}')
                    self.logline(f'Local backup retained: {value["backup"]}')
                    self.root.after(100, self.scan)
                elif kind == "error":
                    self.set_busy(False)
                    self.auto_start = False
                    self.transfer_status.set("Stopped or failed; see log.")
                    self.phase.set("Stopped")
                    self.invalidate()
                    self.summary.set(
                        "Stopped. Nothing is lost: press Transfer again to carry on from where it stopped. "
                        "The details below say why it stopped."
                    )
                    self.logline(value)
                    self.root.after(100, self.scan)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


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


def ask_passphrase(root, title, prompt):
    return simpledialog.askstring(title, prompt, show="*", parent=root)


def open_vault(root):
    """Unlock the remembered vault, or create or choose one. None means the user gave up."""
    folder = remembered_vault()
    create = False
    if folder is None:
        choice = messagebox.askyesnocancel(
            "Encrypted backups",
            "TRANSLTR keeps the backup of your phone in an encrypted vault on this computer.\n\n"
            "Yes: create a new vault.\nNo: open a vault you already have.\nCancel: exit.",
            parent=root,
        )
        if choice is None:
            return None
        create = choice
        default = Path.home() / "TRANSLTR-vault"
        if (
            create
            and not default.exists()
            and messagebox.askyesno(
                "New vault",
                f"Create the vault in {default}?\n\nChoose No to pick another empty folder.",
                parent=root,
            )
        ):
            folder = default
        else:
            picked = filedialog.askdirectory(
                parent=root,
                initialdir=str(Path.home()),
                title=(
                    "Choose an empty folder for the vault (not a cloud-synced folder)"
                    if create
                    else "Choose your TRANSLTR vault folder"
                ),
            )
            if not picked:
                return None
            folder = Path(picked)
    for attempt in range(3):
        if create:
            password = ask_passphrase(
                root,
                "New vault passphrase",
                "Choose a passphrase of at least 12 characters (several words work well).\n"
                "It is never stored. If you lose it, the backup cannot be opened.",
            )
            if password is not None and password != ask_passphrase(
                root, "Confirm passphrase", "Type it again:"
            ):
                messagebox.showerror("Vault", "The passphrases do not match. Try again.", parent=root)
                continue
        else:
            password = ask_passphrase(root, "Unlock vault", f"Passphrase for the vault in {folder}:")
        if password is None:
            return None
        vault = Vault(folder)
        try:
            vault.open(password, create)
        except (VaultError, OSError) as e:
            messagebox.showerror("Vault not opened", str(e), parent=root)
            continue
        finally:
            del password
        remember_vault(vault.cipher)
        return vault
    return None


def main():
    parser = argparse.ArgumentParser(
        description="TRANSLTR — local Android migration; encrypted workspace by default"
    )
    parser.add_argument(
        "--unencrypted",
        action="store_true",
        help="Explicitly opt out of managed encryption (e.g. already encrypted filesystem)",
    )
    args = parser.parse_args()
    os.umask(0o077)
    root = tk.Tk()
    root.withdraw()
    vault = None
    if not args.unencrypted:
        vault = open_vault(root)
        if vault is None:
            root.destroy()
            return 0
    else:
        if not messagebox.askyesno(
            "Unmanaged backup storage",
            "This mode does not encrypt backups. Use only if you accept this or have an independently encrypted filesystem. Continue?",
            parent=root,
        ):
            root.destroy()
            return 0
    try:
        App(root, vault=vault)
        root.deiconify()
        root.mainloop()
    finally:
        if vault and vault.mount is not None:
            vault.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
