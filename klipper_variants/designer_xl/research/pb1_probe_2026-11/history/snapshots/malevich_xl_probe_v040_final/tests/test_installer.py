import importlib.util, os, tempfile, unittest, pathlib, json
ROOT=pathlib.Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('xl040_installer',ROOT/'install.py')
inst=importlib.util.module_from_spec(spec);spec.loader.exec_module(inst)
OLD=(ROOT/'tests/fixtures/malevich_xl_z_probe_v033.py').read_bytes()

PROBECFG='''[malevich_xl_z_probe]
threshold_mv: 1000.0
max_idle_deviation_mv: 300.0
park_max_noise_mv: 300.0
park_max_age_s: 300.0
require_park_tare: True
auto_park_probe: True
allow_homing: False
raw_max_voltage: 3.27
'''
PRINTER='''[include xl_z_probe.cfg]
[stepper_z]
position_min: -5
position_max: 618
position_endstop: 0

[z_tilt]
z_positions:
    20, 20
    355, 20
    355, 360
    20, 360
points:
    12, 12
    363, 12
    363, 368
    12, 368
speed: 50
horizontal_move_z: 5
retries: 5
#*# <---------------------- SAVE_CONFIG ---------------------->
#*# DO NOT EDIT THIS BLOCK OR BELOW
#*# [extruder]
#*# control = pid
'''
MACROS='''[gcode_macro G28]
rename_existing: G28.1
gcode:
    {% if want_z %}
'''+inst.G28_033+'''
    {% endif %}
'''
class Tests(unittest.TestCase):
  def makehome(self,td):
    home=pathlib.Path(td)
    for name, data in [('klipper/klippy/extras/malevich_xl_z_probe.py',OLD),
     ('printer_data/config/xl_z_probe.cfg',PROBECFG.encode()),
     ('printer_data/config/printer.cfg',PRINTER.encode()),
     ('printer_data/config/macros.cfg',MACROS.encode())]:
       p=home/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(data)
    return home
  def test_transform_config(self):
    s=inst.transform_probe(PROBECFG)
    self.assertIn('threshold_mv: 1493.0',s)
    self.assertIn('park_previous_limit_mv: 500.0',s)
    self.assertIn('enable_probe_bridge: True',s)
    self.assertIn('allow_probing: True',s)
    self.assertIn('allow_homing: False',s)
    self.assertIn('z_offset: 0.0',s)
    self.assertEqual(inst.transform_probe(s),s)
  def test_transform_macro(self):
    s=inst.transform_macro(MACROS)
    self.assertIn('XL_Z_HOME_LIMITED TRAVEL=2 CONFIRM=1',s)
    self.assertNotIn('        G28.1 Z',s)
    self.assertEqual(inst.transform_macro(s),s)
  def test_printer(self):
    s=inst.transform_printer(PRINTER)
    self.assertIn('position_min: -0.5',s)
    self.assertIn('300, 280',s)
    self.assertLess(s.index(inst.INCLUDE),s.index('SAVE_CONFIG'))
    self.assertEqual(s.count(inst.INCLUDE),1)
    self.assertEqual(inst.transform_printer(s),s)
  def test_install_rollback(self):
    with tempfile.TemporaryDirectory() as td:
      home=self.makehome(td)
      backup=inst.install(home)
      self.assertIsNotNone(backup)
      self.assertEqual(len(inst.plan(home)[1]),0)
      self.assertEqual(len(json.loads((backup/'manifest.json').read_text())),5)
      inst.rollback(backup)
      self.assertEqual((home/'klipper/klippy/extras/malevich_xl_z_probe.py').read_bytes(),OLD)
      self.assertFalse((home/'printer_data/config/xl_bed_mesh.cfg').exists())
  def test_unknown_module_refused(self):
    with tempfile.TemporaryDirectory() as td:
      home=self.makehome(td)
      (home/'klipper/klippy/extras/malevich_xl_z_probe.py').write_text('unknown')
      with self.assertRaisesRegex(RuntimeError,'Unknown installed'):
        inst.plan(home)
  def test_save_config_preserved(self):
    s=inst.transform_printer(PRINTER)
    self.assertTrue(s.endswith(PRINTER[PRINTER.index('#*# <'):]))
  def test_bad_native_homing_rejected(self):
    with self.assertRaisesRegex(RuntimeError,'allow_homing'):
      inst.transform_probe(PROBECFG.replace('allow_homing: False','allow_homing: True'))
  def test_bad_z_tilt_refused(self):
    with self.assertRaisesRegex(RuntimeError,'customized'):
      inst.transform_printer(PRINTER.replace('363, 368','999, 368'))
if __name__=='__main__':unittest.main()
