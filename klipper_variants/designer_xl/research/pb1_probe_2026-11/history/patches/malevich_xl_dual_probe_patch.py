#!/usr/bin/env python3
"""Malevich XL v0.4 + session tare v2 + G28 two-stage:
Two-stage MCU-stopped *standard PROBE* for Z_TILT / BED_MESH / PROBE.

No macros/core/MCU changes. Installer refuses unknown code layouts.
Backup and atomic replace; supports optional target path argument.
"""
import ast
from datetime import datetime
import os
from pathlib import Path
import shutil
import sys
import tempfile

MOD = Path('/home/pi/klipper/klippy/extras/malevich_xl_z_probe.py')
MARK = '# XL_DUAL_STAGE_STANDARD_PROBE_V1'


def once(source, needle, replacement, purpose):
    count = source.count(needle)
    if count != 1:
        raise ValueError(f'{purpose}: expected one code anchor, found {count}')
    return source.replace(needle, replacement, 1)


def find_method(source, name):
    tree = ast.parse(source)
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MalevichXLZProbe']
    if len(classes) != 1:
        raise ValueError('MalevichXLZProbe class not found')
    methods = [n for n in classes[0].body if isinstance(n, ast.FunctionDef) and n.name == name]
    if len(methods) != 1:
        raise ValueError(f'Expected exactly one method {name}')
    return methods[0]


def replace_method(source, name, replacement):
    node = find_method(source, name)
    lines = source.splitlines(keepends=True)
    return ''.join(lines[:node.lineno-1]) + replacement + ''.join(lines[node.end_lineno:])


def patch(source):
    if MARK in source:
        return source
    if '# XL_SESSION_TARE_200MV_V1' not in source or '# XL_SESSION_PARK_BEFORE_FIRST_POINT_V2' not in source:
        raise ValueError('Install session tare v2 first; do not patch an unknown run_probe()')
    if '# XL_TWO_STAGE_Z_HOME_V1' not in source:
        raise ValueError('Install the working two-stage G28 patch first')
    for name in ('_setup_trigger', '_on_homing_move_begin', 'run_probe',
                 '_begin_probe_session', '_check_probe_session_idle',
                 'end_probe_session', 'cmd_home_two_stage'):
        find_method(source, name)

    source = once(source,
        '        self._probe_active = False\n'
        '        self._probe_speed = None\n'
        '        if self.enable_probe_bridge and self.allow_probing:\n',
        '        self._probe_active = False\n'
        '        self._probe_speed = None\n'
        '        # Native Klipper probe sessions use this two-pass MCU stop.\n'
        '        # PROBE_SPEED continues to control the *fine* pass.\n'
        "        self.probe_two_stage = config.getboolean('probe_two_stage', True)\n"
        "        self.probe_coarse_speed = config.getfloat(\n"
        "            'probe_coarse_speed', 3.0, above=0., maxval=5.0)\n"
        "        self.probe_coarse_threshold_mv = config.getfloat(\n"
        "            'probe_coarse_threshold_mv', 200.0, minval=50., maxval=500.)\n"
        "        self.probe_coarse_retract_mm = config.getfloat(\n"
        "            'probe_coarse_retract_mm', 2.0, above=0., maxval=5.0)\n"
        '        self._probe_coarse_phase = False\n'
        '        self._probe_coarse_effective_mv = None\n'
        '        if self.probe_two_stage and not (self.require_park_tare and self.auto_park_probe):\n'
        "            raise config.error('XL PROBE two-stage requires off-glass session tare')\n"
        '        if self.enable_probe_bridge and self.allow_probing:\n',
        'new config/state')

    source = once(source,
        '        threshold_mv = (self._two_stage_trigger_mv\n'
        '                        if self._two_stage_active else self.threshold_mv)\n',
        '        # Coarse pass only: low-force stop. Standard probe and G28 fine\n'
        '        # preserve the calibrated 1493mV force trigger.\n'
        '        threshold_mv = (\n'
        '            self._probe_coarse_effective_mv\n'
        '            if self._probe_active and self._probe_coarse_phase\n'
        '            else self._two_stage_trigger_mv\n'
        '            if self._two_stage_active else self.threshold_mv)\n',
        'MCU threshold selection')

    source = once(source,
        '            if (self._probe_speed is None\n'
        '                or self._probe_speed > self.max_probe_speed):\n'
        '                raise self.printer.command_error(\n'
        "                    'XL PROBE: requested speed exceeds max_probe_speed')\n",
        '            speed_limit = (self.probe_coarse_speed if self._probe_coarse_phase\n'
        '                           else self.max_probe_speed)\n'
        '            if (self._probe_speed is None or self._probe_speed > speed_limit):\n'
        '                raise self.printer.command_error(\n'
        "                    'XL PROBE: requested speed exceeds stage speed limit')\n",
        'coarse speed check')

    # Use the existing MCU's DescendToEndstopHelper for BOTH phases.
    # Its only returned result MUST come from the fine (1493mV) pass.
    new_run = '''    def run_probe(self, gcmd):
        # Called by Klipper's ProbePointsHelper, not by custom macros.
        # Session tare was taken once in _begin_probe_session (v2).
        if self.require_park_tare and self.auto_park_probe:
            self._check_probe_session_idle()
        params = self._probe_params.get_probe_params(gcmd)
        fine_speed = params['probe_speed']
        if fine_speed > self.max_probe_speed:
            raise self.printer.command_error(
                'XL PROBE fine speed %.3f exceeds %.3f mm/s'
                % (fine_speed, self.max_probe_speed))
        parked = self._probe_session_park
        if self.probe_two_stage and parked is None:
            raise self.printer.command_error('XL PROBE: no session parked zero')
        self._probe_active = True
        try:
            if self.probe_two_stage:
                toolhead = self.printer.lookup_object('toolhead')
                # Keep the one off-glass session zero. However XY cable
                # tension can add up to ~185mV at an UNLOADED point. The
                # coarse threshold must be at least +200mV ABOVE that local
                # unloaded value, otherwise it may hit before glass contact.
                # This is trigger compensation, NOT a new tare; the fine pass
                # still uses +1493mV above the original parked reference.
                toolhead.wait_moves()
                initial_delta_mv = (self._value() - parked[0] * self.vref) * 1000.
                coarse_mv = max(self.probe_coarse_threshold_mv,
                                initial_delta_mv + self.probe_coarse_threshold_mv)
                if (not math.isfinite(coarse_mv)
                    or coarse_mv >= self.threshold_mv - 400.):
                    raise self.printer.command_error(
                        'XL PROBE: coarse threshold +%.1fmV too close to '
                        'fine threshold +%.1fmV' % (coarse_mv, self.threshold_mv))
                self._probe_coarse_effective_mv = coarse_mv

                # Coarse pass: MCU endstop at unloaded PB1 +200mV, max 3mm/s.
                # Build an internal GCmd only to select the coarse speed;
                # all motion/trigger execution is stock Klipper homing.
                coarse_params = dict(gcmd.get_command_parameters())
                coarse_params['PROBE_SPEED'] = str(self.probe_coarse_speed)
                coarse_gcmd = self.gcode.create_gcode_command(
                    gcmd.get_command(), gcmd.get_commandline(), coarse_params)
                self._probe_coarse_phase = True
                self._probe_speed = self.probe_coarse_speed
                self._park_tare = parked  # MCU setup consumes a one-shot copy
                self._probe_homing.descend_until_trigger(coarse_gcmd)
                # Discard the coarse result: it must NEVER reach bed_mesh or
                # z_tilt. Only the calibrated fine contact is reported.
                self._probe_homing.clear_trigger_positions()
                self._probe_coarse_phase = False

                # Retract physically from coarse contact by 2mm. Do not
                # rewrite Klipper's Z kinematics/position during probing.
                p = list(toolhead.get_position())
                p[2] += self.probe_coarse_retract_mm
                toolhead.manual_move(p, params['lift_speed'])
                toolhead.wait_moves()

                # Fine pass: same parked baseline, calibrated +1493mV,
                # and PROBE_SPEED (default or gcode-specified).
                self._park_tare = parked
                self._probe_speed = fine_speed
                self._probe_homing.descend_until_trigger(gcmd)
            else:
                if parked is not None:
                    self._park_tare = parked
                self._probe_speed = fine_speed
                self._probe_homing.descend_until_trigger(gcmd)
        except Exception:
            # Do not leave the first-stage result in a partially failed
            # session if MCU homing fails.
            self._probe_homing.clear_trigger_positions()
            raise
        finally:
            self._probe_coarse_phase = False
            self._probe_coarse_effective_mv = None
            self._probe_active = False
            self._probe_speed = None

'''
    source = replace_method(source, 'run_probe', new_run)
    source = MARK + '\n' + source
    ast.parse(source)
    # Assert both Klipper hooks remain present and unused by our patch.
    for label in ('start_probe_session', '_begin_probe_session', 'cmd_home_two_stage'):
        find_method(source, label)
    return source


def main():
    dest = Path(sys.argv[1]) if len(sys.argv) >= 2 else MOD
    if not dest.is_file() or dest.is_symlink():
        raise SystemExit(f'Module unavailable: {dest}')
    original = dest.read_text(encoding='utf-8')
    try:
        updated = patch(original)
        ast.parse(updated)
    except (ValueError, SyntaxError) as exc:
        raise SystemExit('ABORTED; no changes: ' + str(exc))
    if updated == original:
        print('Already installed: no changes')
        return
    backup = dest.with_name(dest.name + '.bak-dual-probe-' +
                            datetime.now().strftime('%Y%m%d-%H%M%S'))
    shutil.copy2(dest, backup)
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile('w', encoding='utf-8',
                                         dir=dest.parent, prefix='.xlprobe.',
                                         delete=False) as tmp:
            tmp.write(updated)
            tmp_name = tmp.name
        os.chmod(tmp_name, dest.stat().st_mode & 0o777)
        os.replace(tmp_name, dest)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)
        shutil.copy2(backup, dest)
        raise
    print('UPDATED:', dest)
    print('BACKUP: ', backup)
    print('G28 unchanged; no changes to Klipper core, MCU firmware, or macros.')
    print('Standard PROBE: MCU coarse +200mV at 3mm/s -> retract 2mm ->')
    print('MCU fine +1493mV at PROBE_SPEED; only fine result is returned.')
    print('Then issue FIRMWARE_RESTART (or restart Klipper service).')

if __name__ == '__main__':
    main()
