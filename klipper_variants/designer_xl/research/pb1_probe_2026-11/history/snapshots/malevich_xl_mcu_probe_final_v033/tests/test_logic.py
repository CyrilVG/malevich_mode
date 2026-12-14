import importlib.util, sys, types, unittest
from pathlib import Path
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parents[1]
pkg=types.ModuleType('probe_final_test');pkg.__path__=[];sys.modules[pkg.__name__]=pkg
for name in ('trigger_analog','probe'):
    sys.modules[pkg.__name__+'.'+name]=types.ModuleType(pkg.__name__+'.'+name)
spec=importlib.util.spec_from_file_location(pkg.__name__+'.module', ROOT/'payload/malevich_xl_z_probe.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)

class FakeReactor:
    t=100.
    def monotonic(self):return self.t
    def pause(self,t):self.t=t
class FakeHead:
    def __init__(self):self.pos=[-10.,100.,10.,0.]
    def get_status(self,t):return {'homed_axes':'xy'}
    def get_position(self):return list(self.pos)
    def wait_moves(self):pass
class Printer:
    command_error=RuntimeError
    def __init__(self,head):self.head=head
    def lookup_object(self,name):return self.head if name=='toolhead' else None
class FakeTrigger:
    def __init__(self):self.range=None;self.value=None;self.filter=Mock()
    def set_raw_range(self,*args):self.range=args
    def set_trigger(self,*args):self.value=args
    def get_sos_filter(self):return self.filter
class FakeGcmd:
    def __init__(self,mv):self.mv=mv;self.msg=[]
    def get_float(self,key,**kwargs):return self.mv
    def respond_info(self,s):self.msg.append(s)
    error=RuntimeError

class TriggerTests(unittest.TestCase):
    def setUp(self):
        self.o=object.__new__(module.MalevichXLZProbe)
        self.h=FakeHead();self.r=FakeReactor()
        self.o.printer=Printer(self.h);self.o.reactor=self.r
        self.o._mcu=Mock();self.o._mcu.estimated_print_time.return_value=100.
        self.o.vref=3.3;self.o.raw_max_v=3.27;self.o.raw_min_v=0.2
        self.o.threshold_mv=1000.;self.o.require_park_tare=True
        self.o.park_settle_s=.6;self.o.tare_window_s=.24;self.o.park_x_max=0.
        self.o.park_max_noise_mv=300.;self.o.park_max_age_s=300.
        self.o._home_prepared=False;self.o._probe_active=False;self.o._park_tare=None
        self.o._trigger=FakeTrigger();self.o._arm_expires=0.
        self.o._read_stable_idle=lambda limit:(1.5/3.3,.01/3.3,100.)
    def test_1v_park_and_trsync_setpoint(self):
        v,n=self.o._take_park_baseline()
        self.assertAlmostEqual(v,1.5)
        self.o._setup_trigger()
        self.assertAlmostEqual(self.o._trigger.value[1]/module.ADC_MAX*3.3,1.,places=3)
        self.assertIsNone(self.o._park_tare)
    def test_park_tare_refuses_saturation(self):
        self.o._read_stable_idle=lambda lim:(2.35/3.3,.01/3.3,100.)
        with self.assertRaisesRegex(RuntimeError,'ADC usable range'):
            self.o._take_park_baseline()
        self.assertIsNone(self.o._park_tare)
    def test_trigger_checks_headroom_if_threshold_changed(self):
        self.o._park_tare=(2.29/3.3,5.,100.)
        with self.assertRaisesRegex(RuntimeError,'no ADC headroom'):
            self.o._setup_trigger()
    def test_live_threshold_rejects_rail(self):
        self.o._park_tare=(2.25/3.3,5.,100.)
        with self.assertRaisesRegex(RuntimeError,'ADC headroom'):
            self.o.cmd_threshold(FakeGcmd(1000.))
    def test_park_tare_rejects_on_bed(self):
        self.h.pos[0]=100.
        with self.assertRaisesRegex(RuntimeError,'outside glass'):
            self.o._take_park_baseline()

if __name__=='__main__':unittest.main()
