import tempfile,unittest,hashlib
from pathlib import Path
from hardware_check import make_fixture,FIXTURE,SHA,NAME,probe
from engine import Device,MigrationError
class ProbeFake:
    def __init__(self,devices):self.devices=devices;self.pair=None
    def discover(self):return self.devices
    def require_pair(self,s,t):self.pair=(s,t)
class HardwareTests(unittest.TestCase):
    def test_fixture_is_exclusive(self):
        with tempfile.TemporaryDirectory() as t:
            p=make_fixture(t);self.assertEqual(p.name,NAME);self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(),SHA)
            with self.assertRaises(FileExistsError):make_fixture(t)
            self.assertEqual(p.read_bytes(),FIXTURE)
    def test_probe_selects_pair(self):
        a=ProbeFake([Device('one','ready','S24','Samsung',transport='USB'),Device('two','ready','FP6','Fairphone',transport='USB')]);self.assertEqual(probe(a),('one','two'));self.assertEqual(a.pair,('one','two'))
    def test_probe_refuses_ambiguous(self):
        a=ProbeFake([Device('one','ready','S24','Samsung',transport='USB')]);
        with self.assertRaises(MigrationError):probe(a)
        self.assertIsNone(a.pair)
