from pathlib import Path
import collections
import importlib.util
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

p = load('tension_v022_test', ROOT / 'malevich_xl_tension_map.py')
h = load('installer_v022_test', ROOT / 'hotfix.py')

class Printer:
    command_error = RuntimeError

class MCU:
    def estimated_print_time(self, t):
        return t

class Sensor:
    def __init__(self, delay=0.105, voltage=1.6, skip=0, active=True):
        self.samples = collections.deque(maxlen=256)
        self._mcu = MCU()
        self.rate_hz = 250
        self.vref = 3.3
        self.raw_min_v = 0.2
        self.raw_max_v = 3.27
        self.delay, self.voltage, self.skip, self.active = delay, voltage, skip, active
        self.next_timestamp = 9.0
        self.n = 0
    def update(self, now):
        if not self.active:
            return
        while self.next_timestamp <= now - self.delay:
            if not self.skip or self.n % self.skip:
                self.samples.append((self.next_timestamp, self.voltage / self.vref))
            self.n += 1
            self.next_timestamp += 0.004

class Reactor:
    def __init__(self, sensor, now=10.):
        self.sensor = sensor
        self.now = now
        self.sensor.update(self.now)
    def monotonic(self):
        return self.now
    def pause(self, t):
        self.now = t
        self.sensor.update(self.now)

class SampleTests(unittest.TestCase):
    def make(self, delay=0.105, voltage=1.6, skip=0, active=True):
        s = Sensor(delay, voltage, skip, active)
        r = Reactor(s)
        obj = p.XLMap.__new__(p.XLMap)
        obj.reactor = r
        obj.sample_window = 0.15
        obj.printer = Printer()
        return obj, s, r
    def test_delayed_packets_still_complete_window(self):
        obj, sensor, reactor = self.make(delay=0.105)
        v, noise, n = obj._fresh_voltage(sensor)
        self.assertAlmostEqual(v, 1.6, places=4)
        self.assertGreaterEqual(n, 28)
        self.assertGreaterEqual(reactor.now - 10.0, 0.25)
        self.assertEqual(noise, 0)
    def test_repeated_readings_do_not_reuse_old_window(self):
        obj, sensor, reactor = self.make(delay=0.105)
        v1, _, _ = obj._fresh_voltage(sensor)
        sensor.voltage = 1.85
        v2, _, _ = obj._fresh_voltage(sensor)
        self.assertAlmostEqual(v1, 1.6, places=3)
        self.assertAlmostEqual(v2, 1.85, places=3)
    def test_dropped_some_samples_allowed(self):
        obj, sensor, reactor = self.make(delay=0.115, skip=5)
        v, noise, n = obj._fresh_voltage(sensor)
        self.assertGreaterEqual(n, 28)
    def test_no_adc_data_times_out(self):
        obj, sensor, reactor = self.make(active=False)
        with self.assertRaisesRegex(RuntimeError, 'ADC window timeout'):
            obj._fresh_voltage(sensor)
        self.assertGreaterEqual(reactor.now - 10.0, 1.5)
    def test_adc_saturation_rejected(self):
        obj, sensor, reactor = self.make(voltage=3.26)
        with self.assertRaisesRegex(RuntimeError, 'usable voltage range'):
            obj._fresh_voltage(sensor)
    def test_config_does_not_resolve_toolhead_early(self):
        class Gcode:
            def register_command(self, *a, **k):
                pass
        class FakePrinter:
            def get_reactor(self): return object()
            def lookup_object(self, name):
                if name == 'gcode': return Gcode()
                raise RuntimeError('Unknown config object '+name)
        class Section:
            def __init__(self,axis): self.axis=axis
            def getfloat(self,k):
                if self.axis=='x': return -21 if k=='position_min' else 340
                return 0 if k=='position_min' else 325
        class FakeConfig:
            error = ValueError
            def get_printer(self): return FakePrinter()
            def getfloat(self,k,d,**kw): return d
            def get(self,k,d): return d
            def getsection(self,name): return Section(name[-1])
        obj=p.XLMap(FakeConfig())
        self.assertIsNone(obj.toolhead)

class InstallTests(unittest.TestCase):
    def test_checksum_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            installed = h.target(home)
            installed.parent.mkdir(parents=True)
            source = Path('/mnt/data/malevich_xl_tension_auto_v021/malevich_xl_tension_map.py')
            if not source.is_file(): self.skipTest('Prior release source not mounted')
            installed.write_bytes(source.read_bytes())
            self.assertEqual(h.check(home), h.OLD_SHA256)
            h.install(home)
            self.assertEqual(h.sha(installed), h.NEW_SHA256)
            self.assertEqual(h.check(home), h.NEW_SHA256)
            h.rollback(home)
            self.assertEqual(h.sha(installed), h.OLD_SHA256)
    def test_unknown_version_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp)
            installed=h.target(home)
            installed.parent.mkdir(parents=True)
            installed.write_text('# other content\n')
            with self.assertRaisesRegex(RuntimeError, 'Unknown installed module'):
                h.install(home)
            self.assertEqual(installed.read_text(), '# other content\n')

if __name__=='__main__': unittest.main()
