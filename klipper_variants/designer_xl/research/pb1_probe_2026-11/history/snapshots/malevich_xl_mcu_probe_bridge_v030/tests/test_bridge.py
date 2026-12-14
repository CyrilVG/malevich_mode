"""Logic-only tests of protected motion routing; no MCU present."""
import importlib.util
import pathlib
import sys
import tempfile
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.modules['mcu_probe_testpkg'] = types.ModuleType('mcu_probe_testpkg')
sys.modules['mcu_probe_testpkg'].__path__ = [str(ROOT / 'payload')]
for name in ('trigger_analog','probe'):
    module = types.ModuleType('mcu_probe_testpkg.'+name)
    sys.modules[module.__name__] = module
spec = importlib.util.spec_from_file_location('mcu_probe_testpkg.malevich_xl_z_probe',
                    ROOT/'payload/malevich_xl_z_probe.py')
mod = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mod
spec.loader.exec_module(mod)

class Failing(Exception):pass
class FakeReactor:
    def monotonic(self):return 10.
class FakeToolhead:
    def __init__(self,z):self.z=z;self.waited=False;self.dwelled=False
    def get_position(self):return [100.,100.,self.z,0.]
    def wait_moves(self):self.waited=True
    def dwell(self,s):self.dwelled=True
class FakeMove:
    def __init__(self, p, z):self.p=p; self.toolhead=FakeToolhead(z)
    def get_mcu_endstops(self):return [self.p]

class TestBridge(unittest.TestCase):
    def sample(self, z=5., mode=True, speed=.5):
        p=object.__new__(mod.MalevichXLZProbe)
        p.printer=types.SimpleNamespace(command_error=Failing)
        p.reactor=FakeReactor()
        p._arm_expires=0.
        p.arm_required=False
        p._home_prepared=False
        p._probe_active=mode
        p.allow_probing=True
        p.max_probe_speed=.75
        p.max_probe_travel_mm=12.
        p._probe_speed=speed
        p._z_min=-5.
        p._z_homing_positive_dir=False
        p._check_all_z_motors=lambda:None
        p._check_test_bounds=lambda z=None:None
        p._setup_trigger=lambda:None
        return p, FakeMove(p,z)
    def test_probing_within_distance(self):
        p,m=self.sample()
        p._on_homing_move_begin(m)
        self.assertTrue(p._home_prepared)
        self.assertTrue(m.toolhead.waited)
        self.assertTrue(m.toolhead.dwelled)
    def test_probing_distance_exceeded(self):
        p,m=self.sample(z=8.)
        with self.assertRaisesRegex(Failing,'travel'):
            p._on_homing_move_begin(m)
        self.assertFalse(p._home_prepared)
    def test_probing_speed_exceeded(self):
        p,m=self.sample(speed=1.)
        with self.assertRaisesRegex(Failing,'max_probe_speed'):
            p._on_homing_move_begin(m)
    def test_probing_blocked(self):
        p,m=self.sample()
        p.allow_probing=False
        with self.assertRaisesRegex(Failing,'disabled'):
            p._on_homing_move_begin(m)
    def test_legacy_route_preserved(self):
        p,m=self.sample(mode=False)
        calls=[]
        p._check_test_bounds=lambda z:calls.append(z)
        p._on_homing_move_begin(m)
        self.assertEqual(calls,[5.])
    def test_arm_required_blocks_legacy(self):
        p,m=self.sample(mode=False)
        p.arm_required=True
        with self.assertRaisesRegex(Failing,'XL_Z_ARM'):
            p._on_homing_move_begin(m)
    def test_probe_move_clears_flag_on_error(self):
        p,m=self.sample(mode=False)
        p._probe_params=types.SimpleNamespace(get_probe_params=lambda gc:{'probe_speed':.5})
        p._probe_homing=types.SimpleNamespace(descend_until_trigger=lambda gc: (_ for _ in ()).throw(Failing('test')))
        with self.assertRaises(Failing):p.run_probe(None)
        self.assertFalse(p._probe_active)
        self.assertIsNone(p._probe_speed)
    def test_legacy_python_public_calibration_api_preserved(self):
        text=(ROOT/'payload/malevich_xl_z_probe.py').read_text()
        for name in ['self._trigger = trigger_analog.MCU_trigger_analog(self._adc)',
                     'self.samples = collections.deque(maxlen=256)',
                     'def _setup_trigger(self):','def _tare(self):',
                     'def get_steppers(self):','def cmd_trigger_test(self, gcmd):']:
            self.assertIn(name,text)

if __name__=='__main__':unittest.main()
