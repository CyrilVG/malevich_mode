"""Offline tests of new functions using the actual patched module source."""
import collections
import importlib.util
from pathlib import Path
import sys
import types
import unittest

ROOT=Path(__file__).resolve().parents[1]
pkg='xl_autotare_mockpkg'
sys.modules[pkg]=types.ModuleType(pkg)
sys.modules[pkg].__path__=[str(ROOT/'payload')]
for n in ('probe','trigger_analog'):
    sys.modules[pkg+'.'+n]=types.ModuleType(pkg+'.'+n)
spec=importlib.util.spec_from_file_location(pkg+'.malevich_xl_z_probe',ROOT/'payload/malevich_xl_z_probe.py')
mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)

class CommandError(Exception):pass
class FakeReactor:
    def __init__(self): self.t=20.;self.after_pause=None
    def monotonic(self):return self.t
    def pause(self,nexttime):
        self.t=nexttime
        if self.after_pause:self.after_pause()
class FakeMCU:
    def estimated_print_time(self,t):return t
class FakeToolhead:
    def __init__(self):self.waited=False
    def wait_moves(self):self.waited=True
class FakeGcmd:
    def __init__(self,**kw):self.kw=kw;self.out=[]
    def get_int(self,k,default):return self.kw.get(k,default)
    def error(self,x):return CommandError(x)
    def respond_info(self,x):self.out.append(x)
class TestAutotare(unittest.TestCase):
    def setUp(self):
        self.p=object.__new__(mod.MalevichXLZProbe)
        p=self.p
        p.printer=types.SimpleNamespace(command_error=CommandError,lookup_object=lambda name:self.head)
        self.head=FakeToolhead()
        p.reactor=FakeReactor()
        p._mcu=FakeMCU()
        p.vref=3.3;p.rate_hz=250;p.tare_window_s=.24;p.tare_wait_s=.3
        p.max_noise_mv=15.;p.raw_min_v=.20;p.raw_max_v=3.27
        p.reference_idle_v=1.72696;p._approved_idle_v=p.reference_idle_v
        p.max_idle_deviation_mv=25.;p.manual_idle_limit_mv=500.
        p._last_tare_at=None;p._last_tare_noise=None;p.baseline_frac=None
        p._home_prepared=False;p._probe_active=False;p._arm_expires=0.
        self.populate(1.727)
        p.reactor.after_pause=lambda:self.populate(self.next_voltage)
        self.next_voltage=1.727
    def populate(self,v):
        t=self.p.reactor.t
        self.p.samples=collections.deque(((t-.24+i/250,v/3.3) for i in range(61)),maxlen=256)
    def test_safe_baseline_accepted(self):
        self.assertAlmostEqual(self.p._tare(),1.727,places=3)
    def test_57mv_rejected_automatically(self):
        self.populate(1.6697)
        with self.assertRaisesRegex(CommandError,'auto limit'):self.p._tare()
    def test_old_anchor_does_not_move_silently(self):
        self.populate(1.747);self.p._tare()
        self.populate(1.770)
        with self.assertRaisesRegex(CommandError,'auto limit'):self.p._tare()
    def test_manual_requires_both_confirmations(self):
        self.next_voltage=1.6697
        for params in ({},{'CONFIRM':1},{'NOZZLE_CLEAR':1}):
            with self.assertRaises(CommandError):self.p.cmd_accept_idle(FakeGcmd(**params))
        self.assertAlmostEqual(self.p._approved_idle_v,1.72696)
    def test_manual_accept_new_idle_and_next_tare(self):
        self.next_voltage=1.6697
        g=FakeGcmd(CONFIRM=1,NOZZLE_CLEAR=1)
        self.p.cmd_accept_idle(g)
        self.assertAlmostEqual(self.p._approved_idle_v,1.6697)
        self.assertTrue(self.head.waited)
        self.assertAlmostEqual(self.p._tare(),1.6697,places=3)
        self.assertTrue(g.out)
    def test_manual_over_500mv_rejected(self):
        self.next_voltage=2.30
        with self.assertRaisesRegex(CommandError,'manual envelope'):
            self.p.cmd_accept_idle(FakeGcmd(CONFIRM=1,NOZZLE_CLEAR=1))
        self.assertAlmostEqual(self.p._approved_idle_v,1.72696)
    def test_manual_stable_contact_is_not_auto_accepted(self):
        self.populate(2.09846)
        with self.assertRaisesRegex(CommandError,'auto limit'):self.p._tare()
    def test_manual_during_arm_rejected(self):
        self.p._arm_expires=21.
        with self.assertRaisesRegex(CommandError,'armed or probing'):
            self.p.cmd_accept_idle(FakeGcmd(CONFIRM=1,NOZZLE_CLEAR=1))
    def test_rebase_not_saved_to_config(self):
        src=(ROOT/'payload/malevich_xl_z_probe.py').read_text()
        func=src.split('    def cmd_accept_idle',1)[1].split('    def cmd_idle_status',1)[0]
        self.assertNotIn('configfile',func)
        self.assertNotIn('configfile.set',func)
        self.assertNotIn('configfile.save',func)
    def test_idle_status(self):
        g=FakeGcmd();self.p.cmd_idle_status(g)
        self.assertIn('1.72696',g.out[0])
if __name__=='__main__':unittest.main()
