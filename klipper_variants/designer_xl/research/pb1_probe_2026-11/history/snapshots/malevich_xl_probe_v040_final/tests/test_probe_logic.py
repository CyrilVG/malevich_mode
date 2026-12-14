import importlib.util, pathlib, sys, types, tempfile, unittest
ROOT=pathlib.Path(__file__).resolve().parents[1]
package=types.ModuleType('xl_probe_test_pkg');package.__path__=[]
sys.modules['xl_probe_test_pkg']=package
for name in ('trigger_analog','probe'):
    sys.modules['xl_probe_test_pkg.'+name]=types.ModuleType('xl_probe_test_pkg.'+name)
spec=importlib.util.spec_from_file_location('xl_probe_test_pkg.malevich_xl_z_probe',ROOT/'payload/malevich_xl_z_probe.py')
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

class FakeReactor:
    now=100.
    def monotonic(self):return self.now
    def pause(self,time):self.now=time
class FakeToolhead:
    def get_status(self,time):return {'homed_axes':'xy'}
    def get_position(self):return [-10.,100.,50.,0.]
    def wait_moves(self):pass
class FakePrinter:
    command_error=RuntimeError
    config_error=RuntimeError
    def __init__(self):self.head=FakeToolhead()
    def lookup_object(self,n):assert n=='toolhead';return self.head
class Tests(unittest.TestCase):
    def build(self,temp,v,prev=None):
        obj=mod.MalevichXLZProbe.__new__(mod.MalevichXLZProbe)
        obj.printer=FakePrinter();obj.reactor=FakeReactor();obj.vref=3.3
        obj.park_x_max=0.;obj._home_prepared=False;obj._probe_active=False
        obj.park_settle_s=.6;obj.tare_window_s=.24;obj.park_max_noise_mv=300.
        obj.threshold_mv=1493.;obj.raw_max_v=3.27;obj.raw_min_v=.2
        obj.park_previous_limit_mv=500.
        obj._park_reference_file=pathlib.Path(temp)/'.ref.json'
        obj._park_reference_v=prev
        obj._park_tare='stale' # verify failures clear pending state
        obj._read_stable_idle=lambda m:(v/3.3,.006/3.3,100.)
        return obj
    def test_first_and_persist(self):
        with tempfile.TemporaryDirectory() as td:
            obj=self.build(td,1.5)
            self.assertEqual(obj._take_park_baseline()[0],1.5)
            self.assertAlmostEqual(obj._read_park_reference(),1.5)
            obj=self.build(td,1.7,prev=1.5)
            obj._take_park_baseline()
            self.assertAlmostEqual(obj._read_park_reference(),1.7)
    def test_500mv_mechanic_guard(self):
        with tempfile.TemporaryDirectory() as td:
            obj=self.build(td,2.21,prev=1.7)
            with self.assertRaisesRegex(RuntimeError,'CHECK MECHANIC FAILURE'):
                obj._take_park_baseline()
            self.assertIsNone(obj._park_tare)
            self.assertFalse(obj._park_reference_file.exists())
    def test_adc_headroom(self):
        with tempfile.TemporaryDirectory() as td:
            obj=self.build(td,1.75)
            with self.assertRaisesRegex(RuntimeError,'exceeds ADC usable range'):
                obj._take_park_baseline()
            self.assertFalse(obj._park_reference_file.exists())
    def test_tare_noise_guard(self):
        with tempfile.TemporaryDirectory() as td:
            obj=self.build(td,1.5)
            obj._read_stable_idle=lambda m:(1.5/3.3,1.6/3.3,100.)
            with self.assertRaisesRegex(RuntimeError,'noise'):
                obj._take_park_baseline()
            self.assertIsNone(obj._park_tare)
    def test_threshold_kg_interpolation(self):
        # 900g at +1427mV, 1150g at +1593mV.
        target=1427+(1000-900)*(1593-1427)/(1150-900)
        self.assertAlmostEqual(target,1493.4)
        self.assertAlmostEqual(target-1493,0.4)
if __name__=='__main__':unittest.main()
