#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphical local migration application (Linux, Python/Tk)."""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog
from pathlib import Path
import queue, threading, base64, argparse, os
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


def gib(n):
    return f"{n/1024**3:.2f} GiB"


class App:
    def __init__(self, root, adb=None, vault=None):
        self.vault = vault
        self.root = root
        self.adb = adb or USBADB()
        self.q = queue.Queue()
        self.busy = False
        self.scanning = False
        self.devices = []
        self.labels = {}
        self.plan = None
        self.stop = threading.Event()
        self.initialized = False
        self.remembered_pair = (None, None)
        root.title("TRANSLTR · v0.11.0")
        root.geometry("1050x790")
        root.minsize(790, 660)
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style(root)
        style.configure("Title.TLabel", font=("TkDefaultFont", 17, "bold"))
        style.configure("Section.TLabel", font=("TkDefaultFont", 11, "bold"))
        shell = ttk.Frame(root, padding=14)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text="TRANSLTR", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            shell, text="Your escape hatch from Google  •  Local USB transfer  •  No source deletion"
        ).pack(anchor="w", pady=(0, 9))
        prep = ttk.LabelFrame(shell, text="1   Prepare and connect", padding=8)
        prep.pack(fill="x")
        ttk.Label(
            prep,
            text="Both phones: finish setup, enable USB debugging, unlock and approve this computer.\nS24: temporarily disable Auto Blocker if it prevents debugging. Connect two USB data cables.",
            wraplength=950,
        ).pack(anchor="w")
        bar = ttk.Frame(prep)
        bar.pack(fill="x", pady=(5, 0))
        ttk.Button(
            bar,
            text="Full setup instructions",
            command=lambda: messagebox.showinfo("Phone preparation", HELP, parent=root),
        ).pack(side="left")
        self.refresh = ttk.Button(bar, text="Refresh devices", command=self.scan)
        self.refresh.pack(side="left", padx=7)
        self.status = tk.StringVar(value="Looking for Android devices…")
        ttk.Label(bar, textvariable=self.status, wraplength=650).pack(side="left", fill="x", expand=True)
        dev = ttk.LabelFrame(shell, text="2   Select source and destination", padding=8)
        dev.pack(fill="x", pady=8)
        self.tree = ttk.Treeview(
            dev, columns=("model", "serial", "state", "detail"), show="headings", height=3
        )
        for col, title, width in [
            ("model", "Device", 150),
            ("serial", "Serial", 145),
            ("state", "State", 115),
            ("detail", "What to do", 475),
        ]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=width, stretch=col == "detail")
        self.tree.pack(fill="x")
        self.tree.bind("<<TreeviewSelect>>", self.show_detail)
        self.device_detail = tk.StringVar(value="Select a row for its full status.")
        ttk.Label(dev, textvariable=self.device_detail, wraplength=940).pack(fill="x", pady=(3, 0))
        selectors = ttk.Frame(dev)
        selectors.pack(fill="x", pady=(5, 0))
        selectors.columnconfigure(1, weight=1)
        selectors.columnconfigure(3, weight=1)
        self.source = tk.StringVar()
        self.target = tk.StringVar()
        ttk.Label(selectors, text="FROM").grid(row=0, column=0, padx=(0, 5))
        self.src = ttk.Combobox(selectors, textvariable=self.source, state="readonly")
        self.src.grid(row=0, column=1, sticky="ew")
        ttk.Label(selectors, text="TO").grid(row=0, column=2, padx=9)
        self.dst = ttk.Combobox(selectors, textvariable=self.target, state="readonly")
        self.dst.grid(row=0, column=3, sticky="ew")
        for w in (self.src, self.dst):
            w.bind("<<ComboboxSelected>>", self.remember_selection)
        data = ttk.LabelFrame(shell, text="3   Select shared files and backup location", padding=8)
        data.pack(fill="x")
        self.vars = {
            f: tk.BooleanVar(value=f in ("DCIM", "Pictures", "Movies", "Music", "Documents", "Download"))
            for f in FOLDERS
        }
        self.checks = []
        for i, (f, v) in enumerate(self.vars.items()):
            w = ttk.Checkbutton(data, text=f, variable=v, command=self.invalidate)
            w.grid(row=i // 4, column=i % 4, sticky="w", padx=5)
            self.checks.append(w)
        self.parent = tk.StringVar(value=str(vault.data if vault else Path.home()))
        ttk.Label(
            data, text="Encrypted vault workspace:" if vault else "Computer backup folder (plaintext):"
        ).grid(row=3, column=0, sticky="w", pady=5)
        self.entry = ttk.Entry(data, textvariable=self.parent)
        self.entry.grid(row=3, column=1, columnspan=2, sticky="ew", padx=5)
        data.columnconfigure(2, weight=1)
        self.browse = ttk.Button(data, text="Browse…", command=self.browse_dir)
        self.browse.grid(row=3, column=3, sticky="e")
        self.parent.trace_add("write", lambda *a: self.invalidate())
        if vault:
            self.entry.configure(state="readonly")
            self.browse.configure(state="disabled")
        self.layout = tk.StringVar(value="resume")
        self.layouts = []
        for i, (label, value) in enumerate(
            (
                ("Standard Android folders (new import subfolders)", "media"),
                ("Single Download import folder", "staged"),
            )
        ):
            w = ttk.Radiobutton(data, text=label, value=value, variable=self.layout, command=self.invalidate)
            w.grid(row=4, column=i * 2, columnspan=2, sticky="w")
            self.layouts.append(w)
        w = ttk.Radiobutton(
            data,
            text="Resumable standard folders (recommended for recovery)",
            value="resume",
            variable=self.layout,
            command=self.invalidate,
        )
        w.grid(row=5, column=0, columnspan=4, sticky="w")
        self.layouts.append(w)
        self.auto_reconnect = tk.BooleanVar(value=True)
        self.reconnect_check = ttk.Checkbutton(
            data,
            text="Automatically resume USB interruptions (same phone, up to 2 minutes per attempt)",
            variable=self.auto_reconnect,
        )
        self.reconnect_check.grid(row=6, column=0, columnspan=4, sticky="w")
        ttk.Label(
            data,
            text="Shared files, selected APKs and guided personal-data exports. Private app data is not directly accessible.",
        ).grid(row=7, column=0, columnspan=4, sticky="w")
        run = ttk.LabelFrame(shell, text="4   Check and transfer", padding=8)
        run.pack(fill="both", expand=True, pady=(8, 0))
        controls = ttk.Frame(run)
        controls.pack(fill="x")
        self.pre = ttk.Button(controls, text="Check readiness & space", command=self.preflight)
        self.pre.pack(side="left")
        self.go = ttk.Button(controls, text="Begin verified transfer", command=self.start, state="disabled")
        self.go.pack(side="left", padx=8)
        self.cancel = ttk.Button(
            controls, text="Stop after current operation", command=self.request_stop, state="disabled"
        )
        self.cancel.pack(side="left")
        extra = ttk.Frame(run)
        extra.pack(fill="x", pady=(5, 0))
        self.apps = ttk.Button(extra, text="Select and migrate apps…", command=self.list_apps)
        self.apps.pack(side="left")
        self.recovery = ttk.Button(extra, text="Restore verified backup…", command=self.restore_backup)
        self.recovery.pack(side="left", padx=8)
        self.structured = ttk.Button(
            extra, text="Personal data & app backups…", command=self.structured_dialog
        )
        self.structured.pack(side="left")
        self.checklist = ttk.Button(
            extra,
            text="Leaving Google: checklist",
            command=lambda: messagebox.showinfo("Before you leave the S24", CHECKLIST, parent=root),
        )
        self.checklist.pack(side="left", padx=8)
        self.resume = ttk.Button(run, text="Resumable file restore…", command=self.resume_dialog)
        self.resume.pack(anchor="w", pady=(4, 0))
        self.source_resume = ttk.Button(
            run, text="Resume interrupted source backup…", command=self.source_resume_dialog
        )
        self.source_resume.pack(anchor="w", pady=(4, 0))
        self.progress = ttk.Progressbar(run, mode="determinate", maximum=100)
        self.progress.pack(fill="x", pady=6)
        self.transfer_status = tk.StringVar(value="")
        ttk.Label(run, textvariable=self.transfer_status, wraplength=960).pack(anchor="w", fill="x")
        self.summary = tk.StringVar(
            value="Select two ready devices. Destination files will be placed in new import subfolders."
        )
        ttk.Label(run, textvariable=self.summary, wraplength=960).pack(anchor="w", fill="x")
        logframe = ttk.Frame(run)
        logframe.pack(fill="both", expand=True, pady=(5, 0))
        self.log = tk.Text(logframe, height=5, wrap="word", state="disabled")
        self.log.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(logframe, command=self.log.yview)
        scroll.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=scroll.set)
        self.root.after(100, self.poll)
        self.root.after(50, self.scan)

    def logline(self, s):
        self.log.configure(state="normal")
        self.log.insert("end", s + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def show_detail(self, _=None):
        sel = self.tree.selection()
        if sel:
            d = next((x for x in self.devices if x.serial == sel[0]), None)
            if d:
                self.device_detail.set(
                    f'{d.label} | {d.transport} | Android {d.android or "unknown"} | {d.detail}'
                )

    def invalidate(self):
        self.plan = None
        self.go.configure(state="disabled")
        if not self.busy:
            self.summary.set(
                "Run readiness & space check before transfer. Existing destination files are kept."
            )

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
        for row in self.tree.get_children():
            self.tree.delete(row)
        seen = set()
        for d in devices:
            if d.serial in seen:
                continue
            seen.add(d.serial)
            self.tree.insert("", "end", iid=d.serial, values=(d.label, d.serial, d.state, d.detail))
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
        self.status.set(
            f"{len(devices)} detected; {len(self.labels)} ready."
            if devices
            else "No devices detected — check setup, cables and debugging."
        )
        self.pre.configure(state="normal" if len(self.labels) >= 2 else "disabled")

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
        self.go.configure(state="disabled")
        self.cancel.configure(state="disabled")
        if value:
            self.progress.configure(value=0)
            self.transfer_status.set("")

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
        self.summary.set("Checking Android readiness and estimating required space…")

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

    def start(self):
        p = self.plan
        if not p or self.busy or self.scanning:
            return
        if not self.checked_path(p.parent):
            return
        layout = self.layout.get()
        location = (
            "new subfolders inside standard Android folders"
            if layout in ("media", "resume")
            else "one new Download folder"
        )
        if not messagebox.askyesno(
            "Confirm direction",
            f"FROM {p.source.label} [{p.source.serial}]\nTO {p.target.label} [{p.target.serial}]\n\nCopy {gib(p.size)} (estimate) into {location}. Source files will not be deleted. Keep both phones attached. Proceed?",
            parent=self.root,
        ):
            return
        self.set_busy(True)
        self.stop.clear()
        self.cancel.configure(state="normal")
        self.summary.set(
            "Backing up source; destination progress resets for the resumable phase."
            if layout == "resume"
            else "Transferring — completed bytes across backup, copy and read-back; updates at folder boundaries."
        )
        options = self.recovery_options()

        def job():
            try:
                log = lambda s: self.q.put(("log", s))
                prog = lambda n, t: self.q.put(("progress", (n, t)))
                if layout == "resume":
                    phase_ready(self.adb, identity(p.source), **options)
                    backup = journalled(
                        lambda session, created: source_backup(
                            self.adb,
                            p.source.serial,
                            p.parent,
                            p.folders,
                            p.missing,
                            session=session,
                            report=log,
                            progress=prog,
                            stop=self.stop.is_set,
                            telemetry=lambda data: self.q.put(("telemetry", data)),
                            on_created=created,
                        ),
                        self.adb,
                        identity(p.source),
                        **options,
                    )
                    log("Backup complete. Starting byte-resumable destination phase.")
                    prog(0, 1)
                    phase_ready(self.adb, identity(p.target), **options)
                    self.q.put(
                        (
                            "resumedone",
                            journalled(
                                lambda session, created: resume_restore(
                                    self.adb,
                                    p.target.serial,
                                    backup["backup"],
                                    session=session,
                                    report=log,
                                    progress=prog,
                                    stop=self.stop.is_set,
                                    telemetry=lambda data: self.q.put(("telemetry", data)),
                                    on_created=created,
                                ),
                                self.adb,
                                identity(p.target),
                                **options,
                            ),
                        )
                    )
                else:
                    self.q.put(("complete", execute(self.adb, p, log, self.stop.is_set, prog, layout=layout)))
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
                    eta = "unknown" if value["eta"] is None else f"{value['eta']:.0f}s"
                    self.transfer_status.set(
                        f"{value['file']} · {value['file_bytes']:,}/{value['file_total']:,} bytes · {value['rate']/1024**2:.2f} MiB/s · ETA {eta} · {value['phase']}"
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
                    self.invalidate()
                    self.summary.set(
                        f'Verified {value["files"]} files; {value["reused"]} reused; {value["newly_copied"]} copied.'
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
                    self.summary.set(
                        f'{gib(value.size)} estimated · PC: {gib(value.host_free)} free (needs {gib(value.host_needed)}) · Phone: {gib(value.target_free)} free. Missing folders: {", ".join(value.missing) or "none"}.'
                    )
                    self.logline(f"Preflight passed: {value.source.label} → {value.target.label}.")
                    self.root.after(3500, self.scan)
                elif kind == "complete":
                    self.set_busy(False)
                    self.invalidate()
                    self.summary.set(f'Verified {value["files"]} files. Destination: {value["destination"]}')
                    self.logline(f'Local backup retained: {value["backup"]}')
                    self.root.after(100, self.scan)
                elif kind == "error":
                    self.set_busy(False)
                    self.transfer_status.set("Stopped or failed; see log.")
                    self.invalidate()
                    self.summary.set("Operation stopped or failed. See log for details.")
                    self.logline(value)
                    self.root.after(100, self.scan)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)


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
        create = messagebox.askyesnocancel(
            "Encrypted backups",
            "Create a new encrypted vault?\nYes: create in an empty private folder.\nNo: unlock an existing vault.\nCancel: exit.",
            parent=root,
        )
        if create is None:
            root.destroy()
            return 0
        folder = filedialog.askdirectory(
            parent=root, title="Select private ciphertext directory (not cloud sync)"
        )
        if not folder:
            root.destroy()
            return 0
        password = simpledialog.askstring(
            "Vault passphrase",
            "Enter vault passphrase (never stored by this application):",
            show="*",
            parent=root,
        )
        if password is None:
            root.destroy()
            return 0
        if create and password != simpledialog.askstring(
            "Confirm passphrase", "Repeat your new passphrase:", show="*", parent=root
        ):
            messagebox.showerror("Vault", "Passphrases do not match.", parent=root)
            root.destroy()
            return 1
        vault = Vault(folder)
        try:
            vault.open(password, create)
        except (VaultError, OSError) as e:
            messagebox.showerror("Vault not available", str(e), parent=root)
            root.destroy()
            return 1
        finally:
            del password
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
