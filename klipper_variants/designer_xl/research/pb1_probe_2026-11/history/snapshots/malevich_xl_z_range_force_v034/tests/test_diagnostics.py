import importlib.util
import math
import os
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
def load(path,name):
    spec=importlib.util.spec_from_file_location(name,str(path))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
m=load(ROOT/'payload/malevich_xl_z_range_force.py','force_grid_module')
installer=load(ROOT/'install.py','force_grid_installer')

class FakeReactor:
    def monotonic(self):return 1000.
class FakeMCU:
    def estimated_print_time(self,now):return now
class FakeProbe:
    def __init__(self,v=1.677):
        self.vref=3.3
        self._mcu=FakeMCU()
        self.raw_min_v=.2
        self.raw_max_v=3.27
        self._z_min=-5.
        self._z_max=618.
        self._z_endstop=0.
        self.allow_homing=False
        self.max_test_travel_mm=1650.
        self.max_test_speed=3.
        self.park_x_max=0.
        self.set_voltage(v)
    def set_voltage(self,volts):
        self.samples=[(999.76+i/250.,(volts+(i%5-2)*.0002)/3.3)
                      for i in range(60)]
class FakeKinematics:
    def __init__(self):self.cleared=[]
    def clear_homing_state(self,axis):self.cleared.append(axis)
class FakeToolhead:
    def __init__(self):
        self.position=[-10.,100.,42.,0.]
        self.kin=FakeKinematics()
        self.moves=[]
        self.axes='xy'
    def wait_moves(self):pass
    def get_status(self,t):return {'homed_axes':self.axes}
    def get_position(self):return list(self.position)
    def get_kinematics(self):return self.kin
    def set_position(self,pos,homing_axes='z'):self.position=list(pos)
    def manual_move(self,pos,speed):
        self.moves.append((list(pos),speed))
        self.position=list(pos)
class FakeGcode:
    def __init__(self):self.commands={}
    def register_command(self,name,fn,desc=None):self.commands[name]=fn
class FakePrinter:
    def __init__(self):
        self.probe=FakeProbe()
        self.toolhead=FakeToolhead()
        self.gcode=FakeGcode()
        self.events={}
        self.reactor=FakeReactor()
    def lookup_object(self,name):
        return {'toolhead':self.toolhead,'malevich_xl_z_probe':self.probe,'gcode':self.gcode}[name]
    def get_reactor(self):return self.reactor
    def register_event_handler(self,name,fn):self.events[name]=fn
class FakeCfg:
    def __init__(self,pr,temp):self.p=pr;self.temp=temp
    def get_printer(self):return self.p
    def getfloat(self,name,default=None,**kw):return default
    def get(self,name,default=None):
        if name=='log_dir':return self.temp
        return default
class FakeCmd:
    def __init__(self,**kwargs):self.values={k.upper():v for k,v in kwargs.items()};self.output=[]
    def error(self,s):return ValueError(s)
    def get_int(self,k,default=None,**kwargs):return int(self.values.get(k.upper(),default))
    def get_float(self,k,default=None,**kwargs):return float(self.values.get(k.upper(),default))
    def respond_info(self,s):self.output.append(s)

class TestMath(unittest.TestCase):
    def test_grid(self):
        g=m.linear_targets(1.677,3.10)
        self.assertEqual(len(g),10)
        self.assertAlmostEqual(g[0],1.677)
        self.assertAlmostEqual(g[-1],3.1)
        self.assertTrue(all(x<y for x,y in zip(g,g[1:])))
    def test_reject_bad_grid(self):
        for a,b in ((3.0,1.2),(0,0),(math.nan,3.1)):
            with self.assertRaises(ValueError):m.linear_targets(a,b)
    def test_stale_adc(self):
        probe=FakeProbe()
        probe.samples=[(0.01,.5)]*100
        with self.assertRaisesRegex(ValueError,'stale'):m.recent_adc(probe,FakeReactor())
    def test_adc_stable(self):
        v,noise,n,t=m.recent_adc(FakeProbe(1.67),FakeReactor())
        self.assertAlmostEqual(v,1.67,places=3)
        self.assertLess(noise,3)
        self.assertEqual(n,60)

class TestCommands(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.p=FakePrinter()
        self.obj=m.MalevichXLZRangeForce(FakeCfg(self.p,self.tmp.name))
    def tearDown(self):self.tmp.cleanup()
    def test_no_early_toolhead(self):
        self.assertFalse(hasattr(self.obj,'toolhead'))
        self.assertIn('XL_Z_RANGE_CHECK',self.p.gcode.commands)
        self.obj._ready()
        self.assertIs(self.obj.toolhead,self.p.toolhead)
    def test_range_read_only(self):
        self.obj._ready()
        c=FakeCmd(PHYSICAL_DOWN=650,PHYSICAL_UP=15)
        self.obj.cmd_range_check(c)
        out='\n'.join(c.output)
        self.assertIn('UP 5.0',out)
        self.assertIn('DOWN 618.0',out)
        self.assertIn('927.0',out)
        self.assertEqual(self.p.toolhead.moves,[])
    def test_pulse_moves_and_clears_home(self):
        self.obj._ready()
        self.obj.cmd_bidir_pulse(FakeCmd(CONFIRM=1,DOWN=2,UP=3))
        self.assertEqual([a[0][2] for a in self.p.toolhead.moves],[52.,50.,47.,50.])
        self.assertEqual(self.p.toolhead.kin.cleared,['z'])
    def test_pulse_refuses_glass(self):
        self.obj._ready()
        self.p.toolhead.position[0]=100
        with self.assertRaisesRegex(ValueError,'OFF GLASS'):
            self.obj.cmd_bidir_pulse(FakeCmd(CONFIRM=1))
        self.assertEqual(self.p.toolhead.moves,[])
    def test_pulse_refuses_homed_z(self):
        self.obj._ready()
        self.p.toolhead.axes='xyz'
        with self.assertRaisesRegex(ValueError,'UNHOMED'):
            self.obj.cmd_bidir_pulse(FakeCmd(CONFIRM=1))
    def test_grid_start_limits(self):
        self.obj._ready()
        self.obj.cmd_grid_start(FakeCmd(CONFIRM=1,FROM=1.6,TO=3.3))
        self.assertAlmostEqual(self.obj.targets[0],1.677,places=3)
        self.assertAlmostEqual(self.obj.targets[-1],3.1,places=5)
    def test_grid_record_and_csv(self):
        self.obj._ready()
        self.obj.cmd_grid_start(FakeCmd(CONFIRM=1,FROM=1.6,TO=3.3))
        for i,target in enumerate(self.obj.targets):
            self.p.probe.set_voltage(target)
            c=FakeCmd(GRAMS=i*15)
            self.obj.cmd_grid_record(c)
            self.assertIn('GRID RECORD',c.output[0])
        self.assertEqual(len(self.obj.records),10)
        csvs=list(Path(self.tmp.name).glob('*.csv'))
        self.assertEqual(len(csvs),1)
        self.assertEqual(len(csvs[0].read_text().splitlines()),11)
        self.assertEqual(self.p.toolhead.moves,[])
    def test_grid_record_noise_refusal(self):
        self.obj._ready()
        self.obj.cmd_grid_start(FakeCmd(CONFIRM=1))
        self.p.probe.set_voltage(2.5)
        with self.assertRaisesRegex(ValueError,'differs'):
            self.obj.cmd_grid_record(FakeCmd(GRAMS=10))
        self.assertEqual(len(self.obj.records),0)
    def test_reset(self):
        self.obj._ready()
        self.obj.cmd_grid_start(FakeCmd(CONFIRM=1))
        self.obj.cmd_grid_reset(FakeCmd())
        self.assertFalse(self.obj.targets)

class TestInstaller(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.home=Path(self.tmp.name)
        (self.home/'klipper/klippy/extras').mkdir(parents=True)
        (self.home/'printer_data/config').mkdir(parents=True)
        (self.home/'klipper/klippy/extras/malevich_xl_z_probe.py').write_text(
            '# v0.3.3\nclass MalevichXLZProbe:\n    pass\n')
        (self.home/'printer_data/config/printer.cfg').write_text('[include xl_z_probe.cfg]\n')
    def tearDown(self):self.tmp.cleanup()
    def test_install_idempotence_rollback(self):
        p,new=installer.validate(self.home)
        self.assertIn(b'[include xl_z_range_force.cfg]',new['printer'])
        b=installer.install(self.home)
        self.assertTrue(b.is_dir())
        self.assertIsNone(installer.install(self.home))
        installer.rollback(b)
        self.assertEqual((self.home/'printer_data/config/printer.cfg').read_text(),
                         '[include xl_z_probe.cfg]\n')
        self.assertFalse((self.home/'klipper/klippy/extras/malevich_xl_z_range_force.py').exists())
    def test_unknown_existing_refused(self):
        (self.home/'klipper/klippy/extras/malevich_xl_z_range_force.py').write_text('custom')
        with self.assertRaisesRegex(RuntimeError,'differs'):
            installer.validate(self.home)
    def test_missing_probe_refused(self):
        (self.home/'klipper/klippy/extras/malevich_xl_z_probe.py').unlink()
        with self.assertRaisesRegex(RuntimeError,'need installed'):
            installer.validate(self.home)

if __name__=='__main__':unittest.main()
