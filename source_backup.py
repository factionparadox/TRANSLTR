# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only, byte-resumable backup of selected Android shared files."""
import fcntl, hashlib, json, os, re, shlex, shutil, time, uuid
from pathlib import Path
from chunks import CHUNK, prefix_hash
from engine import FOLDERS, MigrationError
from migrate import save_json, tree_hash
from resume import remote_hash, safe_relative

MARGIN=16*1024**2

def list_files(adb, serial, folders):
    result=[]
    for folder in folders:
        if folder not in FOLDERS: raise MigrationError('Unsupported folder.')
        base='/sdcard/'+folder; q=shlex.quote(base)
        # Refuse symlink roots; find does not follow symlinks by default.
        script=f'if [ -L {q} ] || [ ! -d {q} ]; then exit 81; fi; find {q} -type f -print0'
        raw=adb.binary_output(serial,script,timeout=180)
        if raw and not raw.endswith(b'\0'): raise MigrationError('Incomplete file listing.')
        for item in raw.split(b'\0')[:-1]:
            try: path=item.decode('utf-8',errors='strict')
            except UnicodeError as e: raise MigrationError('Unsupported non-UTF-8 filename.') from e
            if not path.startswith(base+'/'):raise MigrationError('Unexpected source file path.')
            name=path.removeprefix('/sdcard/');safe_relative(name);result.append(name)
    if len(set(result))!=len(result):raise MigrationError('Duplicate source file paths.')
    return sorted(result)

def stat_size(adb, serial, path):
    q=shlex.quote(path)
    text=adb.raw(serial,f'[ ! -L {q} ] && [ -f {q} ] && stat -c %s {q}')
    if not text.isascii() or not text.isdecimal():raise MigrationError('Invalid source file size.')
    return int(text)

def read_range(adb, serial, path, offset, length):
    if offset<0 or not 0<length<=CHUNK:raise ValueError('Invalid byte range.')
    q=shlex.quote(path)
    cmd=f'[ ! -L {q} ] && [ -f {q} ] && dd if={q} bs=4194304 skip={offset} count={length} iflag=skip_bytes,count_bytes status=none'
    data=adb.binary_output(serial,cmd,timeout=90)
    if len(data)!=length:raise MigrationError('Short or unexpected USB read; source may have changed.')
    return data

def remote_prefix_hash(adb, serial, path, length):
    q=shlex.quote(path)
    # pipefail ensures a failed dd cannot look like a successful hash of short input.
    cmd=f'set -o pipefail || exit 80; [ ! -L {q} ] && [ -f {q} ] && dd if={q} bs=4194304 count={length} iflag=count_bytes status=none | sha256sum'
    result=adb.raw(serial,cmd,timeout=None)
    match=re.fullmatch(r'([a-fA-F0-9]{64})\s+-',result.strip())
    if not match:raise MigrationError('Unexpected prefix SHA-256 response.')
    return match[1].lower()

def safe_host(root, name):
    p=root
    for component in safe_relative(name).parts:
        p=p/component
        if p.is_symlink():raise MigrationError('Unexpected local symbolic link: '+str(p))
    return p

def snapshot(adb, serial, folders, check, report):
    paths=list_files(adb,serial,folders); records={}
    for i,name in enumerate(paths,1):
        check();report(f'Indexing source {i}/{len(paths)}: {name}')
        remote='/sdcard/'+name; size=stat_size(adb,serial,remote); digest=remote_hash(adb,serial,remote)
        if stat_size(adb,serial,remote)!=size:raise MigrationError('Source changed while indexing: '+name)
        records[name]={'bytes':size,'sha256':digest}
    if not records:raise MigrationError('No files found in the selected folders.')
    return records

def source_backup(adb, source, parent, folders=(), missing=(), session=None, report=lambda x:None, progress=lambda a,b:None, stop=lambda:False, telemetry=lambda x:None,on_created=lambda p:None):
    rows=[x for x in adb.discover() if x.serial==source and x.ready]
    if len(rows)!=1:raise MigrationError('Source must be uniquely connected, authorised and ready.')
    identity=[rows[0].manufacturer,rows[0].model]
    if session:
        root=Path(session).resolve()
        if not root.is_dir():raise MigrationError('Backup directory not found.')
    else:
        if not folders or not set(folders)<=set(FOLDERS):raise MigrationError('Select supported folders.')
        root=Path(parent).resolve()/('Android-migration-'+uuid.uuid4().hex[:12]);root.mkdir(mode=0o700)
    for child in ('files','.source-parts','source-journal.json','.source.lock','manifest.json'):
        if (root/child).is_symlink():raise MigrationError('Unsafe backup object: '+child)
    journal=root/'source-journal.json'
    def check():
        if stop():raise MigrationError('Stopped; local partial files retained.')
        adb.require(source)
    with (root/'.source.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError as e:raise MigrationError('Backup already in use.') from e
        if session:
            state=json.loads(journal.read_text());folders=state.get('folders',[]);missing=state.get('absent',[])
            if state.get('format')!=1 or state.get('source')!=source or state.get('identity')!=identity or not folders or not set(folders)<=set(FOLDERS):raise MigrationError('Backup journal does not match source phone.')
        else:
            state={'format':1,'source':source,'identity':identity,'folders':list(folders),'absent':list(missing),'status':'indexing','files':None}
            save_json(journal,state)
        on_created(root)
        try:
            if state['files'] is None:
                state['files']=snapshot(adb,source,folders,check,report);save_json(journal,state)
            records=state['files']
            for name,info in records.items():
                p=safe_relative(name)
                if p.parts[0] not in folders or type(info.get('bytes')) is not int or info['bytes']<0 or not isinstance(info.get('sha256'),str) or len(info['sha256'])!=64 or any(c not in '0123456789abcdef' for c in info['sha256']):raise MigrationError('Invalid journal file metadata.')
            data=root/'files';parts=root/'.source-parts';data.mkdir(exist_ok=True,mode=0o700);parts.mkdir(exist_ok=True,mode=0o700)
            for folder in folders:
                d=data/folder
                if d.is_symlink():raise MigrationError('Unsafe local folder: '+folder)
                d.mkdir(exist_ok=True,mode=0o700)
            total=sum(x['bytes'] for x in records.values());done=sent=0;start=time.monotonic();progress(0,max(1,total));state['status']='incomplete';save_json(journal,state)
            for name,info in records.items():
                check();remote='/sdcard/'+name;size=info['bytes'];digest=info['sha256'];final=safe_host(data,name)
                if stat_size(adb,source,remote)!=size or remote_hash(adb,source,remote)!=digest:raise MigrationError('Source file changed since initial snapshot: '+name)
                if final.exists():
                    if not final.is_file() or final.stat().st_size!=size or prefix_hash(final,size)!=digest:raise MigrationError('Conflicting local backup file: '+name)
                    done+=size;progress(done,max(1,total));continue
                temp=parts/(hashlib.sha256(name.encode()).hexdigest()+'.part')
                if temp.is_symlink() or (temp.exists() and not temp.is_file()):raise MigrationError('Unsafe local partial file.')
                offset=temp.stat().st_size if temp.exists() else 0
                if offset>size:raise MigrationError('Oversized local partial: '+name)
                if offset:
                    report('Verifying partial source backup: '+name)
                    check()
                    if prefix_hash(temp,offset)!=remote_prefix_hash(adb,source,remote,offset):raise MigrationError('Local partial prefix differs; retained: '+name)
                if shutil.disk_usage(root).free<size-offset+MARGIN:raise MigrationError('Insufficient local free space.')
                report('Backing up '+name)
                def update():
                    rate=sent/max(time.monotonic()-start,.001);progress(done+offset,max(total,1));telemetry({'file':name,'file_bytes':offset,'file_total':size,'bytes':done+offset,'total':total,'rate':rate,'eta':(total-done-offset)/rate if rate else None,'phase':'source backup (not yet verified)'})
                update()
                with temp.open('ab' if temp.exists() else 'xb') as f:
                    while offset<size:
                        check();buf=read_range(adb,source,remote,offset,min(CHUNK,size-offset));f.write(buf);f.flush();os.fsync(f.fileno());offset+=len(buf);sent+=len(buf);update()
                check()
                if prefix_hash(temp,size)!=digest or stat_size(adb,source,remote)!=size or remote_hash(adb,source,remote)!=digest:raise MigrationError('Source/backup hash mismatch: '+name)
                final.parent.mkdir(parents=True,exist_ok=True)
                # Atomic no-clobber publication on the same host filesystem.
                os.link(temp,final);temp.unlink();done+=size;progress(done,max(total,1))
            check()
            if list_files(adb,source,folders)!=sorted(records):raise MigrationError('Source file list changed during backup. Start a new backup to include changes.')
            if tree_hash(data)!=records:raise MigrationError('Local backup contents do not match snapshot.')
            manifest={'format':1,'source':source,'folders':list(folders),'absent':list(missing),'files':records}
            save_json(root/'manifest.json',manifest);state['status']='verified';state.pop('error',None);save_json(journal,state)
            return {'status':'backup ready','backup':str(root),'files':len(records),'bytes':total,'destination':None}
        except Exception as e:
            state['status']='incomplete';state['error']=str(e);save_json(journal,state)
            raise MigrationError(f'{e}\nResume source backup from: {root}') from e
