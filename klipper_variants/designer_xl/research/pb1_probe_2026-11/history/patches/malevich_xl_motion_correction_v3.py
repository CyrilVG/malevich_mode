#!/usr/bin/env python3
"""Malevich XL hotfix 2026-11-16: restore safe XY for PROBE and make G28
retract Z before XY home/tare, without leaving Z falsely marked as homed.

Targets v0.4.0 + session tare v2 + two-stage G28 + dual-stage probe v1.
Edits module and [gcode_macro G28] only, backups and preflight validations.
No Klipper core / STM32 firmware changes.
"""
import ast
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from datetime import datetime

MODULE = Path('/home/pi/klipper/klippy/extras/malevich_xl_z_probe.py')
MACROS = Path('/home/pi/printer_data/config/macros.cfg')
MARK = '# XL_PREHOME_CLEAR_AND_PROBE_XY_FIX_V3'
BASE_MARKS = (
    '# XL_SESSION_TARE_200MV_V1',
    '# XL_SESSION_PARK_BEFORE_FIRST_POINT_V2',
    '# XL_TWO_STAGE_Z_HOME_V1',
    '# XL_DUAL_STAGE_STANDARD_PROBE_V1',
)


def swap1(s, a, b, what):
    n = s.count(a)
    if n != 1:
        raise ValueError(f'{what}: expected exactly one anchor, found {n}')
    return s.replace(a,b,1)


def class_method_span(s, name):
    tree = ast.parse(s)
    classes = [x for x in tree.body if isinstance(x, ast.ClassDef)
               and x.name == 'MalevichXLZProbe']
    if len(classes) != 1:
        raise ValueError('Missing MalevichXLZProbe')
    meth = [x for x in classes[0].body if isinstance(x, ast.FunctionDef)
            and x.name == name]
    if len(meth)!=1:
        raise ValueError('Expected exactly one method ' + name)
    return meth[0]


def replace_method(s, name, replacement):
    n=class_method_span(s,name)
    lines=s.splitlines(keepends=True)
    return ''.join(lines[:n.lineno-1]) + replacement + ''.join(lines[n.end_lineno:])


PREHOME_METHOD = '''    def cmd_prehome_clear(self, gcmd):
        """Lower bed (+Z) before G28 XY motion, even when Z is not homed.

        A temporary Z reference exists ONLY for the physical clearance move;
        the Z homed state is unconditionally cleared before G28 proceeds.
        No movement is issued towards the nozzle in this method.
        """
        distance = gcmd.get_float('DISTANCE', 3.0, above=0., maxval=10.)
        speed = gcmd.get_float('SPEED', 2.0, above=0., maxval=5.)
        if self._two_stage_active or self._limited_home_active or self._probe_active:
            raise gcmd.error('XL PREHOME: Z probe/home already active')
        th = self.printer.lookup_object('toolhead')
        th.wait_moves()
        pos = list(th.get_position())
        homed = th.get_status(self.reactor.monotonic()).get('homed_axes', '')
        if 'z' in homed:
            if pos[2] + distance > self._z_max + 0.00001:
                raise gcmd.error('XL PREHOME: Z already too close to position_max')
            start_z = pos[2]
        else:
            # Unhomed Z: temporarily map the present physical position to
            # Z=0, allowing ONLY a positive (+Z, bed lowering) clearance.
            # This does not home the axis: clear_homing_state() below is
            # unconditional, including if movement fails.
            pos[2] = 0.0
            th.set_position(pos, homing_axes='z')
            start_z = 0.0
        try:
            target = list(th.get_position())
            target[2] = start_z + distance
            th.manual_move(target, speed)
            th.wait_moves()
            gcmd.respond_info('XL PREHOME: bed lowered %.2f mm before XY homing/tare'
                              % distance)
        finally:
            th.get_kinematics().clear_homing_state('z')
            # Keep gcode move state synchronized with the temporary toolhead
            # frame; G28 will establish the real Z origin later.
            self.printer.lookup_object('gcode_move').reset_last_position()

'''


GUARD_METHODS = '''    def _assert_standard_probe_xy(self, stage):
        # The verified XL glass test area. In particular X=-10 is NOT glass.
        p = self.printer.lookup_object('toolhead').get_position()
        if not (19.95 <= p[0] <= 300.05 and 19.95 <= p[1] <= 280.05):
            raise self.printer.command_error(
                'XL PROBE BLOCKED: %s at X%.3f Y%.3f outside glass; no Z motion'
                % (stage, p[0], p[1]))

    def _descend_bounded(self, gcmd, distance, stage):
        # Klipper's DescendToEndstopHelper normally aims at the global Z-min.
        # Temporarily reduce target to a local bounded descent. The low-level
        # MCU trigger_analog -> trsync stop remains entirely native.
        self._assert_standard_probe_xy(stage)
        th = self.printer.lookup_object('toolhead')
        z_start = th.get_position()[2]
        descender = self._probe_homing
        original_zmin = descender.z_min_position
        descender.z_min_position = max(original_zmin, z_start - distance)
        try:
            if descender.z_min_position >= z_start - 0.001:
                raise self.printer.command_error(
                    'XL PROBE: no valid Z descent for %s from %.4f'
                    % (stage, z_start))
            self.gcode.respond_info(
                'XL PROBE %s: X/Y on glass; Z %.3f -> %.3f max (%.2f mm)'
                % (stage, z_start, descender.z_min_position,
                   z_start-descender.z_min_position))
            descender.descend_until_trigger(gcmd)
        finally:
            descender.z_min_position = original_zmin

'''


NEW_RUN = '''    def run_probe(self, gcmd):
        # Session start is before XY movement for BED_MESH/Z_TILT, but a
        # standalone PROBE has no subsequent XY movement. Therefore _begin_
        # probe_session MUST return to caller XY for standalone commands.
        self._assert_standard_probe_xy('run_probe entry')
        if self.require_park_tare and self.auto_park_probe:
            self._check_probe_session_idle()
            # A re-tare can move XY; always verify before Z descent.
            self._assert_standard_probe_xy('after re-tare')
        params = self._probe_params.get_probe_params(gcmd)
        fine_speed = params['probe_speed']
        if fine_speed > self.max_probe_speed:
            raise self.printer.command_error(
                'XL PROBE: fine speed %.3f exceeds %.3f mm/s'
                % (fine_speed, self.max_probe_speed))
        parked = self._probe_session_park
        if self.probe_two_stage and parked is None:
            raise self.printer.command_error('XL PROBE: no session parked zero')
        self._probe_active = True
        try:
            if self.probe_two_stage:
                th = self.printer.lookup_object('toolhead')
                th.wait_moves()
                delta = (self._value() - parked[0]*self.vref) * 1000.
                coarse_mv = max(self.probe_coarse_threshold_mv,
                                delta + self.probe_coarse_threshold_mv)
                if (not math.isfinite(coarse_mv)
                    or coarse_mv >= self.threshold_mv - 400.):
                    raise self.printer.command_error(
                        'XL PROBE: coarse threshold +%.1fmV too close to fine +%.1fmV'
                        % (coarse_mv, self.threshold_mv))
                self._probe_coarse_effective_mv = coarse_mv
                coarse_params = dict(gcmd.get_command_parameters())
                coarse_params['PROBE_SPEED'] = str(self.probe_coarse_speed)
                coarse_gcmd = self.gcode.create_gcode_command(
                    gcmd.get_command(), gcmd.get_commandline(), coarse_params)
                self._probe_coarse_phase = True
                self._probe_speed = self.probe_coarse_speed
                self._park_tare = parked
                self._descend_bounded(coarse_gcmd,
                                      self.probe_coarse_travel_mm, 'COARSE')
                # Discard the coarse point: do not let Klipper average it.
                self._probe_homing.clear_trigger_positions()
                self._probe_coarse_phase = False
                p = list(th.get_position())
                p[2] += self.probe_coarse_retract_mm
                th.manual_move(p, params['lift_speed'])
                th.wait_moves()
                self._park_tare = parked
                self._probe_speed = fine_speed
                self._descend_bounded(gcmd, self.probe_fine_travel_mm, 'FINE')
            else:
                if parked is not None:
                    self._park_tare = parked
                self._probe_speed = fine_speed
                self._descend_bounded(gcmd, self.probe_coarse_travel_mm,
                                      'SINGLE')
        except Exception:
            self._probe_homing.clear_trigger_positions()
            raise
        finally:
            self._probe_coarse_phase = False
            self._probe_coarse_effective_mv = None
            self._probe_active = False
            self._probe_speed = None

'''


def patch_module(s):
    if MARK in s:
        return s
    for mark in BASE_MARKS:
        if mark not in s:
            raise ValueError('Missing previous patch: ' + mark)
    for n in ('run_probe','_begin_probe_session','cmd_home_two_stage','_check_probe_session_idle'):
        class_method_span(s,n)
    s=swap1(s,
        "        self.gcode.register_command('XL_Z_HOME_TWO_STAGE', self.cmd_home_two_stage,\n"
        "                                    desc='Fast +200mV MCU stop, retract, slow force-calibrated Z home')\n",
        "        self.gcode.register_command('XL_Z_HOME_TWO_STAGE', self.cmd_home_two_stage,\n"
        "                                    desc='Fast +200mV MCU stop, retract, slow force-calibrated Z home')\n"
        "        self.gcode.register_command('XL_Z_PREHOME_CLEAR', self.cmd_prehome_clear,\n"
        "                                    desc='Lower XL bed before G28 even if Z unhomed')\n",
        'prehome command registration')
    s=swap1(s,
        "        self.probe_coarse_retract_mm = config.getfloat(\n"
        "            'probe_coarse_retract_mm', 2.0, above=0., maxval=5.0)\n",
        "        self.probe_coarse_retract_mm = config.getfloat(\n"
        "            'probe_coarse_retract_mm', 2.0, above=0., maxval=5.0)\n"
        "        self.probe_coarse_travel_mm = config.getfloat(\n"
        "            'probe_coarse_travel_mm', 5.0, above=0., maxval=10.)\n"
        "        self.probe_fine_travel_mm = config.getfloat(\n"
        "            'probe_fine_travel_mm', 4.0, above=0., maxval=10.)\n",
        'local probe descent limits')
    s=swap1(s,
        '            self._auto_park_probe_tare(return_to_origin=False)\n'
        '            self._probe_session_park = self._park_tare\n',
        "            cmd_name = gcmd.get_command()\n"
        "            points_command = cmd_name in ('BED_MESH_CALIBRATE',\n"
        "                                          'Z_TILT_ADJUST')\n"
        "            self.gcode.respond_info('XL PROBE SESSION: %s, restore XY=%s'\n"
        "                                    % (cmd_name, not points_command))\n"
        "            self._auto_park_probe_tare(return_to_origin=not points_command)\n"
        '            self._probe_session_park = self._park_tare\n',
        'single PROBE XY restoration')
    s=swap1(s,
        '    def _check_probe_session_idle(self):\n',
        GUARD_METHODS + '    def _check_probe_session_idle(self):\n',
        'probe glass guard')
    s=swap1(s,
        '    def _take_park_baseline(self):\n',
        PREHOME_METHOD+'    def _take_park_baseline(self):\n',
        'prehome function')
    s=replace_method(s, 'run_probe', NEW_RUN)
    s=MARK+'\n'+s
    ast.parse(s)
    return s


def patch_macro(s):
    if MARK in s:
        return s
    heads=list(re.finditer(r'(?mi)^\[gcode_macro\s+G28\][ \t]*(?:#.*)?$',s))
    if len(heads)!=1:
        raise ValueError('Expected exactly one [gcode_macro G28]')
    a=heads[0].end()
    tail=re.search(r'(?m)^\[[^\n]+\][ \t]*(?:#.*)?$',s[a:])
    b=a+tail.start() if tail else len(s)
    section=s[a:b]
    if 'XL_Z_HOME_TWO_STAGE' not in section:
        raise ValueError('G28 is not using two-stage Z homing')
    if 'XL_Z_PREHOME_CLEAR' in section:
        return s
    # The command is immediately AFTER BED_MESH_CLEAR, and BEFORE any
    # homing XY moves. Only run when Z was requested (G28 or G28 Z).
    rg=r'(?m)^(?P<indent>[ \t]*)BED_MESH_CLEAR[ \t]*(?:#.*)?$'
    m=list(re.finditer(rg,section))
    if len(m)!=1:
        raise ValueError('G28 requires one BED_MESH_CLEAR before homing')
    indent=m[0].group('indent')
    conditional=("\n"+indent+"{% if params.Z is defined or (params.X is not defined and params.Y is not defined) %}"
       "\n"+indent+"  XL_Z_PREHOME_CLEAR DISTANCE=3 SPEED=2"
       "\n"+indent+"{% endif %}")
    section=section[:m[0].end()]+conditional+section[m[0].end():]
    return s[:a]+section+s[b:]


def write_atomic(path, new):
    mode=path.stat().st_mode&0o777
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', delete=False,
                                     dir=path.parent,prefix='.xl-motion-') as fp:
        tmp=Path(fp.name)
        fp.write(new)
        fp.flush()
        os.fsync(fp.fileno())
    try:
        os.chmod(tmp,mode)
        os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()


def main():
    mod=Path(sys.argv[1]) if len(sys.argv)>1 else MODULE
    mac=Path(sys.argv[2]) if len(sys.argv)>2 else MACROS
    for path in (mod,mac):
        if not path.is_file() or path.is_symlink():
            raise SystemExit(f'Missing/symlink: {path}')
    orig_mod=mod.read_text(encoding='utf-8')
    orig_mac=mac.read_text(encoding='utf-8')
    try:
        result_mod=patch_module(orig_mod)
        result_mac=patch_macro(orig_mac)
        ast.parse(result_mod)
        if ('XL_Z_PREHOME_CLEAR' not in result_mac
            or 'return_to_origin=not points_command' not in result_mod):
            raise ValueError('Final consistency check failed')
    except (ValueError, SyntaxError) as e:
        raise SystemExit(f'NO CHANGES: {e}')
    if result_mod==orig_mod and result_mac==orig_mac:
        print('Already installed; no changes')
        return
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    changes=[(mod,orig_mod,result_mod),(mac,orig_mac,result_mac)]
    changes=[entry for entry in changes if entry[1]!=entry[2]]
    backups=[]
    try:
        for path,_,_ in changes:
            back=path.with_name(path.name+'.bak-motion-v3-'+stamp)
            shutil.copy2(path,back)
            backups.append((path,back))
        for path,_,new in changes:
            write_atomic(path,new)
            print('UPDATED',path)
    except Exception:
        for path,back in backups:shutil.copy2(back,path)
        raise
    for _,back in backups:print('BACKUP',back)
    print('G28 full: clear mesh -> physically lower bed by +3mm -> XY home -> park tare -> two-stage Z.')
    print('Standalone PROBE: park tare -> RETURN to original XY -> bounded coarse/fine Z moves.')
    print('Z_TILT / BED_MESH: park tare once before first point; bounded MCU probe stages.')
    print('Next: FIRMWARE_RESTART; verify first G28, then single PROBE.')

if __name__=='__main__':main()
