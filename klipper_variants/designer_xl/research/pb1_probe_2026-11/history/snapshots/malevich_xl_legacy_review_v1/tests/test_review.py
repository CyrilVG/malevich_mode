"""Offline tests of safe staging and G28 patch against exported user config."""
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

BUNDLE = Path(__file__).resolve().parents[1]
ORIGINAL_CONFIG = Path('/mnt/data/_xl_inspect/config/config')
ORIGINAL_MODS = Path('/mnt/data/_xl_inspect/legacy')

class SafeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / 'pi'
        c = self.home/'printer_data/config'
        e = self.home/'klipper/klippy/extras'
        c.mkdir(parents=True)
        e.mkdir(parents=True)
        for f in ORIGINAL_CONFIG.iterdir(): shutil.copy2(f,c/f.name)
        for f in ORIGINAL_MODS.iterdir():
            if f.name != 'mcu.py': shutil.copy2(f,e/f.name)
            else:
                (self.home/'klipper/klippy').mkdir(parents=True,exist_ok=True)
                shutil.copy2(f,self.home/'klipper/klippy/mcu.py')
        (c/'fluidd.cfg').write_text('[include ../../../fluidd-config/client.cfg]\n',encoding='utf-8')
        (self.home/'fluidd-config').mkdir()
        (self.home/'fluidd-config/client.cfg').write_text('[respond]\n',encoding='utf-8')
        self.active = {p:hashlib.sha256(p.read_bytes()).hexdigest() for p in c.glob('*.cfg')}
        self.active.update({p:hashlib.sha256(p.read_bytes()).hexdigest() for p in e.glob('*.py')})
    def tearDown(self): self.temp.cleanup()
    def run_tool(self,*args):
        return subprocess.run([sys.executable,str(BUNDLE/'review.py'),*args,'--home',str(self.home)],capture_output=True,text=True)
    def test_audit_no_write(self):
        p=self.run_tool('audit')
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn('NATIVE MCU threshold (trigger_analog): True',p.stdout)
        self.assertIn('G28 definitions: 2',p.stdout)
        self.assertIn('BLOCKER: force-cal depends',p.stdout)
        for f,h in self.active.items(): self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),h)
    def test_backup_snapshots(self):
        p=self.run_tool('backup')
        self.assertEqual(p.returncode,0,p.stderr)
        sessions=list((self.home/'malevich-xl-probe-review').glob('snapshot-*'))
        self.assertEqual(len(sessions),1)
        with tarfile.open(sessions[0]/'snapshot.tar.gz') as tf:
            self.assertIn('klipper/klippy/extras/malevich_xl_z_probe.py',tf.getnames())
            self.assertIn('printer_data/config/printer.cfg',tf.getnames())
        for f,h in self.active.items(): self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),h)
    def test_stage_inactive(self):
        p=self.run_tool('stage')
        self.assertEqual(p.returncode,0,p.stderr)
        sessions=list((self.home/'malevich-xl-probe-stage').glob('v0.2.2-*'))
        self.assertEqual(len(sessions),1)
        self.assertTrue((sessions[0]/'manifest.json').is_file())
        self.assertEqual((sessions[0]/'malevich_xl_z_probe.py').read_bytes(),(BUNDLE/'payload/malevich_xl_z_probe.py').read_bytes())
        for f,h in self.active.items(): self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),h)
    def test_g28_fix_and_rollback(self):
        f=self.home/'printer_data/config/printer.cfg'
        before=f.read_bytes()
        p=subprocess.run([sys.executable,str(BUNDLE/'fix_duplicate_g28.py'),'--config-dir',str(f.parent),'--backup-root',str(self.home/'backups'),'--apply'],capture_output=True,text=True)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(f.read_text().count('# DISABLED duplicate G28'),1)
        sessions=list((self.home/'backups').glob('g28-fix-*'))
        self.assertEqual(len(sessions),1)
        x=subprocess.run([sys.executable,str(BUNDLE/'fix_duplicate_g28.py'),'--rollback',str(sessions[0])],capture_output=True,text=True)
        self.assertEqual(x.returncode,0,x.stderr)
        self.assertEqual(f.read_bytes(),before)

if __name__=='__main__':unittest.main(verbosity=2)
