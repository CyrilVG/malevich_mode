import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOL = ROOT / 'malevich_xl_tool.py'


class ToolkitTest(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.t.name)
        self.config = self.home / 'printer_data/config'
        self.extras = self.home / 'klipper/klippy/extras'
        self.config.mkdir(parents=True)
        self.extras.mkdir(parents=True)
        (self.extras / 'probe.py').write_text('# stub probe\n')
        self.printer = self.config / 'printer.cfg'
        self.printer.write_text('[include board_pins.cfg]\n[include macros.cfg]\n'
                                '[stepper_z]\nstep_pin: PB3\n'
                                'endstop_pin: PC13\nposition_endstop: 0.465\n'
                                'homing_retract_dist: 5\nposition_min: -5\n'
                                'position_max: 175\n')
        (self.config / 'board_pins.cfg').write_text('[board_pins]\naliases: TMC_UART=PB10\n')
        (self.config / 'macros.cfg').write_text('[gcode_macro HELLO]\ngcode:\n    M117 Hello\n')

    def tearDown(self):
        self.t.cleanup()

    def run_tool(self, *args, ok=True):
        p = subprocess.run([sys.executable, str(TOOL), '--home', str(self.home), *args],
                           capture_output=True, text=True)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        else:
            self.assertNotEqual(p.returncode, 0)
        return p

    def sessions(self):
        return sorted((self.home / 'malevich-xl-probe-backups').glob('*/manifest.json'))

    def test_snapshot_contains_config(self):
        import tarfile
        self.run_tool('snapshot')
        archives = list((self.home / 'malevich-xl-probe-backups').rglob('full_config_snapshot.tar.gz'))
        self.assertEqual(len(archives), 1)
        with tarfile.open(archives[0], 'r:gz') as tf:
            self.assertIn('printer_data/config/printer.cfg', tf.getnames())
        self.assertTrue(self.printer.exists())

    def test_audit_readonly(self):
        before = self.printer.read_bytes()
        p = self.run_tool('audit')
        self.assertIn('ACTIVE INCLUDE GRAPH', p.stdout)
        self.assertEqual(before, self.printer.read_bytes())

    def test_install_enable_then_rollback(self):
        baseline = self.printer.read_bytes()
        self.run_tool('install')
        self.assertEqual(baseline, self.printer.read_bytes())
        self.assertTrue((self.extras / 'malevich_xl_z_probe.py').exists())
        self.run_tool('enable')
        self.assertIn('[include xl_z_probe.cfg]', self.printer.read_text())
        self.assertIn('endstop_pin: PC13', self.printer.read_text())
        sessions = self.sessions()
        self.assertEqual(len(sessions), 2)
        enable_session = next(p.parent for p in sessions if 'enable' in p.parent.name)
        install_session = next(p.parent for p in sessions if 'install' in p.parent.name)
        self.run_tool('rollback', '--session', str(enable_session))
        self.assertEqual(baseline, self.printer.read_bytes())
        self.run_tool('rollback', '--session', str(install_session))
        self.assertFalse((self.extras / 'malevich_xl_z_probe.py').exists())
        self.assertFalse((self.config / 'xl_z_probe.cfg').exists())

    def test_existing_pb1_conflict_blocks_enable(self):
        self.run_tool('install')
        (self.config / 'xl_adc_test.cfg').write_text('[adc_temperature test]\nsensor_pin: PB1\n')
        self.printer.write_text('[include xl_adc_test.cfg]\n[stepper_z]\nendstop_pin: PC13\n')
        self.run_tool('enable', ok=False)
        self.assertNotIn('xl_z_probe.cfg', self.printer.read_text())

    def test_cleanup_orphan_and_rollback(self):
        legacy = self.config / 'xl_force_cal.cfg'
        legacy.write_text('[gcode_macro OLD]\ngcode:\n    RESPOND MSG="old"\n')
        active = self.config / 'xl_z_safe.cfg'
        active.write_text('[gcode_macro SAFETY]\ngcode:\n    RESPOND MSG="safe"\n')
        self.printer.write_text('[include xl_z_safe.cfg]\n[stepper_z]\nendstop_pin: PC13\n')
        p = self.run_tool('cleanup')
        self.assertIn('ELIGIBLE:', p.stdout)
        self.assertTrue(legacy.is_file())
        self.run_tool('cleanup', '--apply', '--confirm', 'QUARANTINE_ORPHANS')
        self.assertFalse(legacy.exists())
        self.assertTrue(active.exists())
        sess = self.sessions()[-1].parent
        self.run_tool('rollback', '--session', str(sess))
        self.assertTrue(legacy.exists())

    def test_readonly_guards_preserve_custom_G28(self):
        self.run_tool('install')
        self.run_tool('enable')
        macros = self.config / 'macros.cfg'
        macros.write_text('[gcode_macro G28]\ngcode:\n    G28.1\n')
        p = self.run_tool('switch-z', '--confirm', 'I_TESTED_TRSYNC_STOP', ok=False)
        self.assertIn('Custom G28', p.stderr)
        self.assertIn('endstop_pin: PC13', self.printer.read_text())

    def test_manual_switch_z_and_rollback(self):
        self.run_tool('install')
        self.run_tool('enable')
        before = self.printer.read_bytes()
        self.run_tool('switch-z', '--confirm', 'I_TESTED_TRSYNC_STOP')
        s = self.printer.read_text()
        self.assertIn('endstop_pin: probe:z_virtual_endstop', s)
        self.assertIn('# saved by Malevich probe switch: position_endstop:', s)
        self.assertIn('homing_retract_dist: 0', s)
        self.assertIn('position_max: 175', s)
        sess = [p.parent for p in self.sessions() if 'switch_z' in p.parent.name][0]
        self.run_tool('rollback', '--session', str(sess))
        self.assertEqual(before, self.printer.read_bytes())

    def test_rollback_refuses_to_overwrite_manual_edits(self):
        self.run_tool('install')
        self.run_tool('enable')
        sess = next(p.parent for p in self.sessions() if 'enable' in p.parent.name)
        self.printer.write_text(self.printer.read_text() + '\n# later human edit\n')
        self.run_tool('rollback', '--session', str(sess), ok=False)
        self.assertIn('later human edit', self.printer.read_text())

    def test_cfg_backup_preserved(self):
        old = self.config / 'printer.cfg.backup'
        old.write_text('keep me')
        self.run_tool('install')
        self.run_tool('enable')
        self.run_tool('cleanup', '--apply', '--confirm', 'QUARANTINE_ORPHANS')
        self.assertEqual(old.read_text(), 'keep me')


if __name__ == '__main__':
    unittest.main()
