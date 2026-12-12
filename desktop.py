#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Graphical local migration application (Linux, Python/Tk)."""
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path
import queue, threading
from engine import USBADB, default_pair, prepare, execute, FOLDERS

HELP='''Prepare both phones (normal Android, not recovery or fastboot):
S24: Settings → About phone → Software information → tap Build number 7 times. Settings → Developer options → USB debugging. If blocked, temporarily disable Auto Blocker in Security and privacy.
Fairphone: finish iodéOS setup. Settings → About phone → tap Build number 7 times. Settings → System → Developer options → USB debugging (search Settings if needed).
Use two USB data cables to the computer. Unlock both phones and approve the USB debugging prompt for this computer. Keep them connected. No root or bootloader change needed.
If no devices appear: check cable, USB port, debugging, Auto Blocker and Linux udev rules. On completion, disable debugging and re-enable Auto Blocker if changed.'''

def gib(n): return f'{n/1024**3:.2f} GiB'

class App:
    def __init__(self,root,adb=None):
        self.root=root; self.adb=adb or USBADB(); self.q=queue.Queue(); self.busy=False; self.scanning=False; self.devices=[]; self.labels={}; self.plan=None; self.stop=threading.Event(); self.initialized=False
        root.title('Android migration · Desktop prototype v0.2'); root.geometry('1050x790'); root.minsize(790,660)
        root.protocol('WM_DELETE_WINDOW',self.close)
        style=ttk.Style(root); style.configure('Title.TLabel',font=('TkDefaultFont',17,'bold')); style.configure('Section.TLabel',font=('TkDefaultFont',11,'bold'))
        shell=ttk.Frame(root,padding=14); shell.pack(fill='both',expand=True)
        ttk.Label(shell,text='Android migration',style='Title.TLabel').pack(anchor='w')
        ttk.Label(shell,text='Local USB transfer  •  No cloud account  •  No source deletion').pack(anchor='w',pady=(0,9))
        prep=ttk.LabelFrame(shell,text='1   Prepare and connect',padding=8); prep.pack(fill='x')
        ttk.Label(prep,text='Both phones: finish setup, enable USB debugging, unlock and approve this computer.\nS24: temporarily disable Auto Blocker if it prevents debugging. Connect two USB data cables.',wraplength=950).pack(anchor='w')
        bar=ttk.Frame(prep); bar.pack(fill='x',pady=(5,0)); ttk.Button(bar,text='Full setup instructions',command=lambda:messagebox.showinfo('Phone preparation',HELP,parent=root)).pack(side='left')
        self.refresh=ttk.Button(bar,text='Refresh devices',command=self.scan); self.refresh.pack(side='left',padx=7)
        self.status=tk.StringVar(value='Looking for Android devices…'); ttk.Label(bar,textvariable=self.status,wraplength=650).pack(side='left',fill='x',expand=True)
        dev=ttk.LabelFrame(shell,text='2   Select source and destination',padding=8); dev.pack(fill='x',pady=8)
        self.tree=ttk.Treeview(dev,columns=('model','serial','state','detail'),show='headings',height=3)
        for col,title,width in [('model','Device',150),('serial','Serial',145),('state','State',115),('detail','What to do',475)]: self.tree.heading(col,text=title); self.tree.column(col,width=width,stretch=col=='detail')
        self.tree.pack(fill='x'); self.tree.bind('<<TreeviewSelect>>',self.show_detail)
        self.device_detail=tk.StringVar(value='Select a row for its full status.'); ttk.Label(dev,textvariable=self.device_detail,wraplength=940).pack(fill='x',pady=(3,0))
        selectors=ttk.Frame(dev); selectors.pack(fill='x',pady=(5,0)); selectors.columnconfigure(1,weight=1); selectors.columnconfigure(3,weight=1)
        self.source=tk.StringVar(); self.target=tk.StringVar()
        ttk.Label(selectors,text='FROM').grid(row=0,column=0,padx=(0,5)); self.src=ttk.Combobox(selectors,textvariable=self.source,state='readonly'); self.src.grid(row=0,column=1,sticky='ew')
        ttk.Label(selectors,text='TO').grid(row=0,column=2,padx=9); self.dst=ttk.Combobox(selectors,textvariable=self.target,state='readonly'); self.dst.grid(row=0,column=3,sticky='ew')
        for w in (self.src,self.dst): w.bind('<<ComboboxSelected>>',lambda e:self.invalidate())
        data=ttk.LabelFrame(shell,text='3   Select shared files and backup location',padding=8); data.pack(fill='x')
        self.vars={f:tk.BooleanVar(value=f in ('DCIM','Pictures','Movies','Music','Documents','Download')) for f in FOLDERS}; self.checks=[]
        for i,(f,v) in enumerate(self.vars.items()):
            w=ttk.Checkbutton(data,text=f,variable=v,command=self.invalidate); w.grid(row=i//4,column=i%4,sticky='w',padx=5); self.checks.append(w)
        self.parent=tk.StringVar(value=str(Path.home())); ttk.Label(data,text='Computer backup folder:').grid(row=3,column=0,sticky='w',pady=5)
        self.entry=ttk.Entry(data,textvariable=self.parent); self.entry.grid(row=3,column=1,columnspan=2,sticky='ew',padx=5); data.columnconfigure(2,weight=1)
        self.browse=ttk.Button(data,text='Browse…',command=self.browse_dir); self.browse.grid(row=3,column=3,sticky='e'); self.parent.trace_add('write',lambda *a:self.invalidate())
        ttk.Label(data,text='This build copies shared files and lists installed apps. Messages, contacts, APK installation and private app data are not migrated.').grid(row=4,column=0,columnspan=4,sticky='w')
        run=ttk.LabelFrame(shell,text='4   Check and transfer',padding=8); run.pack(fill='both',expand=True,pady=(8,0))
        controls=ttk.Frame(run); controls.pack(fill='x'); self.pre=ttk.Button(controls,text='Check readiness & space',command=self.preflight); self.pre.pack(side='left'); self.go=ttk.Button(controls,text='Begin verified transfer',command=self.start,state='disabled'); self.go.pack(side='left',padx=8); self.cancel=ttk.Button(controls,text='Stop after current operation',command=self.request_stop,state='disabled'); self.cancel.pack(side='left')
        self.progress=ttk.Progressbar(run,mode='indeterminate'); self.progress.pack(fill='x',pady=6)
        self.summary=tk.StringVar(value='Select two ready devices. Destination files will be placed in a NEW Download/Migration-… folder.'); ttk.Label(run,textvariable=self.summary,wraplength=960).pack(anchor='w',fill='x')
        logframe=ttk.Frame(run); logframe.pack(fill='both',expand=True,pady=(5,0)); self.log=tk.Text(logframe,height=5,wrap='word',state='disabled'); self.log.pack(side='left',fill='both',expand=True); scroll=ttk.Scrollbar(logframe,command=self.log.yview); scroll.pack(side='right',fill='y'); self.log.configure(yscrollcommand=scroll.set)
        self.root.after(100,self.poll); self.root.after(50,self.scan)
    def logline(self,s):
        self.log.configure(state='normal'); self.log.insert('end',s+'\n'); self.log.see('end'); self.log.configure(state='disabled')
    def show_detail(self,_=None):
        sel=self.tree.selection()
        if sel:
            d=next((x for x in self.devices if x.serial==sel[0]),None)
            if d: self.device_detail.set(f'{d.label} | {d.transport} | Android {d.android or "unknown"} | {d.detail}')
    def invalidate(self):
        self.plan=None; self.go.configure(state='disabled')
        if not self.busy:self.summary.set('Run readiness & space check before transfer. Destination: a new Download/Migration-… folder.')
    def browse_dir(self):
        p=filedialog.askdirectory(initialdir=self.parent.get(),parent=self.root)
        if p:self.parent.set(p)
    def scan(self):
        if self.busy or self.scanning:return
        self.scanning=True; self.refresh.configure(state='disabled')
        def job():
            try:self.q.put(('devices',self.adb.discover()))
            except Exception as e:self.q.put(('scanerror',str(e)))
        threading.Thread(target=job,daemon=True).start()
    def update_devices(self,devices):
        old_pair=(self.labels.get(self.source.get()),self.labels.get(self.target.get())); old_ready={(d.serial,d.state,d.model,d.manufacturer) for d in self.devices}
        self.devices=devices; new_ready={(d.serial,d.state,d.model,d.manufacturer) for d in devices}
        if old_ready!=new_ready:self.invalidate()
        for row in self.tree.get_children():self.tree.delete(row)
        seen=set()
        for d in devices:
            if d.serial in seen:continue
            seen.add(d.serial); self.tree.insert('', 'end',iid=d.serial,values=(d.label,d.serial,d.state,d.detail))
        self.labels={f'{d.label} [{d.serial}]':d.serial for d in devices if d.ready and sum(x.serial==d.serial for x in devices)==1}
        reverse={v:k for k,v in self.labels.items()}; self.src.configure(values=list(self.labels)); self.dst.configure(values=list(self.labels))
        if not self.initialized and len(self.labels)>=2:
            auto=default_pair(devices)
            if all(s in reverse for s in auto):old_pair=auto; self.initialized=True
        self.source.set(reverse.get(old_pair[0],'')); self.target.set(reverse.get(old_pair[1],''))
        self.status.set(f'{len(devices)} detected; {len(self.labels)} ready.' if devices else 'No devices detected — check setup, cables and debugging.')
        self.pre.configure(state='normal' if len(self.labels)>=2 else 'disabled')
    def set_busy(self,value):
        self.busy=value
        for w in self.checks+[self.entry,self.browse,self.pre,self.refresh]:w.configure(state='disabled' if value else 'normal')
        for w in (self.src,self.dst):w.configure(state='disabled' if value else 'readonly')
        self.go.configure(state='disabled'); self.cancel.configure(state='disabled')
        if value:self.progress.start(12)
        else:self.progress.stop()
    def preflight(self):
        if self.busy or self.scanning:return
        a,b=self.labels.get(self.source.get()),self.labels.get(self.target.get())
        if not a or not b or a==b:messagebox.showerror('Select phones','Choose two different ready devices.',parent=self.root);return
        folders=[f for f,v in self.vars.items() if v.get()]; parent=self.parent.get()
        self.initialized=True; self.invalidate(); self.set_busy(True); self.summary.set('Checking Android readiness and estimating required space…')
        def job():
            try:self.q.put(('plan',prepare(self.adb,a,b,folders,parent)))
            except Exception as e:self.q.put(('error',str(e)))
        threading.Thread(target=job,daemon=True).start()
    def start(self):
        p=self.plan
        if not p or self.busy or self.scanning:return
        if not messagebox.askyesno('Confirm direction',f'FROM {p.source.label} [{p.source.serial}]\nTO {p.target.label} [{p.target.serial}]\n\nCopy {gib(p.size)} (estimate) into a new folder. Source files will not be deleted. Keep both phones attached. Proceed?',parent=self.root):return
        self.set_busy(True); self.stop.clear(); self.cancel.configure(state='normal'); self.summary.set('Transferring — progress is shown by operation, not an estimated percentage.')
        def job():
            try:self.q.put(('complete',execute(self.adb,p,lambda s:self.q.put(('log',s)),self.stop.is_set)))
            except Exception as e:self.q.put(('error',str(e)))
        threading.Thread(target=job,daemon=True).start()
    def request_stop(self):
        self.stop.set(); self.cancel.configure(state='disabled'); self.logline('Stop requested. Current ADB operation must finish first.')
    def close(self):
        if self.busy:messagebox.showinfo('Operation in progress','Stop after the current operation and wait for it to finish before closing.',parent=self.root)
        else:self.root.destroy()
    def poll(self):
        try:
            while True:
                kind,value=self.q.get_nowait()
                if kind in ('devices','scanerror'):
                    self.scanning=False; self.refresh.configure(state='normal')
                    if kind=='devices':self.update_devices(value)
                    else:self.update_devices([]); self.status.set(value)
                    self.root.after(3500,self.scan)
                elif kind=='log':self.logline(value)
                elif kind=='plan':
                    self.set_busy(False); self.plan=value; self.go.configure(state='normal')
                    self.summary.set(f'{gib(value.size)} estimated · PC: {gib(value.host_free)} free (needs {gib(value.host_needed)}) · Phone: {gib(value.target_free)} free. Missing folders: {", ".join(value.missing) or "none"}.')
                    self.logline(f'Preflight passed: {value.source.label} → {value.target.label}.'); self.root.after(3500,self.scan)
                elif kind=='complete':
                    self.set_busy(False); self.invalidate(); self.summary.set(f'Verified {value["files"]} files. Destination: {value["destination"]}'); self.logline(f'Local backup retained: {value["backup"]}'); self.root.after(100,self.scan)
                elif kind=='error':
                    self.set_busy(False); self.invalidate(); self.summary.set('Operation stopped or failed. See log for details.'); self.logline(value); self.root.after(100,self.scan)
        except queue.Empty:pass
        self.root.after(100,self.poll)

if __name__=='__main__':
    root=tk.Tk(); App(root); root.mainloop()
