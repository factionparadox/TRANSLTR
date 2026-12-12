# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib, subprocess, tempfile, unittest
from pathlib import Path
from chunks import append_script,transfer_partial
from engine import MigrationError
from test_resume import ResumeFake
from resume import exists,remote_hash,resume_restore
from migrate import save_json,tree_hash

class ChunkTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.fake=ResumeFake(self.root);self.local=self.root/'data';self.local.write_bytes(bytes(range(256))*16)
        self.info={'bytes':4096,'sha256':hashlib.sha256(self.local.read_bytes()).hexdigest()};self.temp='/sdcard/Download/.part';self.remote=self.fake.path('FP6',self.temp);self.events=[]
    def send(self,stop=lambda:None):
        return transfer_partial(self.fake,'FP6',self.local,self.temp,self.info,exists,remote_hash,stop,lambda a,b:self.events.append((a,b)),chunk_size=1024)
    def test_multiple_chunks_and_progress(self):
        self.send();self.assertEqual(self.fake.sent,[1024]*4);self.assertEqual(self.events,[(0,0),(1024,1024),(2048,1024),(3072,1024),(4096,1024)]);self.assertEqual(self.remote.read_bytes(),self.local.read_bytes())
    def test_mid_chunk_disconnect(self):
        self.fake.fail_second=True
        with self.assertRaisesRegex(MigrationError,'disconnect'):self.send()
        self.assertEqual(self.remote.stat().st_size,1536);self.fake.fail_second=False;self.events.clear();self.send();self.assertEqual(self.events[0],(1536,0));self.assertEqual(sum(x[1] for x in self.events),2560);self.assertEqual(self.remote.read_bytes(),self.local.read_bytes())
    def test_wrong_prefix_refused(self):
        self.remote.write_bytes(b'wrong')
        with self.assertRaisesRegex(MigrationError,'hash mismatch'):self.send()
        self.assertEqual(self.remote.read_bytes(),b'wrong');self.assertFalse(self.fake.sent)
    def test_oversize_refused(self):
        self.remote.write_bytes(b'x'*4097)
        with self.assertRaisesRegex(MigrationError,'hash mismatch'):self.send()
    def test_free_space_remaining(self):
        self.remote.write_bytes(self.local.read_bytes()[:3072]);self.fake.available=16*1024**2+1024;self.send();self.assertEqual(self.fake.sent,[1024])
    def test_zero_length(self):
        self.local.write_bytes(b'');self.info={'bytes':0,'sha256':hashlib.sha256(b'').hexdigest()};self.send();self.assertTrue(self.remote.is_file());self.assertEqual(self.remote.stat().st_size,0)
    def test_stop_between_chunks(self):
        def stop():
            if self.fake.sent:raise MigrationError('Stop')
        with self.assertRaisesRegex(MigrationError,'Stop'):self.send(stop)
        self.assertEqual(self.remote.stat().st_size,1024)
    def test_shell_binary_and_quoting(self):
        p=self.root/"test ' $ ; name";data=bytes(range(256))*3
        for offset in (0,len(data)):
            r=subprocess.run(['sh','-c',append_script(str(p),offset)],input=data,capture_output=True);self.assertEqual(r.returncode,0,r.stderr)
        self.assertEqual(p.read_bytes(),data*2)
        r=subprocess.run(['sh','-c',append_script(str(p),1)],input=b'bad',capture_output=True);self.assertNotEqual(r.returncode,0);self.assertEqual(p.read_bytes(),data*2)
    def test_shell_symlink_refusal(self):
        p=self.root/'link';p.symlink_to(self.local);r=subprocess.run(['sh','-c',append_script(str(p),4096)],input=b'bad',capture_output=True);self.assertNotEqual(r.returncode,0);self.assertEqual(self.local.stat().st_size,4096)
