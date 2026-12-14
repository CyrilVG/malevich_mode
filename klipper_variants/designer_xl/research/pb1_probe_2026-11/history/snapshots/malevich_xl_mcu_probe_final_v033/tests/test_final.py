import importlib.util, tempfile, unittest
from pathlib import Path
from shutil import copy2
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('final_install',ROOT/'install.py')
inst=importlib.util.module_from_spec(spec);spec.loader.exec_module(inst)

class Installer(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.home=Path(self.temp.name)
        self.paths=inst.paths(self.home)
        for p in self.paths.values():p.parent.mkdir(parents=True,exist_ok=True)
        copy2(ROOT/'tests/fixtures/module_v032.py',self.paths['module'])
        fixtures=ROOT/'tests/fixtures'
        oldcfg=(fixtures/'probe_old.cfg').read_text()
        oldmac=(fixtures/'macros_old.cfg').read_text()
        oldprinter=(fixtures/'printer_old.cfg').read_text()
        oldcfg=oldcfg.replace('allow_homing: True','allow_homing: False')
        oldcfg=oldcfg.replace('threshold_mv: 70.0','threshold_mv: 200.0')
        # Preserve user's latest installed v0.3.2 settings
        oldcfg+='\nrequire_park_tare: True\npark_x: -10.0\npark_x_max: 0.0\npark_max_age_s: 300.0\npark_max_noise_mv: 150.0\npark_settle_s: 0.6\nauto_park_probe: False\npark_safe_z: 5.0\nallow_probing: False\n'
        oldprinter='[include xl_tension_map.cfg]\n'+oldprinter
        self.paths['cfg'].write_text(oldcfg)
        self.paths['macros'].write_text(oldmac)
        self.paths['printer'].write_text(oldprinter)
        self.before={k:p.read_bytes() for k,p in self.paths.items()}
    def test_check_install_rollback_all(self):
        ps,data,macro,pt=inst.check(self.home)
        self.assertIn('threshold_mv: 1000.0',data['cfg'].decode())
        self.assertIn('max_idle_deviation_mv: 300.0',data['cfg'].decode())
        self.assertIn('park_max_noise_mv: 300.0',data['cfg'].decode())
        self.assertIn('auto_park_probe: True',data['cfg'].decode())
        self.assertIn('G1 X-10 Y100',data['macros'].decode())
        self.assertIn('# [include xl_tension_map.cfg]',data['printer'].decode())
        backup=inst.install(self.home)
        self.assertTrue(backup.is_dir())
        self.assertIsNone(inst.install(self.home))
        inst.rollback(backup)
        for k,p in self.paths.items():self.assertEqual(p.read_bytes(),self.before[k])
    def test_refuse_active_homing(self):
        self.paths['cfg'].write_text(self.paths['cfg'].read_text().replace('allow_homing: False','allow_homing: True'))
        with self.assertRaisesRegex(RuntimeError,'allow_homing'):inst.check(self.home)
    def test_refuse_unrecognized_module(self):
        self.paths['module'].write_text('test')
        with self.assertRaisesRegex(RuntimeError,'SHA256'):inst.check(self.home)
    def test_refuse_new_unknown_g28(self):
        self.paths['macros'].write_text(self.paths['macros'].read_text().replace('G1 X100 Y100 F6000','G1 X42 Y42 F6000'))
        with self.assertRaisesRegex(RuntimeError,'Unknown G28'):inst.check(self.home)
    def test_existing_park_macro(self):
        m=self.paths['macros'].read_text().replace(inst.G28_OLD,inst.G28_PARKED_032)
        self.paths['macros'].write_text(m)
        self.assertIn('upgraded G28 from v0.3.2', inst.check(self.home)[2])
    def test_rollback_refuse_modified(self):
        backup=inst.install(self.home)
        self.paths['cfg'].write_text(self.paths['cfg'].read_text()+'\n# manual edit\n')
        with self.assertRaisesRegex(RuntimeError,'Target modified'):inst.rollback(backup)
    def test_1v_threshold_supported_in_module(self):
        p=(ROOT/'payload/malevich_xl_z_probe.py').read_text()
        self.assertIn("getfloat('threshold_mv', 1000., minval=10., maxval=1500.)",p)
        self.assertIn("get_float('MV', minval=10., maxval=1500.)",p)
        self.assertIn('no ADC headroom for',p)
    def test_no_map_already_present(self):
        txt=self.paths['printer'].read_text().replace('[include xl_tension_map.cfg]','# [include xl_tension_map.cfg]')
        self.assertEqual(inst.printer_transform(txt)[1],'no map include found')
    def test_check_flags(self):
        ps,new,_,_=inst.check(self.home)
        s=new['cfg'].decode()
        self.assertIn('allow_homing: False',s)
        self.assertIn('allow_probing: False',s)
    def test_opt_preserve_other_lines(self):
        old=self.paths['cfg'].read_text()
        new=inst.config_transform(old)
        self.assertIn('reference_idle_voltage: 1.65846',new)
        self.assertIn('max_noise_mv: 40.0',new)
        self.assertEqual(new.count('threshold_mv:'),1)

if __name__=='__main__':unittest.main()
