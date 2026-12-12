# SPDX-License-Identifier: GPL-3.0-or-later
"""File-level resumable restore of a fully verified host backup."""
from pathlib import Path, PurePosixPath
import hashlib, json, re, shlex, time, uuid
from engine import MigrationError, FOLDERS
from extensions import inspect_backup
from migrate import save_json

ID=re.compile(r'[0-9a-f]{12}\Z')
MARGIN=16*1024**2

def manifest_digest(root):
    return hashlib.sha256((root/'manifest.json').read_bytes()).hexdigest()

def safe_relative(name):
    p=PurePosixPath(name)
    if p.is_absolute() or str(p)!=name or len(p.parts)<2 or p.parts[0] not in FOLDERS or any(x in ('.','..') for x in p.parts) or any(ord(c)<32 or ord(c)==127 for c in name):
        raise MigrationError('Unsupported backup path: '+repr(name))
    return p

def exists(adb,target,path):
    q=shlex.quote(path)
    value=adb.raw(target,f'if [ -L {q} ]; then echo UNSAFE; elif [ -f {q} ]; then echo FILE; elif [ -e {q} ]; then echo OTHER; else echo ABSENT; fi')
    if value not in ('FILE','ABSENT'):raise MigrationError('Unexpected destination object: '+path)
    return value=='FILE'

def remote_hash(adb,target,path):
    # stdin avoids filename escaping in sha256sum output.
    value=adb.raw(target,'sha256sum < '+shlex.quote(path),timeout=None)
    m=re.fullmatch(r'([a-fA-F0-9]{64})\s+-',value.strip())
    if not m:raise MigrationError('Unexpected remote SHA-256 response.')
    return m.group(1).lower()

def resume_restore(adb,target,root,session=None,report=lambda s:None,progress=lambda n,t:None,stop=lambda:False):
    root,m=inspect_backup(root)
    paths={k:safe_relative(k) for k in m['files']}
    signature=manifest_digest(root)
    rows=[d for d in adb.discover() if d.serial==target and d.ready]
    if target==m['source'] or len(rows)!=1:raise MigrationError('Choose a ready destination different from the original source.')
    identity=[rows[0].manufacturer,rows[0].model]
    if session:
        session=Path(session).resolve()
        if session.parent!=root or not re.fullmatch(r'resume-[0-9a-f]{12}\.json',session.name):raise MigrationError('Select a resume journal inside the chosen backup.')
        token=session.stem.removeprefix('resume-'); state=json.loads(session.read_text())
        if state.get('format')!=1 or state.get('target')!=target or state.get('identity')!=identity or state.get('manifest_sha256')!=signature or state.get('id')!=token:raise MigrationError('Resume journal does not match the backup or destination.')
    else:
        token=uuid.uuid4().hex[:12]; session=root/('resume-'+token+'.json')
        state={'format':1,'id':token,'target':target,'identity':identity,'manifest_sha256':signature,'status':'incomplete','verified':[]}
        # Journal is written before transfer. New folder allocation must succeed before any file write.
        for folder in m['folders']:
            adb.require(target);adb.shell(target,'mkdir','-p','/sdcard/'+folder);adb.shell(target,'mkdir','/sdcard/'+folder+'/Migration-'+token)
        save_json(session,state)
    if not ID.fullmatch(token):raise MigrationError('Invalid resume identifier.')
    total=sum(v['bytes'] for v in m['files'].values()); done=0; newly=0; skipped=0; start=time.monotonic(); verified=[]
    def check():
        if stop():raise MigrationError('Stopped between files; resume using the saved journal.')
        adb.require(target)
    try:
        progress(0,max(total,1));state['verified']=verified;state['status']='incomplete';save_json(session,state)
        for key,p in paths.items():
            check(); info=m['files'][key]; local=root/'files'/key
            final='/sdcard/'+p.parts[0]+'/Migration-'+token+'/'+str(PurePosixPath(*p.parts[1:]))
            parent=final.rsplit('/',1)[0]
            if exists(adb,target,final):
                if remote_hash(adb,target,final)!=info['sha256']:raise MigrationError('Existing file conflicts; not overwritten: '+final)
                skipped+=1
            else:
                if adb.free(target)<info['bytes']+MARGIN:raise MigrationError('Insufficient destination space for next file.')
                adb.shell(target,'mkdir','-p',parent)
                temp=parent+'/.migration-'+uuid.uuid4().hex+'.part'
                if exists(adb,target,temp):raise MigrationError('Unexpected temporary path collision.')
                report('Copying '+key)
                adb.run('push',str(local),temp,serial=target,timeout=None)
                check()
                if remote_hash(adb,target,temp)!=info['sha256']:raise MigrationError('Temporary file hash mismatch; retained: '+temp)
                # Do not replace a file that appeared in the meantime; retain the temp if there is a conflict.
                if exists(adb,target,final):raise MigrationError('Destination appeared during transfer; not overwritten.')
                adb.shell(target,'mv','-n','-T',temp,final)
                if not exists(adb,target,final) or remote_hash(adb,target,final)!=info['sha256']:raise MigrationError('Final file could not be verified.')
                newly+=1
            verified.append(key);done+=info['bytes'];save_json(session,state);progress(done,max(total,1))
            elapsed=max(time.monotonic()-start,.001); rate=done/elapsed; eta=(total-done)/rate if rate else 0
            report(f'{len(verified)}/{len(paths)} verified; effective rate {rate/1024**2:.2f} MiB/s; estimated {eta:.0f}s remaining (file-boundary estimate).')
        state.update(status='verified',files=len(verified),newly_copied=newly,reused=skipped);state.pop('error',None);save_json(session,state)
        return {'files':len(verified),'destination':'Standard folders / Migration-'+token,'backup':str(root),'journal':str(session),'reused':skipped,'newly_copied':newly}
    except Exception as e:
        state.update(status='incomplete',error=str(e));save_json(session,state)
        raise MigrationError(f'{e}\nResume journal: {session}\nPartial .part files are retained; original backup unchanged.') from e
