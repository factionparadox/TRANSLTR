# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib, shlex, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from test_resume import ResumeFake
from source_backup import source_backup, read_range, list_files, CHUNK
from engine import MigrationError, USBADB
from extensions import inspect_backup
from resume import resume_restore

class SourceFake(ResumeFake):
    def __init__(self,root):
        super().__init__(root);self.reads=[];self.fail_at=None
    def binary_output(self,s,script,timeout=90):
        self.require(s)
        if '; find ' in script:
            base=shlex.split(script.split('; find ',1)[1])[0]
            root=self.path(s,base)
            return b''.join((base+'/'+p.relative_to(root).as_posix()).encode()+b'\0' for p in sorted(root.rglob('*')) if p.is_file() and not p.is_symlink())
        args=shlex.split(script.split(' && dd ',1)[1]);opts=dict(x.split('=',1) for x in args);offset=int(opts['skip']);n=int(opts['count']);self.reads.append((opts['if'],offset,n))
        if self.fail_at==len(self.reads):raise MigrationError('Simulated source USB disconnect')
        with self.path(s,opts['if']).open('rb') as f:f.seek(offset);return f.read(n)
    def raw(self,s,script,timeout=12):
        if script.startswith('set -o pipefail'):
            args=shlex.split(script.split(' && dd ',1)[1].split(' | ',1)[0]);opts=dict(x.split('=',1) for x in args)
            with self.path(s,opts['if']).open('rb') as f:return hashlib.sha256(f.read(int(opts['count']))).hexdigest()+'  -'
        if ' && stat -c %s ' in script:return str(self.path(s,shlex.split(script)[-1]).stat().st_size)
        return super().raw(s,script,timeout)

class TestSource(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name);self.fake=SourceFake(self.root);self.music=self.fake.path('S24','/sdcard/Music/track with spaces.flac');self.music.write_bytes(bytes(range(256))*(CHUNK//256*2+4));self.events=[]
    def backup(self,session=None):return source_backup(self.fake,'S24',self.root,['Music','Download'],session=session,telemetry=self.events.append)
    def interrupted(self):
        self.fake.fail_at=2
        with self.assertRaisesRegex(MigrationError,'disconnect'):self.backup()
        root=next(self.root.glob('Android-migration-*'));self.assertFalse((root/'manifest.json').exists());self.fake.fail_at=None;return root
    def test_roundtrip(self):
        r=self.backup();root,m=inspect_backup(r['backup']);self.assertEqual(m['files']['Music/track with spaces.flac']['sha256'],hashlib.sha256(self.music.read_bytes()).hexdigest());self.assertTrue((root/'files/Download').is_dir());self.assertEqual(self.events[-1]['file_bytes'],self.music.stat().st_size);self.assertFalse(self.fake.writes);out=resume_restore(self.fake,'FP6',root);self.assertEqual(out['files'],1);self.assertTrue(all(x[0]=='FP6' for x in self.fake.writes))
    def test_resume(self):
        root=self.interrupted();p=next((root/'.source-parts').glob('*.part'));self.assertEqual(p.stat().st_size,CHUNK);self.fake.reads.clear();self.events.clear();r=self.backup(root);self.assertEqual(self.events[0]['file_bytes'],CHUNK);self.assertEqual([x[1] for x in self.fake.reads],[CHUNK,2*CHUNK]);self.assertEqual((root/'files/Music/track with spaces.flac').read_bytes(),self.music.read_bytes());self.assertEqual(r['status'],'backup ready')
    def test_partial_corrupt(self):
        root=self.interrupted();p=next((root/'.source-parts').glob('*.part'));p.write_bytes(b'corrupt')
        with self.assertRaisesRegex(MigrationError,'prefix differs'):self.backup(root)
        self.assertEqual(p.read_bytes(),b'corrupt');self.assertFalse((root/'manifest.json').exists())
    def test_changed_source(self):
        root=self.interrupted();self.music.write_bytes(b'changed')
        with self.assertRaisesRegex(MigrationError,'Source file changed'):self.backup(root)
        self.assertFalse((root/'manifest.json').exists())
    def test_wrong_device(self):
        root=self.interrupted()
        with self.assertRaisesRegex(MigrationError,'does not match'):source_backup(self.fake,'FP6',self.root,session=root)
    def test_cancel(self):
        with self.assertRaisesRegex(MigrationError,'Stopped'):source_backup(self.fake,'S24',self.root,['Music'],stop=lambda:True)
        self.assertFalse(self.fake.writes)
    def test_empty_file(self):
        self.music.write_bytes(b'');r=self.backup();root,m=inspect_backup(r['backup']);self.assertEqual(m['files']['Music/track with spaces.flac']['bytes'],0);self.assertEqual(self.fake.reads,[])
    def test_odd_names(self):
        path=self.music.with_name("quote ' $ ; é.flac");self.music.rename(path);r=self.backup();root,m=inspect_backup(r['backup']);self.assertEqual((root/'files/Music'/path.name).read_bytes(),path.read_bytes())
    def test_short_read(self):
        with patch.object(self.fake,'binary_output',return_value=b'a'):
            with self.assertRaisesRegex(MigrationError,'Short'):read_range(self.fake,'S24','/sdcard/Music/x',0,4)
    def test_local_symlink(self):
        root=self.interrupted();(root/'files/Music').rmdir();(root/'files/Music').symlink_to(self.root)
        with self.assertRaisesRegex(MigrationError,'Unsafe local folder'):self.backup(root)
    def test_raw_output_no_decoding(self):
        a=USBADB();a.require=lambda s:None
        with patch('engine.subprocess.run') as run:
            run.return_value.returncode=0;run.return_value.stdout=b'\0\xff\r\n';self.assertEqual(a.binary_output('S24','test'),b'\0\xff\r\n');self.assertEqual(run.call_args.args[0],['adb','-s','S24','shell','-T','test'])
