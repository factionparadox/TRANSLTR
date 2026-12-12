# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile, unittest, shutil, shlex, hashlib
from pathlib import Path
from engine import MigrationError
from migrate import save_json, tree_hash
from resume import resume_restore, safe_relative
from test_structured import ExportFake

class ResumeFake(ExportFake):
    def __init__(self,root):super().__init__(root);self.pushes=0;self.fail_second=False;self.sent=[]
    def raw(self,s,script,timeout=12):
        if script.startswith('sha256sum < '):
            p=self.path(s,shlex.split(script)[2]);return hashlib.sha256(p.read_bytes()).hexdigest()+'  -'
        p=self.path(s,shlex.split(script)[3]);return 'FILE' if p.is_file() else 'OTHER' if p.exists() else 'ABSENT'
    def shell(self,s,*args,**kwargs):
        if args[0]=='mv':
            a,b=map(lambda x:self.path(s,x),args[-2:]);
            if not b.exists():a.rename(b)
            return ''
        return super().shell(s,*args,**kwargs)
    def run(self,*args,serial=None,timeout=12):
        if args[0]=='pull' and self.path(serial,args[-2]).is_dir():
            self.require(serial);shutil.copytree(self.path(serial,args[-2]),args[-1]);return ''
        return super().run(*args,serial=serial,timeout=timeout)
    def binary_input(self,s,script,data,timeout=90):
        self.require(s); self.pushes+=1
        path=self.path(s,shlex.split(script)[-1]); self.sent.append(len(data))
        if self.fail_second and self.pushes==2:
            with path.open('ab') as f:f.write(data[:max(1,len(data)//2)])
            raise MigrationError('Simulated cable disconnect')
        with path.open('ab') as f:f.write(data)
        if self.corrupt:path.write_bytes(b'bad')
        return ''

class TestResume(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name);self.adb=ResumeFake(self.root)
        self.backup=self.root/'backup'; d=self.backup/'files/Music';d.mkdir(parents=True);(d/'a.flac').write_bytes(b'a');(d/'b.flac').write_bytes(b'bcdef');save_json(self.backup/'manifest.json',{'format':1,'source':'S24','folders':['Music'],'files':tree_hash(self.backup/'files')})
    def restore(self,journal=None):return resume_restore(self.adb,'FP6',self.backup,journal)
    def test_restart_skips_verified(self):
        self.adb.fail_second=True
        with self.assertRaisesRegex(MigrationError,'disconnect'):self.restore()
        journal=next(self.backup.glob('resume-*.json'));self.adb.fail_second=False
        result=self.restore(journal);self.assertEqual(result['reused'],1);self.assertEqual(result['newly_copied'],1);self.assertEqual(self.adb.pushes,3);self.assertFalse(list(self.root.glob('FP6/sdcard/Music/Migration-*/.migration-*.part')));self.assertEqual(self.adb.sent,[1,5,3])
    def test_rehash_conflict(self):
        r=self.restore();p=next(self.root.glob('FP6/sdcard/Music/Migration-*/a.flac'));p.write_bytes(b'edited')
        with self.assertRaisesRegex(MigrationError,'conflicts'):self.restore(r['journal'])
        self.assertEqual(p.read_bytes(),b'edited')
    def test_manifest_changed(self):
        r=self.restore();p=self.backup/'manifest.json';p.write_text(p.read_text()+'\n')
        with self.assertRaisesRegex(MigrationError,'does not match'):self.restore(r['journal'])
    def test_same_device(self):
        with self.assertRaises(MigrationError):resume_restore(self.adb,'S24',self.backup)
    def test_path(self):
        for p in ['Music/../x','/Music/x','Music','Music/a//b','Music/a\nb']:
            with self.assertRaises(MigrationError):safe_relative(p)
    def test_hash_failure(self):
        self.adb.corrupt=True
        with self.assertRaisesRegex(MigrationError,'Unexpected partial length|hash mismatch'):self.restore()
        self.assertFalse(list(self.root.glob('FP6/sdcard/Music/Migration-*/a.flac')))
