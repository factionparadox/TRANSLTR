# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded binary transfers, with independently verified resume offsets."""
import hashlib, re, shlex
from engine import MigrationError

CHUNK=4*1024*1024

def prefix_hash(local, length):
    h=hashlib.sha256()
    with local.open('rb') as f:
        remaining=length
        while remaining:
            b=f.read(min(remaining,CHUNK))
            if not b: raise MigrationError('Local backup shortened during verification.')
            h.update(b); remaining-=len(b)
    return h.hexdigest()

def append_script(path, offset):
    q=shlex.quote(path)
    # Refuse symlinks and unexpected objects; create a new file without clobbering.
    # Check the size again immediately before appending.
    return (f'if [ -L {q} ]; then exit 81; fi; '
            f'if [ ! -e {q} ]; then [ {offset} -eq 0 ] || exit 82; '
            f'(set -C; : > {q}) || exit 83; fi; '
            f'[ -f {q} ] && [ "$(stat -c %s {q})" = {offset} ] || exit 84; '
            f'cat >> {q}')

def remote_size(adb,target,path):
    value=adb.shell(target,'stat','-c','%s',path)
    if not re.fullmatch(r'[0-9]+',value):raise MigrationError('Invalid partial file length.')
    return int(value)

def transfer_partial(adb,target,local,temp,info,exists,remote_hash,check,progress,chunk_size=CHUNK,margin=16*1024**2):
    if not 0<chunk_size<=CHUNK: raise ValueError('Invalid chunk size')
    size=info['bytes']; offset=0
    check()
    present=exists(adb,target,temp)
    if present:
        offset=remote_size(adb,target,temp)
        if offset>size or remote_hash(adb,target,temp)!=prefix_hash(local,offset):
            raise MigrationError('Partial file hash mismatch; retained without changes: '+temp)
    if adb.free(target)<size-offset+margin:raise MigrationError('Insufficient destination space for remaining file bytes.')
    progress(offset,0)
    with local.open('rb') as f:
        f.seek(offset)
        if not present and size==0:
            adb.binary_input(target,append_script(temp,0),b'')
        while offset<size:
            check(); data=f.read(min(chunk_size,size-offset))
            if not data:raise MigrationError('Local file shortened during transfer.')
            adb.binary_input(target,append_script(temp,offset),data)
            confirmed=remote_size(adb,target,temp)
            if confirmed!=offset+len(data):raise MigrationError('Unexpected partial length; retained: '+temp)
            offset=confirmed; progress(offset,len(data))
    check()
    if remote_hash(adb,target,temp)!=info['sha256']:raise MigrationError('Temporary file hash mismatch; retained: '+temp)
