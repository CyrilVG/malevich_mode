#!/usr/bin/env python3
import ast
import subprocess
import tempfile
from pathlib import Path
import unittest
import sys
ROOT = Path(__file__).resolve().parents[1]

class ReleaseTests(unittest.TestCase):
    def test_module_parses_and_expected_code(self):
        s=(ROOT/'payload/malevich_xl_z_probe.py').read_text()
        tree=ast.parse(s)
        self.assertIn('batch_num=1)',s)
        self.assertNotIn('batch_num=8)',s)
        self.assertIn('return_to_origin=not points_command',s)
        self.assertIn("'XL_Z_PREHOME_CLEAR'",s)
        self.assertIn('probe_coarse_travel_mm',s)
        self.assertIn('probe_fine_travel_mm',s)
        self.assertIn('def _assert_standard_probe_xy(',s)
        self.assertIn('def _descend_bounded(',s)
        cl=[a for a in tree.body if isinstance(a,ast.ClassDef) and a.name=='MalevichXLZProbe']
        self.assertEqual(len(cl),1)
        meth=[m.name for m in cl[0].body if isinstance(m,ast.FunctionDef)]
        self.assertEqual(len(meth),len(set(meth)))
    def test_macro_one_and_parameters(self):
        s=(ROOT/'examples/xl_g28_macro.cfg.example').read_text()
        self.assertEqual(len(__import__('re').findall(r'(?m)^\[gcode_macro G28\]$',s)),1)
        self.assertIn('XL_Z_PREHOME_CLEAR DISTANCE=3 SPEED=2',s)
        self.assertIn('RETRACT=0.6 FINE_TRAVEL=1.5',s)
        self.assertIn('XL_Z_PARK_TARE',s)
        self.assertIn('BED_MESH_CLEAR',s)
    def test_installer_with_temporary_klipper(self):
        with tempfile.TemporaryDirectory() as d:
            home=Path(d)
            extras=home/'klipper/klippy/extras';extras.mkdir(parents=True)
            (extras/'trigger_analog.py').write_text('')
            (extras/'probe.py').write_text('')
            (home/'klipper/klippy/mcu.py').write_text('')
            cfg=home/'printer_data/config';cfg.mkdir(parents=True)
            (cfg/'printer.cfg').write_text('[printer]\nkinematics: corexy\n')
            def run(*args):
                return subprocess.run([sys.executable,str(ROOT/'install.py'),*args,
                                       '--home',str(home)],capture_output=True,text=True)
            self.assertEqual(run('check').returncode,0)
            self.assertNotEqual(run('install').returncode,0)
            res=run('install','--ack-hardware')
            self.assertEqual(res.returncode,0,res.stderr)
            installed=extras/'malevich_xl_z_probe.py'
            self.assertEqual(installed.read_bytes(),(ROOT/'payload/malevich_xl_z_probe.py').read_bytes())
            self.assertEqual(run('install','--ack-hardware').returncode,0)
            manifests=list((cfg/'.malevich_xl_release_backups').glob('*/manifest.json'))
            self.assertEqual(len(manifests),1)
            res=run('rollback','--manifest',str(manifests[0]))
            self.assertEqual(res.returncode,0,res.stderr)
            self.assertFalse(installed.exists())

if __name__=='__main__':unittest.main()
