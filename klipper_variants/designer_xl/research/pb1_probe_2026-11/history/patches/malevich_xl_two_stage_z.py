#!/usr/bin/env python3
"""Malevich XL Z: install an MCU-stopped two-stage G28 Z.

Works on v0.4.0 with or without the previously installed session-tare v1/v2
patches. Does not alter Klipper core or STM32 firmware. Idempotent, backups,
all checks before writing. Tested against bundled v0.4.0, not on printer.
"""
import ast
import re
import sys
import shutil
from datetime import datetime
from pathlib import Path

MARK = '# XL_TWO_STAGE_Z_HOME_V1'
MOD = Path('/home/pi/klipper/klippy/extras/malevich_xl_z_probe.py')
MAC = Path('/home/pi/printer_data/config/macros.cfg')


def once(s, before, after, where):
    n = s.count(before)
    if n != 1:
        raise ValueError('%s: expected exactly one anchor, found %d' % (where, n))
    return s.replace(before, after, 1)


def patch_module(s):
    if MARK in s:
        return s
    # Separate lifecycle from legacy limited homing and normal probing.
    s = once(s,
        '        # Limited homing (not standard G28.1 with a 927 mm search).\n'
        '        self._limited_home_active = False\n',
        '        # Limited homing (not standard G28.1 with a 927 mm search).\n'
        '        self._limited_home_active = False\n'
        '        self._two_stage_active = False\n'
        '        self._two_stage_trigger_mv = None\n',
        'constructor state')
    s = once(s,
        "        self.gcode.register_command('XL_Z_HOME_LIMITED', self.cmd_home_limited,\n"
        "                                    desc='MCU-triggered Z home with short operator-confirmed travel')\n",
        "        self.gcode.register_command('XL_Z_HOME_LIMITED', self.cmd_home_limited,\n"
        "                                    desc='MCU-triggered Z home with short operator-confirmed travel')\n"
        "        self.gcode.register_command('XL_Z_HOME_TWO_STAGE', self.cmd_home_two_stage,\n"
        "                                    desc='Fast +200mV MCU stop, retract, slow force-calibrated Z home')\n",
        'gcode registration')

    # Threshold on MCU changes ONLY while one of the two Z homing phases is
    # armed. Never changes the threshold used by PROBE, Z_TILT or bed mesh.
    s = once(s,
        "        if avg_v + self.threshold_mv / 1000. >= self.raw_max_v - 0.050:\n"
        "            raise self.printer.command_error(\n"
        "                'XL Z: no ADC headroom for %.0f mV trigger from %.4f V baseline'\n"
        "                % (self.threshold_mv, avg_v))\n"
        "        threshold_frac = self.threshold_mv / 1000. / self.vref\n",
        "        threshold_mv = (self._two_stage_trigger_mv\n"
        "                        if self._two_stage_active else self.threshold_mv)\n"
        "        if threshold_mv is None:\n"
        "            raise self.printer.command_error('XL TWO STAGE: trigger phase not selected')\n"
        "        if avg_v + threshold_mv / 1000. >= self.raw_max_v - 0.050:\n"
        "            raise self.printer.command_error(\n"
        "                'XL Z: no ADC headroom for %.0f mV trigger from %.4f V baseline'\n"
        "                % (threshold_mv, avg_v))\n"
        "        threshold_frac = threshold_mv / 1000. / self.vref\n",
        'MCU threshold override')
    s = once(s,
        '        if not self._probe_active and not self._limited_home_active:\n',
        '        if not (self._probe_active or self._limited_home_active or self._two_stage_active):\n',
        'arm state consume')
    s = once(s,
        '        if (not self._probe_active and not self._limited_home_active and self.arm_required\n',
        '        if (not self._probe_active and not self._limited_home_active\n'
        '            and not self._two_stage_active and self.arm_required\n',
        'arm gate')
    s = once(s,
        '        if self._limited_home_active:\n'
        '            actual_start_z = hmove.toolhead.get_position()[2]\n',
        '        if self._two_stage_active:\n'
        '            # Two-stage homing owns the temporary Z frame. Do not\n'
        '            # apply the old <=5/30mm limited-home proximity restriction.\n'
        '            actual_start_z = hmove.toolhead.get_position()[2]\n'
        '            if (not math.isfinite(actual_start_z) or actual_start_z <= 0.\n'
        '                or actual_start_z > self._z_max + 0.000001):\n'
        "                raise self.printer.command_error('XL TWO STAGE: invalid search distance')\n"
        '        elif self._limited_home_active:\n'
        '            actual_start_z = hmove.toolhead.get_position()[2]\n',
        'homing movement gate')
    s = once(s,
        '        if not prepared or not (self.allow_homing or self._limited_home_active or\n'
        '                                (self._probe_active and self.allow_probing)):\n',
        '        if not prepared or not (self.allow_homing or self._limited_home_active or\n'
        '                                self._two_stage_active or\n'
        '                                (self._probe_active and self.allow_probing)):\n',
        'MCU endstop arm')

    new_method = '''    def cmd_home_two_stage(self, gcmd):
        """Z home without an initial known Z, stopped by MCU on both passes.

        The coarse threshold is deliberately lower than the final force
        threshold: measured nozzle deformation was only ~0.59mm from
        baseline+200mV to ADC saturation. A rapid 1493mV coarse homing
        would consume that entire window before the MCU filter responds.
        """
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('XL TWO STAGE: CONFIRM=1 required')
        travel = gcmd.get_float('TRAVEL', self._z_max, above=0.,
                                 maxval=self._z_max)
        coarse_speed = gcmd.get_float('COARSE_SPEED', 3.0, above=0., maxval=5.0)
        coarse_mv = gcmd.get_float('COARSE_MV', 200.0, minval=100., maxval=500.)
        fine_speed = gcmd.get_float('FINE_SPEED', 0.15, above=0., maxval=0.5)
        retract = gcmd.get_float('RETRACT', 2.0, above=0., maxval=5.)
        fine_travel = gcmd.get_float('FINE_TRAVEL', 4.0,
                                     above=retract, maxval=10.)
        if self._limited_home_active or self._probe_active or self._two_stage_active:
            raise gcmd.error('XL TWO STAGE: another probe/homing is active')
        if not self.require_park_tare:
            raise gcmd.error('XL TWO STAGE: off-bed tare required')
        parked = self._park_tare
        if parked is None:
            raise gcmd.error('XL TWO STAGE: XL_Z_PARK_TARE required first')
        if self.reactor.monotonic() - parked[2] > self.park_max_age_s:
            raise gcmd.error('XL TWO STAGE: parked tare expired')
        if self._z_homing_positive_dir is not False or self._z_retract > 0.:
            raise gcmd.error('XL TWO STAGE: Z direction/retract invalid')
        toolhead = self.printer.lookup_object('toolhead')
        status = toolhead.get_status(self.reactor.monotonic())
        if not all(a in status.get('homed_axes', '') for a in ('x', 'y')):
            raise gcmd.error('XL TWO STAGE: home XY first')
        pos = list(toolhead.get_position())
        if not (20. <= pos[0] <= 300. and 20. <= pos[1] <= 280.):
            raise gcmd.error('XL TWO STAGE: place nozzle inside glass test zone')
        self._check_all_z_motors()
        # Reject an already loaded or floating sensor. Do not use a false
        # early trigger to declare Z homed. This is a check, NOT a tare.
        toolhead.wait_moves()
        idle_mv = (self._value() - parked[0] * self.vref) * 1000.
        if idle_mv >= coarse_mv - 30.:
            raise gcmd.error('XL TWO STAGE: PB1 already %+0.0fmV above parked zero '
                             '(coarse threshold %.0fmV); cannot fast-home'
                             % (idle_mv, coarse_mv))
        from . import homing
        self._two_stage_active = True
        try:
            # Stage 1: synthetic Z reference authorizes one long, *MCU*
            # terminated downward move without requiring prior G28 Z.
            self._two_stage_trigger_mv = coarse_mv
            self._park_tare = parked
            pos[2] = travel
            toolhead.set_position(pos, homing_axes='z')
            target = list(pos)
            target[2] = 0.
            gcmd.respond_info('XL Z COARSE: travel <= %.1fmm, speed %.2fmm/s, '
                              'trigger +%.0fmV (MCU)' % (travel, coarse_speed, coarse_mv))
            coarse = homing.HomingMove(self.printer,
                                      [(self, 'malevich_xl_z_coarse')])
            coarse.homing_move(target, coarse_speed, probe_pos=True,
                               triggered=True, check_triggered=True)
            coarse_halt = list(toolhead.get_position())
            gcmd.respond_info('XL Z COARSE HIT: moved %.3fmm; retracting %.2fmm'
                              % (travel - coarse_halt[2], retract))

            # Stage 2: discard the synthetic coarse coordinate, but not the
            # actual stepper positions. Retract physically, then adopt a
            # temporary frame where final Z probe has fine_travel available.
            coarse_halt[2] = 0.
            toolhead.set_position(coarse_halt, homing_axes='z')
            up = list(coarse_halt)
            up[2] = retract
            toolhead.manual_move(up, min(1.0, self.max_probe_speed))
            toolhead.wait_moves()
            up[2] = fine_travel
            toolhead.set_position(up, homing_axes='z')
            self._two_stage_trigger_mv = self.threshold_mv
            self._park_tare = parked
            target = list(up)
            target[2] = 0.
            gcmd.respond_info('XL Z FINE: speed %.3fmm/s, trigger +%.0fmV '
                              '(MCU), travel <= %.1fmm'
                              % (fine_speed, self.threshold_mv, fine_travel))
            fine = homing.HomingMove(self.printer,
                                    [(self, 'malevich_xl_z_fine')])
            fine.homing_move(target, fine_speed, probe_pos=True,
                             triggered=True, check_triggered=True)
            at_contact = list(toolhead.get_position())
            at_contact[2] = 0.
            toolhead.set_position(at_contact, homing_axes='z')
            clear = list(at_contact)
            clear[2] = self.limited_home_retract_mm
            toolhead.manual_move(clear, 1.0)
            toolhead.wait_moves()
            gcmd.respond_info('XL Z TWO STAGE HOME: COARSE HIT + FINE HIT; '
                              'Z=0 at fine contact, released to Z=%.2f'
                              % self.limited_home_retract_mm)
        except Exception:
            toolhead.get_kinematics().clear_homing_state('z')
            raise
        finally:
            self._two_stage_active = False
            self._two_stage_trigger_mv = None
            self._park_tare = None  # no orphaned armed tare after home

'''
    s = once(s,
        '    def _take_park_baseline(self):\n',
        new_method + '    def _take_park_baseline(self):\n',
        'add two-stage command')
    s = MARK + '\n' + s
    tree = ast.parse(s)
    c = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'MalevichXLZProbe')
    names = {m.name for m in c.body if isinstance(m, ast.FunctionDef)}
    for name in ('cmd_home_two_stage', '_setup_trigger', '_on_homing_move_begin',
                 'home_start', 'cmd_home_limited', 'run_probe'):
        if name not in names:
            raise ValueError('Missing method: ' + name)
    return s


def patch_macro(s):
    # Only modify the existing named G28 macro, never append duplicate macros.
    blocks = list(re.finditer(r'(?mi)^\[gcode_macro\s+G28\][ \t]*$', s))
    if len(blocks) != 1:
        raise ValueError('Expected one [gcode_macro G28]; found %d' % len(blocks))
    start = blocks[0].end()
    m = re.search(r'(?m)^\[[^\n]+\][ \t]*$', s[start:])
    end = start + m.start() if m else len(s)
    body = s[start:end]
    if 'XL_Z_HOME_TWO_STAGE' in body:
        return s
    matches = re.findall(r'(?m)^([ \t]*)XL_Z_HOME_LIMITED[ \t]+TRAVEL=[^\n]*$', body)
    if len(matches) != 1:
        raise ValueError('Expected one XL_Z_HOME_LIMITED call inside G28')
    body = re.sub(r'(?m)^([ \t]*)XL_Z_HOME_LIMITED[ \t]+TRAVEL=[^\n]*$',
                  r'\1XL_Z_HOME_TWO_STAGE TRAVEL=618 COARSE_SPEED=3 '
                  'COARSE_MV=200 FINE_SPEED=0.15 RETRACT=2 FINE_TRAVEL=4 CONFIRM=1',
                  body, count=1)
    # Most bed_mesh installs hook a Z transform, so clear any loaded mesh
    # *before* G28 moves XY while Z is unhomed.
    if not re.search(r'(?m)^[ \t]*BED_MESH_CLEAR[ \t]*$', body):
        gm = re.search(r'(?m)^[ \t]*gcode:[ \t]*$', body)
        if not gm:
            raise ValueError('Missing gcode: in G28 macro')
        body = body[:gm.end()] + '\n    BED_MESH_CLEAR' + body[gm.end():]
    return s[:start] + body + s[end:]


def main():
    dest_mod = Path(sys.argv[1]) if len(sys.argv) >= 2 else MOD
    dest_mac = Path(sys.argv[2]) if len(sys.argv) >= 3 else MAC
    if not dest_mod.is_file() or not dest_mac.is_file():
        raise SystemExit('Missing module or G28 macros file. No changes made.')
    inputs = [(dest_mod, dest_mod.read_text(encoding='utf-8')),
              (dest_mac, dest_mac.read_text(encoding='utf-8'))]
    try:
        out_mod = patch_module(inputs[0][1])
        out_mac = patch_macro(inputs[1][1])
        if 'XL_Z_HOME_TWO_STAGE' not in out_mac:
            raise ValueError('G28 was not updated')
        ast.parse(out_mod)
    except (ValueError, SyntaxError) as e:
        raise SystemExit('ABORT: %s. No changes made.' % e)
    pending = [(p, old, new) for (p, old), new
               in zip(inputs, [out_mod, out_mac]) if old != new]
    if not pending:
        print('Already installed: no changes')
        return
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    backups = []
    try:
        for path, old, _ in pending:
            b = path.with_name(path.name + '.bak-two-stage-' + stamp)
            shutil.copy2(path, b)
            backups.append((path, b))
        for path, _, new in pending:
            path.write_text(new, encoding='utf-8')
            print('Updated:', path)
    except Exception:
        for path, backup in backups:
            shutil.copy2(backup, path)
        raise
    for _, b in backups:
        print('Backup:', b)
    print('Installed. Next: RESTART; G28. Uses full Z travel, MCU fast threshold '
          '+200mV, 2mm retract, MCU slow threshold +1493mV.')

if __name__ == '__main__':
    main()
