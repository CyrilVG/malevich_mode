import contextlib
import importlib.util
import io
import pathlib
import shutil
import sys
import tempfile
import unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('bridge_tool',ROOT/'bridge_tool.py')
tool=importlib.util.module_from_spec(spec);spec.loader.exec_module(tool)
LEGACY=ROOT/'tests/fixtures/malevich_xl_z_probe_legacy.py'

class TestInstaller(unittest.TestCase):
 def setUp(self):
    self.temp=tempfile.TemporaryDirectory()
    self.home=pathlib.Path(self.temp.name)/'home'
    self.target=self.home/'klipper/klippy/extras/malevich_xl_z_probe.py'
    self.target.parent.mkdir(parents=True)
    shutil.copy2(LEGACY,self.target)
    (self.home/'klipper/klippy/extras/trigger_analog.py').write_text('pass')
    self.cfg=self.home/'printer_data/config';self.cfg.mkdir(parents=True)
    (self.cfg/'printer.cfg').write_text('CURRENT')
    self.oldback=tool.BACKUP_ROOT
    tool.BACKUP_ROOT=pathlib.Path(self.temp.name)/'backups'
 def tearDown(self):
    tool.BACKUP_ROOT=self.oldback
    self.temp.cleanup()
 def test_install_backup_rollback(self):
    with contextlib.redirect_stdout(io.StringIO()):
        tool.install(self.home)
    self.assertEqual(tool.sha256(self.target),tool.sha256(tool.PATCH))
    dirs=list(tool.BACKUP_ROOT.iterdir());self.assertEqual(len(dirs),1)
    self.assertTrue((dirs[0]/'config_before.tar.gz').exists())
    with contextlib.redirect_stdout(io.StringIO()):
        tool.rollback(dirs[0],self.home)
    self.assertEqual(tool.sha256(self.target),tool.LEGACY_SHA)
    self.assertEqual((self.cfg/'printer.cfg').read_text(),'CURRENT')
 def test_does_not_overwrite_modified_module(self):
    self.target.write_text('different')
    with self.assertRaisesRegex(RuntimeError,'Refusing overwrite'):
        tool.install(self.home)
    self.assertFalse(tool.BACKUP_ROOT.exists())
 def test_does_not_overwrite_symlink(self):
    t=self.target.read_bytes()
    original=self.target.parent/'source.py';original.write_bytes(t)
    self.target.unlink();self.target.symlink_to(original)
    with self.assertRaisesRegex(RuntimeError,'symlink'):
        tool.install(self.home)

if __name__=='__main__':unittest.main()
