#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in USB smoke check with a known synthetic fixture, never personal data.
Default: read-only device discovery. --make-fixture: local only. --exercise: requires
one Samsung and one Fairphone, explicit confirmation; writes only a new target folder.
"""
import argparse, hashlib, json, os, tempfile, uuid
from pathlib import Path
from engine import USBADB, MigrationError, default_pair
from source_backup import read_range, stat_size, remote_prefix_hash
from resume import remote_hash, exists
from chunks import CHUNK, transfer_partial

NAME='migration-hardware-fixture.bin'
# Include every byte value, NUL and CR/LF; use >2 chunks and a non-aligned tail.
FIXTURE=(bytes(range(256))*((2*CHUNK)//256))+bytes(range(37))
SHA=hashlib.sha256(FIXTURE).hexdigest()

def make_fixture(parent):
    p=Path(parent)/NAME
    with p.open('xb') as f:f.write(FIXTURE)
    return p

def probe(adb):
    devices=adb.discover()
    print(json.dumps([{'manufacturer':d.manufacturer,'model':d.model,'state':d.state,'transport':d.transport,'detail':d.detail} for d in devices],indent=2))
    source,target=default_pair(devices)
    if not source or not target:raise MigrationError('Expected one ready Samsung and one ready Fairphone; no writes performed.')
    adb.require_pair(source,target)
    print('PASS: two distinct USB Android devices are ready. This is not a transfer test.')
    return source,target

def exercise(adb,source,target):
    src='/sdcard/Download/'+NAME
    def check():adb.require_pair(source,target)
    check()
    if stat_size(adb,source,src)!=len(FIXTURE) or remote_hash(adb,source,src)!=SHA:
        raise MigrationError('Source fixture is absent or different; no destination writes performed.')
    with tempfile.TemporaryDirectory(prefix='migration-hardware-') as tmp:
        local=Path(tmp)/NAME
        with local.open('xb') as f:
            for offset in range(0,len(FIXTURE),CHUNK):
                check();f.write(read_range(adb,source,src,offset,min(CHUNK,len(FIXTURE)-offset)))
        if local.read_bytes()!=FIXTURE or remote_prefix_hash(adb,source,src,CHUNK+3)!=hashlib.sha256(FIXTURE[:CHUNK+3]).hexdigest():
            raise MigrationError('Source binary or prefix verification failed; no destination writes performed.')
        print('PASS: source binary reads and non-aligned prefix hash.')
        print('This will create ONE new test folder on the Fairphone and leave it there. Existing files and source are untouched.')
        if input('Type TEST to continue: ')!='TEST':raise MigrationError('Cancelled before destination writes.')
        check();folder='/sdcard/Download/Migration-hardware-'+uuid.uuid4().hex[:12]
        adb.shell(target,'mkdir',folder); part=folder+'/'+NAME+'.part'; info={'bytes':len(FIXTURE),'sha256':SHA}
        stopped=False
        class IntentionalStop(Exception):pass
        def pause(offset,delta):
            if offset>=CHUNK:raise IntentionalStop()
        try:transfer_partial(adb,target,local,part,info,exists,remote_hash,check,pause)
        except IntentionalStop:stopped=True
        if not stopped:raise MigrationError('Expected intentional stop did not occur.')
        if stat_size(adb,target,part)!=CHUNK:raise MigrationError('Incorrect partial size.')
        print('PASS: intentional stop left a 4 MiB partial file.')
        offsets=[]
        transfer_partial(adb,target,local,part,info,exists,remote_hash,check,lambda n,d:offsets.append((n,d)))
        if not offsets or offsets[0]!=(CHUNK,0) or remote_hash(adb,target,part)!=SHA:raise MigrationError('Resume verification failed.')
        final=folder+'/'+NAME
        if exists(adb,target,final):raise MigrationError('Unexpected destination conflict; no overwrite.')
        adb.shell(target,'mv','-n','-T',part,final)
        if remote_hash(adb,target,final)!=SHA or remote_hash(adb,source,src)!=SHA:raise MigrationError('Final hash mismatch.')
        print('PASS: destination resumed from verified offset; final and source SHA-256 match.')
        print('Synthetic destination retained:',final)
        print('No phone provider, real media, APK install or actual cable-disconnect test performed.')

def main():
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group();g.add_argument('--make-fixture',type=Path,metavar='LOCAL_DIRECTORY');g.add_argument('--exercise',action='store_true');a=p.parse_args()
    try:
        if a.make_fixture is not None:print(make_fixture(a.make_fixture));print('Copy this file manually to the Samsung internal Download folder.');return 0
        adb=USBADB();source,target=probe(adb)
        if a.exercise:exercise(adb,source,target)
        return 0
    except (MigrationError,OSError,EOFError) as e:print('NOT PASSED:',e);return 2
if __name__=='__main__':raise SystemExit(main())
