import importlib.util
import os
import subprocess
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]

def load(path,name):
    spec=importlib.util.spec_from_file_location(name,str(path))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

# Actual Klipper loader: importlib.import_module('extras.' + module_name).
# In v0.3.6 tests invented 'klippy.extras', hiding a broken '..' import.
extras_pkg = types.ModuleType('extras')
extras_pkg.__path__ = []
homing_pkg = types.ModuleType('extras.homing')
sys.modules['extras'] = extras_pkg
sys.modules['extras.homing'] = homing_pkg
extras_pkg.homing = homing_pkg
m=load(ROOT/'payload/malevich_xl_force_auto.py','extras.malevich_xl_force_auto')
installer=load(ROOT/'hotfix.py','force_auto_hotfix')
PROBE_SOURCE=ROOT/'tests/fixtures/v033_probe.py'

class Reactor:
    def __init__(self):self.time=1000.;self.pause_cb=None
    def monotonic(self):return self.time
    def pause(self,t):self.time=max(self.time,t);self.pause_cb and self.pause_cb()

class MCU:
    def __init__(self,r):self.r=r
    def estimated_print_time(self, t):return t

class Filter:
    def __init__(self):self.offset=None
    def set_offset_scale(self, offset,scale):self.offset=offset

class Stepper:
    def __init__(self,name):self.name=name
    def get_name(self):return self.name

class Trigger:
    def __init__(self,probe):
        self.probe=probe;self.filter=Filter();self.value=0.;self.last=0.
    def get_steppers(self):return [Stepper('stepper_z'+s) for s in ('','1','2','3')]
    def get_sos_filter(self):return self.filter
    def set_raw_range(self,a,b):pass
    def set_trigger(self, name,delta):self.value=delta/4095.*self.probe.vref - self.filter.offset/4095.*self.probe.vref
    def get_last_trigger_time(self):return self.last

class Probe:
    def __init__(self,p):
        self.p=p;self._mcu=MCU(p.reactor);self.vref=3.3;self.raw_min_v=.2
        self.raw_max_v=3.27;self.rate_hz=250;self._home_prepared=False
        self._probe_active=False;self._arm_expires=0.;self.sensitivity=1.0
        self.voltage=1.677;self._trigger=Trigger(self);self.feed()
    def feed(self):
        ts=self.p.reactor.monotonic()
        self.samples=[(ts-.236+i/250.,(self.voltage+(i%5-2)*.0001)/3.3)
                      for i in range(60)]

class Kinematics:
    def __init__(self,th):self.th=th
    def clear_homing_state(self,axis):
        self.th.axes=self.th.axes.replace(axis,'')

class Toolhead:
    def __init__(self,pr):
        self.p=pr;self.axes='xy';self.pos=[170.,160.,0.,0.];self.kin=Kinematics(self)
        self.moves=[]
    def wait_moves(self):pass
    def dwell(self, t):self.p.reactor.pause(self.p.reactor.time+t)
    def get_status(self,t):return {'homed_axes':self.axes}
    def get_position(self):return list(self.pos)
    def set_position(self,pos,homing_axes=None):
        self.pos=list(pos)
        if homing_axes:self.axes=''.join(sorted(set(self.axes+homing_axes)))
    def get_kinematics(self):return self.kin
    def manual_move(self,pos,speed):
        self.moves.append((list(pos),speed))
        self.pos=list(pos)
        self.p.probe.feed()

class Gcode:
    def __init__(self):self.commands={}
    def register_command(self,n,h,desc=None):self.commands[n]=h

class Printer:
    def __init__(self):
        self.reactor=Reactor();self.gcode=Gcode();self.th=Toolhead(self)
        self.probe=Probe(self);self.reactor.pause_cb=self.probe.feed;self.events={}
    def get_reactor(self):return self.reactor
    def lookup_object(self,n):return {'gcode':self.gcode,'toolhead':self.th,
                                      'malevich_xl_z_probe':self.probe}[n]
    def register_event_handler(self,n,fn):self.events[n]=fn
    def command_error(self,msg):return ValueError(msg)

class Config:
    def __init__(self,p,folder):self.p=p;self.folder=folder
    def get_printer(self):return self.p
    def getfloat(self,name,default=None,**kw):return default
    def get(self,name,default=None):return self.folder if name=='log_dir' else default

class Command:
    def __init__(self,**params):self.params={k:v for k,v in params.items()};self.messages=[]
    def get_int(self,key,default=None,**kw):return int(self.params.get(key,default))
    def get_float(self,key,default=None,**kw):return float(self.params.get(key,default))
    def respond_info(self,msg):self.messages.append(msg)
    def error(self,msg):return ValueError(msg)

class HomingMove:
    def __init__(self,printer,endstops,toolhead):
        self.printer=printer;self.endstops=endstops;self.th=toolhead
    def homing_move(self,destination,speed,probe_pos,check_triggered):
        assert probe_pos is True and check_triggered is False
        trig=self.endstops[0][0];probe=self.printer.probe
        before=self.th.get_position()
        delta=max(0.,before[2]-destination[2])
        if probe.sensitivity>0 and probe.voltage < trig.value <= probe.voltage+delta*probe.sensitivity:
            delta=(trig.value-probe.voltage)/probe.sensitivity
            trig.last=self.printer.reactor.time
        else:
            trig.last=0.
        new=before[:];new[2]-=delta
        self.th.set_position(new)
        probe.voltage+=delta*probe.sensitivity
        self.printer.probe.feed()

class TestMath(unittest.TestCase):
    def test_grid(self):
        t=m.targets_from_zero(1.677,3.10)
        self.assertEqual(len(t),10)
        self.assertAlmostEqual(t[-1],3.10)
        self.assertTrue(all(a<b for a,b in zip(t,t[1:])))
    def test_bad_grid(self):
        with self.assertRaises(ValueError):m.targets_from_zero(3.05,3.10)
    def test_samples(self):
        p=Printer()
        v,noise=m.measure(p.probe,p.reactor)
        self.assertAlmostEqual(v,1.677,places=3)
        self.assertLess(noise,1)

class TestAuto(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=Printer()
        self.obj=m.MalevichXLForceAuto(Config(self.p,self.tmp.name))
        self.obj._ready()
        homing_pkg.HomingMove=HomingMove
    def tearDown(self):
        if hasattr(homing_pkg,'HomingMove'):del homing_pkg.HomingMove
        self.tmp.cleanup()
    def test_no_early_toolhead(self):
        self.assertIn('XL_FORCE_AUTO_START', self.p.gcode.commands)
        self.assertEqual(m.homing.__name__, 'extras.homing')
    def test_selftest_has_no_motion(self):
        self.p.th.pos=[111.,222.,33.,0.]
        gc=Command()
        self.obj.cmd_selftest(gc)
        self.assertIn('NO MOVEMENT', ''.join(gc.messages))
        self.assertEqual(self.p.th.pos,[111.,222.,33.,0.])
        self.assertEqual(self.p.th.moves,[])
        self.assertIsNone(self.obj.session)
        self.assertEqual(self.p.th.axes,'xy')

    def test_preflight_requires_xy_unhomed_z(self):
        self.p.th.axes='xyz'
        with self.assertRaisesRegex(ValueError,'UNHOMED'):
            self.obj.cmd_start(Command(CONFIRM=1))
    def test_full_10_points_auto_trigger_and_grams(self):
        cmd=Command(CONFIRM=1)
        self.obj.cmd_start(cmd)
        self.assertTrue(self.obj.session['awaiting'])
        self.assertIn('MCU HIT', '\n'.join(cmd.messages))
        self.assertEqual(self.p.th.axes,'xy')
        for point in range(2,11):
            self.obj.cmd_record(Command(GRAMS=point*25))
            self.assertEqual(self.p.th.axes,'xy')
        self.assertTrue(self.obj.session['done'])
        self.assertEqual(len(self.obj.session['records']),10)
        self.assertLess(self.obj.session['total_mm'],1.6)
        self.assertEqual(len(list(Path(self.tmp.name).glob('*.csv'))),1)
    def test_no_hit_stops_after_stage_limit(self):
        self.p.probe.sensitivity=0.
        with self.assertRaisesRegex(ValueError, 'stage limit reached'):
            self.obj.cmd_start(Command(CONFIRM=1))
        self.assertTrue(self.obj.session['blocked'])
        self.assertEqual(self.p.th.axes,'xy')
        self.assertLessEqual(self.obj.session['total_mm'],self.obj.max_stage_mm + 1e-6)
    def test_wrong_4_z_not_allowed(self):
        self.p.probe._trigger.get_steppers=lambda:[Stepper('stepper_z')]
        with self.assertRaisesRegex(ValueError,'four Z'):
            self.obj.cmd_start(Command(CONFIRM=1))
    def test_record_requires_grams(self):
        self.obj.cmd_start(Command(CONFIRM=1))
        with self.assertRaises(TypeError):self.obj.cmd_record(Command())
    def test_release_lowers_bed_and_clears_fake_z(self):
        self.obj.cmd_start(Command(CONFIRM=1))
        oldz=self.p.th.pos[2]
        self.obj.cmd_release(Command(CONFIRM=1,DOWN=1.0))
        self.assertAlmostEqual(self.p.th.pos[2],51.)
        self.assertEqual(self.p.th.axes,'xy')
    def test_abort_and_restart(self):
        self.obj.cmd_start(Command(CONFIRM=1))
        self.obj.cmd_abort(Command())
        self.obj.cmd_start(Command(CONFIRM=1))
        self.assertTrue(self.obj.session['awaiting'])

class TestRealKlipperPackage(unittest.TestCase):
    def test_import_with_actual_extras_top_level(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)/'extras'
            d.mkdir()
            (d/'__init__.py').write_text('')
            shutil.copy2(ROOT/'tests/fixtures/homing_real.py',d/'homing.py')
            shutil.copy2(ROOT/'payload/malevich_xl_force_auto.py',d/'malevich_xl_force_auto.py')
            env=dict(os.environ, PYTHONPATH=td)
            program=('import extras.malevich_xl_force_auto as m\n'
                     'assert m.homing.__name__ == "extras.homing"\n'
                     'assert callable(m.homing.HomingMove)\n')
            p=subprocess.run([sys.executable,'-c',program],env=env,capture_output=True,text=True)
            self.assertEqual(p.returncode,0,p.stderr)
    def test_036_wrong_import_fails_under_real_loader(self):
        with tempfile.TemporaryDirectory() as td:
            d=Path(td)/'extras'
            d.mkdir()
            (d/'__init__.py').write_text('')
            (d/'homing.py').write_text('class HomingMove: pass\n')
            shutil.copy2(ROOT/'tests/fixtures/v036_force_auto.py',d/'malevich_xl_force_auto.py')
            env=dict(os.environ,PYTHONPATH=td)
            program=('import types\n'
                     'from extras.malevich_xl_force_auto import MalevichXLForceAuto\n'
                     'obj=MalevichXLForceAuto.__new__(MalevichXLForceAuto)\n'
                     'obj._objects=lambda g:(None,types.SimpleNamespace(dwell=lambda t:None))\n'
                     'obj._trigger_config=lambda *args:None\n'
                     'obj._move_slice_mcu(None,1.6,1.8,0.04)\n')
            p=subprocess.run([sys.executable,'-c',program],
                             env=env,capture_output=True,text=True)
            self.assertNotEqual(p.returncode,0)
            self.assertIn('relative import beyond top-level',p.stderr)

class TestHotfix(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        self.module=self.home/'klipper/klippy/extras/malevich_xl_force_auto.py'
        self.module.parent.mkdir(parents=True)
        self.module.write_bytes((ROOT/'tests/fixtures/v036_force_auto.py').read_bytes())
        self.homing=self.home/'klipper/klippy/extras/homing.py'
        self.homing.write_text('# mock homing available\n')
        self.cfg=self.home/'printer_data/config/printer.cfg'
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text('[include xl_z_probe.cfg]\n[include xl_force_auto.cfg]\n'
                            '\n#*# <---------------------- SAVE_CONFIG ---------------------->\n'
                            '#*# DO NOT EDIT THIS BLOCK OR BELOW.\n'
                            '#*# [extruder]\n#*# control = pid\n',encoding='utf-8')
    def tearDown(self):self.tmp.cleanup()
    def test_installs_only_module_if_include_already_good(self):
        before=self.cfg.read_bytes()
        folder=installer.install(self.home)
        self.assertTrue(folder.exists())
        self.assertEqual(self.cfg.read_bytes(), before)
        self.assertIn(b'from . import homing',self.module.read_bytes())
        self.assertIsNone(installer.install(self.home))
        installer.rollback(folder)
        self.assertIn(b'from .. import homing',self.module.read_bytes())
        self.assertEqual(self.cfg.read_bytes(),before)
    def test_installs_from_035_also(self):
        self.module.write_bytes((ROOT/'tests/fixtures/v035_force_auto.py').read_bytes())
        backup=installer.install(self.home)
        self.assertIn(b'from . import homing',self.module.read_bytes())
        installer.rollback(backup)
        self.assertEqual(self.module.read_bytes(), (ROOT/'tests/fixtures/v035_force_auto.py').read_bytes())

    def test_relocate_after_save_with_exact_preservation(self):
        self.cfg.write_text('[include xl_z_probe.cfg]\n'
                            '#*# <---------------------- SAVE_CONFIG ---------------------->\n'
                            '#*# DO NOT EDIT THIS BLOCK OR BELOW.\n'
                            '#*# [extruder]\n#*# control = pid\n'
                            '[include xl_force_auto.cfg]\n',encoding='utf-8')
        original=self.cfg.read_bytes()
        folder=installer.install(self.home)
        result=self.cfg.read_text()
        self.assertEqual(result.count('[include xl_force_auto.cfg]'),1)
        self.assertLess(result.index('[include xl_force_auto.cfg]'),result.index('SAVE_CONFIG'))
        self.assertIn('#*# [extruder]\n#*# control = pid',result)
        installer.rollback(folder)
        self.assertEqual(self.cfg.read_bytes(), original)
    def test_reject_unknown_modified_module(self):
        self.module.write_bytes(b'# unexpected modification\n')
        with self.assertRaisesRegex(RuntimeError, 'Unexpected'):
            installer.plan(self.home)
    def test_reject_duplicate_includes(self):
        with self.cfg.open('a') as f:
            f.write('[include xl_force_auto.cfg]\n')
        with self.assertRaisesRegex(RuntimeError, 'exactly one'):
            installer.plan(self.home)
    def test_save_config_untouched_on_existing_correct_include(self):
        old=self.cfg.read_bytes()
        _, changes=installer.plan(self.home)
        self.assertNotIn('printer',changes)
        self.assertEqual(self.cfg.read_bytes(),old)

if __name__=='__main__':unittest.main()
