#!/usr/bin/env python3
"""Offline synthetic ADC tests for the exact v0.2.2 payload (does not open serial)."""
import importlib.util
import pathlib
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PAYLOAD = ROOT / 'payload/malevich_xl_z_probe.py'

# Minimum fake API needed for exercising LoadCellEndstop, no real Klipper.
fake_mcu = types.ModuleType('mcu')


class DummyCmd:
    def __init__(self):
        self.sent = []
    def send(self, args):
        self.sent.append(list(args))


class FakeDispatch:
    def __init__(self, mcu):
        self.steppers = []
    def get_command_queue(self):
        return object()
    def get_oid(self):
        return 12
    def add_stepper(self, s):
        self.steppers.append(s)
    def get_steppers(self):
        return self.steppers


fake_mcu.TriggerDispatch = FakeDispatch
fake_mcu.MCU_trsync = types.SimpleNamespace(REASON_ENDSTOP_HIT=1, REASON_COMMS_TIMEOUT=4)
sys.modules['mcu'] = fake_mcu
pkg = types.ModuleType('_probe_test_pkg')
pkg.__path__ = []
sys.modules['_probe_test_pkg'] = pkg
sys.modules['_probe_test_pkg.probe'] = types.ModuleType('_probe_test_pkg.probe')
spec = importlib.util.spec_from_file_location('_probe_test_pkg.module', PAYLOAD)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FakeReactor:
    NEVER = 1e99
    def __init__(self):
        self.t = 0.0
        self.adc = None
        self.feed = False
        self.signal = 1.74
    def monotonic(self):
        return self.t
    def pause(self, to_time):
        until = max(self.t, to_time)
        if self.feed:
            t = self.t
            samples = []
            while t + 0.004 <= until + 1.e-7:
                t += 0.004
                samples.append((t, self.signal / 3.3))
            if samples:
                self.t = until
                self.adc.callback(samples)
                return self.t
        self.t = until
        return self.t
    def register_timer(self, fn, when):
        return (fn, when)
    def unregister_timer(self, timer):
        pass


class FakeMCU:
    def __init__(self):
        self.cmd = DummyCmd()
    def estimated_print_time(self, monotonic):
        return monotonic
    def register_config_callback(self, f):
        f()
    def lookup_command(self, name, cq=None):
        return self.cmd


class FakeADC:
    def __init__(self, mcu):
        self.mcu = mcu
    def get_mcu(self):
        return self.mcu
    def setup_adc_sample(self, *a):
        pass
    def setup_adc_callback(self, f):
        self.callback = f


class FakeToolhead:
    def wait_moves(self):
        pass
    def get_last_move_time(self):
        return 0.0


class FakePrinter:
    command_error = RuntimeError
    def __init__(self, reactor, adc):
        self.reactor = reactor
        self.adc = adc
        self.toolhead = FakeToolhead()
    def get_reactor(self):
        return self.reactor
    def lookup_object(self, name):
        if name == 'pins':
            return types.SimpleNamespace(setup_pin=lambda typ, name: self.adc)
        if name == 'toolhead':
            return self.toolhead
        raise ValueError(name)


class FakeConfig:
    error = RuntimeError
    def __init__(self, printer):
        self.printer = printer
        self.settings = {'sensor_pin': 'PB1', 'idle_voltage': 1.74}
    def get_printer(self):
        return self.printer
    def get_name(self):
        return 'malevich_xl_z_probe'
    def get(self, key):
        return self.settings[key]
    def getfloat(self, key, default=None, **kwargs):
        if key in self.settings:
            return float(self.settings[key])
        if default is None:
            raise KeyError(key)
        return float(default)
    def getint(self, key, default, **kwargs):
        return int(self.settings.get(key, default))


class ProbeSyntheticTest(unittest.TestCase):
    def setUp(self):
        self.reactor = FakeReactor()
        self.mcu = FakeMCU()
        self.adc = FakeADC(self.mcu)
        self.reactor.adc = self.adc
        self.load = module.LoadCellEndstop(FakeConfig(FakePrinter(self.reactor, self.adc)))

    def arm(self, at=0):
        self.load._tare_v = 1.74
        self.load._arm_time = at
        self.load._armed = True
        self.load._last_rx = self.reactor.monotonic()

    def test_delayed_packet_is_fault_not_contact(self):
        self.arm()
        self.reactor.t = 10.0
        self.load._on_adc([(9.5, 1.82 / 3.3)] * 3)
        self.assertIn('old', self.load._fault)
        self.assertEqual(len(self.mcu.cmd.sent), 1)
        self.assertNotIn(None, self.mcu.cmd.sent)

    def test_fresh_contact_three_samples_once(self):
        self.reactor.t = 10.0
        self.arm(at=9)
        self.load._on_adc([(9.991, 1.82 / 3.3), (9.995, 1.82 / 3.3), (9.999, 1.82 / 3.3)])
        self.assertIsNone(self.load._fault)
        self.assertFalse(self.load._armed)
        self.assertEqual(len(self.mcu.cmd.sent), 1)
        self.assertGreaterEqual(self.load._last_g, 70.)

    def test_30s_collect_7500_samples(self):
        self.reactor.feed = True
        vals = self.load.sample(30.)
        self.assertEqual(len(vals), 7500)
        self.assertAlmostEqual(vals[0], 1.74, places=6)
        self.assertIsNone(self.load._collect)

    def test_no_packets_timeout(self):
        self.arm()
        self.reactor.t = 0.11
        self.load._watchdog(self.reactor.t)
        self.assertIn('no ADC packets', self.load._fault)

    def test_watchdog_old_measurements(self):
        self.arm()
        self.reactor.t = 2.0
        self.load._last_rx = 1.99
        self.load._last_t = 1.5
        self.load._watchdog(self.reactor.t)
        self.assertIn('old', self.load._fault)

    def test_sensitivity_rejection_keeps_previous(self):
        before = self.load.sens_v
        with self.assertRaises(RuntimeError):
            self.load.set_sensitivity(.1)
        self.assertEqual(before, self.load.sens_v)

    def test_unstable_calibration_rejected(self):
        vals = [1.74] * 125 + [1.80] * 125
        with self.assertRaises(RuntimeError):
            self.load.check_stable(vals, 'calibration')


if __name__ == '__main__':
    unittest.main(verbosity=2)
