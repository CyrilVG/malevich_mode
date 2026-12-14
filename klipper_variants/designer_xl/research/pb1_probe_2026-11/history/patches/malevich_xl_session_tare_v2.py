#!/usr/bin/env python3
"""Malevich XL session tare v2: off-bed tare BEFORE first Klipper probe point.
Also installs v1 session-tare logic if absent. No Klipper core/MCU changes.
"""
import ast
from pathlib import Path
from datetime import datetime
import shutil
import sys

MOD = Path('/home/pi/klipper/klippy/extras/malevich_xl_z_probe.py')
MARKER = '# XL_SESSION_TARE_200MV_V1'
MARKER_V2 = '# XL_SESSION_PARK_BEFORE_FIRST_POINT_V2'

def replace_one(text, old, new, what):
    n = text.count(old)
    if n != 1:
        raise ValueError(f'{what}: expected 1 match, found {n}; no changes applied')
    return text.replace(old, new, 1)


def upgrade_to_v1(text):
    if MARKER in text:
        print('Already patched (no changes)')
        return text
    text = replace_one(text,
        '        self._park_tare = None  # (baseline fraction, noise mV, host monotonic)\n',
        '        self._park_tare = None  # (baseline fraction, noise mV, host monotonic)\n'
        '        self.park_recheck_mv = config.getfloat(\'park_recheck_mv\', 200., minval=10., maxval=500.)\n'
        '        self._probe_session_park = None  # session baseline: valid for full multi-point run\n',
        'new config/state')

    text = replace_one(text,
        '            if self.reactor.monotonic() - parked[2] > self.park_max_age_s:\n'
        "                raise self.printer.command_error('XL Z: off-bed baseline expired')\n",
        '            # A session keeps its original off-bed zero for the whole multi-point\n'
        '            # measurement; the 300s limit still applies to manual/limited G28.\n'
        '            if (self.reactor.monotonic() - parked[2] > self.park_max_age_s\n'
        '                and not (self._probe_active and self._probe_session_park is not None)):\n'
        "                raise self.printer.command_error('XL Z: off-bed baseline expired')\n",
        'multi-point baseline expiry')

    text = replace_one(text,
        '    def _begin_probe_session(self, gcmd):\n'
        '        self._probe_homing.clear_trigger_positions()\n'
        '        return self\n',
        '    def _begin_probe_session(self, gcmd):\n'
        '        self._probe_homing.clear_trigger_positions()\n'
        '        self._probe_session_park = None\n'
        '        if self.require_park_tare and self.auto_park_probe:\n'
        '            # Called once by Klipper SampleAveragingHelper for an entire\n'
        '            # BED_MESH, Z_TILT, PROBE_ACCURACY or single PROBE session.\n'
        '            self._auto_park_probe_tare()\n'
        '            self._probe_session_park = self._park_tare\n'
        '        return self\n',
        'begin probe session')

    prior = '''    def run_probe(self, gcmd):
        if self.require_park_tare and self.auto_park_probe:
            self._auto_park_probe_tare()
        # Only the standard probe session may set this flag. Do not touch
'''
    updated = '''    def _check_probe_session_idle(self):
        # No Z movement here. Inspect unloaded PB1 at the *current* XY after
        # Klipper has already retracted and moved to the next probe point.
        # Measuring on the glass MUST NOT redefine the zero: only the
        # off-glass parked procedure may do that.
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        self.reactor.pause(self.reactor.monotonic() + 0.30)
        try:
            frac, noise, last_time = calculate_baseline(
                self.samples, sample_window_s=0.20,
                min_samples=max(12, self.rate_hz // 8),
                max_noise_fraction=self.park_max_noise_mv / 1000. / self.vref)
        except ValueError as exc:
            raise self.printer.command_error(
                'XL PROBE: pre-contact PB1 reading rejected: %s' % exc)
        now_pt = self._mcu.estimated_print_time(self.reactor.monotonic())
        if not (now_pt - 0.50 <= last_time <= now_pt + 0.05):
            raise self.printer.command_error(
                'XL PROBE: pre-contact PB1 readings are stale')
        parked = self._probe_session_park
        if parked is None:
            raise self.printer.command_error('XL PROBE: session baseline missing')
        delta_mv = (frac - parked[0]) * self.vref * 1000.
        if delta_mv > self.park_recheck_mv:
            # Large positive shift: take a real off-bed tare, after which
            # the new value becomes the session baseline. The existing
            # persisted-reference check (500mV) still applies.
            self.gcode.respond_info(
                'XL PROBE: unloaded PB1 at XY %+0.1f mV above session tare '
                '(limit +%.0f mV); re-parking to re-tare'
                % (delta_mv, self.park_recheck_mv))
            self._auto_park_probe_tare()
            self._probe_session_park = self._park_tare
            if self._probe_session_park is None:
                raise self.printer.command_error(
                    'XL PROBE: re-tare returned no baseline')

    def run_probe(self, gcmd):
        if self.require_park_tare and self.auto_park_probe:
            self._check_probe_session_idle()
            # _setup_trigger consumes a parked tare as one-shot for each
            # MCU trsync homing move. Copy the same session zero back before
            # *each* move; do NOT re-tare it unless +200mV was exceeded.
            self._park_tare = self._probe_session_park
        # Only the standard probe session may set this flag. Do not touch
'''
    text = replace_one(text, prior, updated, 'pre-contact check / run_probe')
    text = replace_one(text,
        '    def end_probe_session(self):\n'
        '        self._probe_active = False\n'
        '        self._probe_speed = None\n'
        '        self._probe_homing.clear_trigger_positions()\n',
        '    def end_probe_session(self):\n'
        '        self._probe_active = False\n'
        '        self._probe_speed = None\n'
        '        if self.require_park_tare and self.auto_park_probe:\n'
        '            self._park_tare = None\n'
        '        self._probe_session_park = None\n'
        '        self._probe_homing.clear_trigger_positions()\n',
        'end probe session')
    return MARKER + '\n' + text



def patch_v2(text):
    if MARKER_V2 in text:
        return text
    if MARKER not in text:
        text = upgrade_to_v1(text)

    # Klipper's ProbePointsHelper invokes start_probe_session() BEFORE
    # moving to the first point, so the startup tare belongs there.
    # Unlike a reactive (+200mV) re-tare, it must not return to the
    # previous XY: the caller will travel from park directly to point 1.
    text = replace_one(text,
        '    def _auto_park_probe_tare(self):\n',
        '    def _auto_park_probe_tare(self, return_to_origin=True):\n',
        'optional return-to-origin flag')
    text = replace_one(text,
        '        back = list(toolhead.get_position())\n'
        '        back[0], back[1] = p[0], p[1]\n'
        '        toolhead.manual_move(back, 40.)\n'
        '        toolhead.wait_moves()\n',
        '        if return_to_origin:\n'
        '            back = list(toolhead.get_position())\n'
        '            back[0], back[1] = p[0], p[1]\n'
        '            toolhead.manual_move(back, 40.)\n'
        '            toolhead.wait_moves()\n',
        'skip unnecessary return trip after initial tare')
    text = replace_one(text,
        '            # Called once by Klipper SampleAveragingHelper for an entire\n'
        '            # BED_MESH, Z_TILT, PROBE_ACCURACY or single PROBE session.\n'
        '            self._auto_park_probe_tare()\n'
        '            self._probe_session_park = self._park_tare\n',
        '            # Called once at session start, BEFORE Klipper sends XY\n'
        '            # to point 1. Stay at park; caller will move to point 1.\n'
        '            self.gcode.respond_info(\n'
        "                'XL PROBE SESSION: initial tare before first XY point')\n"
        '            self._auto_park_probe_tare(return_to_origin=False)\n'
        '            self._probe_session_park = self._park_tare\n',
        'initial tare at session start')

    # Defensive AST tests: the only no-return call is the session-start tare.
    tree = ast.parse(text)
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef)
               and n.name == 'MalevichXLZProbe')
    methods = {n.name: n for n in cls.body if isinstance(n, ast.FunctionDef)}
    for name in ('_begin_probe_session', 'run_probe', '_check_probe_session_idle',
                 '_auto_park_probe_tare', 'end_probe_session'):
        if name not in methods:
            raise ValueError('Missing expected method: ' + name)
    begin_src = ast.get_source_segment(text, methods['_begin_probe_session'])
    run_src = ast.get_source_segment(text, methods['run_probe'])
    if 'return_to_origin=False' not in begin_src:
        raise ValueError('Session hook not installed')
    if 'self._auto_park_probe_tare()' in run_src:
        raise ValueError('Old per-contact tare is still active')
    if '_check_probe_session_idle()' not in run_src:
        raise ValueError('Missing per-contact +200mV check')
    return MARKER_V2 + '\n' + text


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else MOD
    if not path.is_file() or path.is_symlink():
        raise SystemExit('Module not found or symlink: %s' % path)
    original = path.read_text(encoding='utf-8')
    try:
        updated = patch_v2(original)
        ast.parse(updated)
    except (ValueError, SyntaxError) as err:
        raise SystemExit('ABORTED (module unchanged): %s' % err)
    if updated == original:
        print('Already patched (v2), no changes')
        return
    backup = path.with_name(path.name + '.bak-session-v2-' +
                            datetime.now().strftime('%Y%m%d-%H%M%S'))
    shutil.copy2(path, backup)
    path.write_text(updated, encoding='utf-8')
    print('Updated:', path)
    print('Backup:', backup)
    print('Next: Fluidd RESTART. Initial tare BEFORE first XY point;')
    print('re-tare from a point only if PB1 > session baseline +200mV.')


if __name__ == '__main__':
    main()
