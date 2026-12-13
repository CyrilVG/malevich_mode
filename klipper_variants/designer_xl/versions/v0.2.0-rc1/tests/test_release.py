"""Unit / filesystem tests. These are NOT physical TMC/DIAG hardware tests."""
import importlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from patch_homing import patch_homing, MARKER
from malevich_diag_guard import MalevichDiagGuard


# Subset of upstream-style homing.py; includes three code insertion anchors.
SAMPLE_HOMING = '''class HomingMove:
    def test(self, rest_time, print_time, movepos, speed):
        self.printer.send_event("homing:homing_move_begin", self)
        self.toolhead.flush_step_generation()
        for mcu_endstop, name in self.endstops:
            rest_time = self._calc_endstop_rate(mcu_endstop, movepos, speed)
            wait = mcu_endstop.home_start(print_time, ENDSTOP_SAMPLE_TIME,
                                          ENDSTOP_SAMPLE_COUNT, rest_time,
                                          triggered=True)
        try:
            self.printer.send_event("homing:homing_move_end", self)
        except self.printer.command_error as e:
            error = str(e)
'''


class PrinterError(Exception):
    pass


class FakeRegister:
    def __init__(self, value=0x1003):
        self.value = value
    def get_register(self, register):
        if register != 'CHOPCONF':
            raise ValueError(register)
        return self.value


class FakeDriver:
    def __init__(self, toff=3):
        self.mcu_tmc = FakeRegister(toff)


class FakeEnable:
    def __init__(self):
        self.names = []
    def set_motors_enable(self, names, val):
        self.names = names
    def lookup_enable(self, name):
        return self


class FakeToolhead:
    def __init__(self):
        self.slept = []
    def dwell(self, delay):
        self.slept.append(delay)
    def wait_moves(self):
        pass
    def get_last_move_time(self):
        return 10.0


class FakeReactor:
    def monotonic(self):
        return 200
    def pause(self, deadline):
        pass


class FakeGcode:
    def register_command(self, name, callback, desc=None):
        self.callback = callback


class FakePrinter:
    command_error = PrinterError
    config_error = PrinterError
    def __init__(self):
        self.events = {}
        self.objects = {
            'gcode': FakeGcode(),
            'toolhead': FakeToolhead(),
            'stepper_enable': FakeEnable(),
            'tmc2209 stepper_x': FakeDriver(),
            'tmc2209 stepper_y': FakeDriver(),
            'tmc2209 extruder': FakeDriver(),
        }
    def register_event_handler(self, name, callback):
        self.events[name] = callback
    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)
    def get_reactor(self):
        return FakeReactor()


class FakeConfig:
    def __init__(self, printer):
        self.printer = printer
    def get_printer(self):
        return self.printer
    def getboolean(self, name, default):
        return default
    def getint(self, name, default, **kw):
        return default
    def getfloat(self, name, default, **kw):
        return default


class FakeRail:
    def __init__(self, name):
        self.name = name
    def get_name(self):
        return self.name


class FakeEndstop:
    def __init__(self, value=0):
        self.value = value
    def query_endstop(self, print_time):
        return self.value


class FakeStepper:
    def get_step_dist(self):
        return 0.01


class FakeStepPos:
    stepper_name = 'stepper_x'
    start_pos = 0
    trig_pos = 100
    stepper = FakeStepper()


class FakeMove:
    def __init__(self, toolhead, value=0):
        self.endstops = [(FakeEndstop(value), 'x')]
        self.stepper_positions = [FakeStepPos()]
        self.toolhead = toolhead


class PatchTests(unittest.TestCase):
    def test_patch_compiles(self):
        patched = patch_homing(SAMPLE_HOMING)
        compile(patched, 'homing.py', 'exec')
        self.assertIn(MARKER, patched)
        self.assertIn('diag_guard.before_homing_move', patched)
        self.assertIn('diag_guard.after_homing_move', patched)
    def test_idempotent(self):
        patched = patch_homing(SAMPLE_HOMING)
        self.assertEqual(patch_homing(patched), patched)
    def test_reject_unknown_homing(self):
        with self.assertRaises(ValueError):
            patch_homing('def z():\n    pass\n')
    def test_reject_old_guard(self):
        with self.assertRaises(ValueError):
            patch_homing('diag_guard = 1\n' + SAMPLE_HOMING)


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.printer = FakePrinter()
        self.guard = MalevichDiagGuard(FakeConfig(self.printer))
    def test_ready(self):
        self.guard._ready()
    def test_enable_and_chopconf(self):
        self.guard._home_rails_begin(None, [FakeRail('stepper_x')])
        self.assertEqual(self.guard._prepped_axis, 'x')
        self.assertEqual(self.printer.objects['stepper_enable'].names,
                         ['stepper_x', 'stepper_y', 'extruder'])
    def test_toof_zero_blocks(self):
        self.printer.objects['tmc2209 extruder'].mcu_tmc.value = 0x1000
        with self.assertRaisesRegex(PrinterError, 'TOFF=0'):
            self.guard._home_rails_begin(None, [FakeRail('stepper_y')])
        self.assertEqual(self.guard.diag_stats['blocks'], 1)
    def test_idle_sampling_and_success(self):
        self.guard._home_rails_begin(None, [FakeRail('stepper_x')])
        move = FakeMove(self.printer.objects['toolhead'])
        self.guard.before_homing_move(move)
        self.guard.after_homing_move(move)
        self.guard._home_rails_end(None, [FakeRail('stepper_x')])
        self.assertEqual(self.guard.diag_stats['passes'], 1)
    def test_active_diag_rejected(self):
        self.guard._home_rails_begin(None, [FakeRail('stepper_x')])
        with self.assertRaisesRegex(PrinterError, 'DIAG active'):
            self.guard.before_homing_move(
                FakeMove(self.printer.objects['toolhead'], value=1))
        self.assertEqual(self.guard.diag_stats['transients'], 1)
        self.assertEqual(self.guard.diag_stats['blocks'], 1)
    def test_short_move_rejected(self):
        self.guard._home_rails_begin(None, [FakeRail('stepper_x')])
        move = FakeMove(self.printer.objects['toolhead'])
        move.stepper_positions[0].trig_pos = 20
        with self.assertRaisesRegex(PrinterError, 'triggered after'):
            self.guard.after_homing_move(move)
        self.assertEqual(self.guard.diag_stats['short_moves'], 1)
    def test_z_untouched(self):
        move = FakeMove(self.printer.objects['toolhead'])
        move.endstops = [(FakeEndstop(), 'z')]
        self.assertEqual(self.guard.sample_parameters(move, .000015, 4),
                         (.000015, 4))
    def test_stats_not_dict_callback(self):
        self.assertFalse(hasattr(self.guard, 'stats'))
        self.assertEqual(self.guard.get_status(0)['passes'], 0)
    def test_status(self):
        messages = []
        class Gcmd:
            def respond_info(self, message):
                messages.append(message)
        self.guard.cmd_status(Gcmd())
        self.assertIn('minimum travel=0.50mm', messages[0])
        self.assertIn('debounce=100us x 8', messages[0])


class InstallerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.k = self.base / 'klipper'
        self.c = self.base / 'config'
        self.b = self.base / 'backups'
        (self.k / 'klippy/extras').mkdir(parents=True)
        self.c.mkdir()
        (self.k / 'klippy/extras/homing.py').write_text(SAMPLE_HOMING)
        (self.c / 'printer.cfg').write_text('[printer]\nkinematics: corexy\n')
    def tearDown(self):
        self.tmp.cleanup()
    def invoke(self, action, *extra):
        return subprocess.run([
            sys.executable, str(ROOT / 'installer.py'), action,
            '--klipper-dir', str(self.k), '--config-dir', str(self.c),
            '--backup-dir', str(self.b), '--no-restart', *extra,
        ], capture_output=True, text=True)
    def test_install_rollback(self):
        self.assertEqual(self.invoke('install', '--dry-run').returncode, 0)
        self.assertFalse(self.b.exists())
        self.assertEqual(self.invoke('install').returncode, 0)
        self.assertIn(MARKER, (self.k/'klippy/extras/homing.py').read_text())
        self.assertIn('[include malevich_diag_guard.cfg]',
                      (self.c/'printer.cfg').read_text())
        self.assertTrue((self.k/'klippy/extras/malevich_diag_guard.py').exists())
        self.assertEqual(self.invoke('install').returncode, 0)  # idempotent
        self.assertEqual(self.invoke('rollback', '--dry-run').returncode, 0)
        self.assertEqual(self.invoke('rollback').returncode, 0)
        self.assertEqual((self.k/'klippy/extras/homing.py').read_text(),
                         SAMPLE_HOMING)
        self.assertFalse((self.k/'klippy/extras/malevich_diag_guard.py').exists())
        self.assertFalse((self.c/'malevich_diag_guard.cfg').exists())
        self.assertNotIn('malevich_diag_guard.cfg', (self.c/'printer.cfg').read_text())
    def test_rollback_does_not_discard_edits(self):
        self.assertEqual(self.invoke('install').returncode, 0)
        with (self.c/'printer.cfg').open('a') as out:
            out.write('# personal change\n')
        self.assertNotEqual(self.invoke('rollback').returncode, 0)
        self.assertEqual(self.invoke('rollback', '--force').returncode, 0)
    def test_existing_older_guard_rejected(self):
        h = self.k / 'klippy/extras/homing.py'
        h.write_text('diag_guard = True\n' + SAMPLE_HOMING)
        self.assertNotEqual(self.invoke('install').returncode, 0)
        self.assertFalse(self.b.exists())


if __name__ == '__main__':
    unittest.main(verbosity=2)
