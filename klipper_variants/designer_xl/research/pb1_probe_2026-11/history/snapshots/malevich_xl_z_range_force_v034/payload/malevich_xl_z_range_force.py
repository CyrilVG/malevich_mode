# Diagnostic-only Z range check and ten-point manual force/ADC survey.
# PICASO Designer XL / Malevich. Compatible with MCU probe v0.3.3.
# Does not modify trigger_analog settings, probe tare, or G28.
# SPDX-License-Identifier: GPL-3.0-or-later
import csv
import math
import statistics
from datetime import datetime
from pathlib import Path


def linear_targets(start, stop, points=10):
    if not all(math.isfinite(float(v)) for v in (start, stop)):
        raise ValueError('non-finite voltage')
    if points != 10 or start >= stop:
        raise ValueError('need 10 increasing targets')
    return [start + (stop - start) * i / (points - 1) for i in range(points)]


def percentile(vals, fraction):
    pos = (len(vals) - 1) * fraction
    lower = int(pos)
    upper = min(lower + 1, len(vals) - 1)
    return vals[lower] + (vals[upper] - vals[lower]) * (pos - lower)


def recent_adc(probe, reactor, window=0.24, min_samples=25, max_age=0.45):
    """Returns (median V, p05-p95 mV, sample count, timestamp), never stale."""
    data = list(probe.samples)
    if not data:
        raise ValueError('PB1 has no ADC samples')
    now = probe._mcu.estimated_print_time(reactor.monotonic())
    last_time = data[-1][0]
    if not math.isfinite(last_time) or now - last_time > max_age or last_time > now + 0.1:
        raise ValueError('stale PB1 ADC data')
    values = sorted(v * probe.vref for t, v in data if last_time - window <= t <= last_time)
    if len(values) < min_samples:
        raise ValueError('only %d/%d PB1 ADC readings' % (len(values), min_samples))
    return (statistics.median(values),
            (percentile(values, 0.95)-percentile(values, 0.05))*1000.,
            len(values), last_time)


class MalevichXLZRangeForce:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.reactor = self.printer.get_reactor()
        self.noise_limit_mv = config.getfloat('noise_limit_mv', 50., minval=5., maxval=100.)
        self.max_record_error_mv = config.getfloat('target_tolerance_mv', 75., minval=15., maxval=200.)
        self.log_dir = Path(config.get('log_dir', '/home/pi/printer_data/logs/xl_force_grid'))
        self.zero = None
        self.targets = []
        self.records = []
        self.started_at = None
        # Never look up toolhead or probe during config load (Klipper init order).
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.gcode.register_command('XL_Z_RANGE_CHECK', self.cmd_range_check,
                                    desc='Preview up/down Z extents without motion')
        self.gcode.register_command('XL_Z_BIDIR_PULSE', self.cmd_bidir_pulse,
                                    desc='Small supervised Z+ then Z- pulse in parked XY')
        self.gcode.register_command('XL_FORCE_GRID_START', self.cmd_grid_start,
                                    desc='Start ten-point manual scale vs PB1 calibration')
        self.gcode.register_command('XL_FORCE_GRID_STATUS', self.cmd_grid_status,
                                    desc='Show next voltage target and live PB1')
        self.gcode.register_command('XL_FORCE_GRID_RECORD', self.cmd_grid_record,
                                    desc='Record steady ADC point with scale grams')
        self.gcode.register_command('XL_FORCE_GRID_TABLE', self.cmd_grid_table,
                                    desc='Show saved 10-point force/voltage table')
        self.gcode.register_command('XL_FORCE_GRID_RESET', self.cmd_grid_reset,
                                    desc='Discard force grid data (no movements)')

    def _ready(self):
        self.probe = self.printer.lookup_object('malevich_xl_z_probe')
        self.toolhead = self.printer.lookup_object('toolhead')

    def _get_objects(self, gcmd):
        if not hasattr(self, 'probe'):
            raise gcmd.error('XL diagnostic: Klipper not ready')
        return self.probe, self.toolhead

    def _adc(self, gcmd):
        probe, toolhead = self._get_objects(gcmd)
        toolhead.wait_moves()
        try:
            v, noise, count, time = recent_adc(probe, self.reactor)
        except ValueError as e:
            raise gcmd.error('XL FORCE: %s' % e)
        return v, noise

    def cmd_range_check(self, gcmd):
        probe, toolhead = self._get_objects(gcmd)
        # Physical extents are user estimates, NOT read from sensors.
        down_est = gcmd.get_float('PHYSICAL_DOWN', 650., minval=1., maxval=1000.)
        up_est = gcmd.get_float('PHYSICAL_UP', 15., minval=0., maxval=100.)
        pmin, pmax, pend = probe._z_min, probe._z_max, probe._z_endstop
        search = 1.5 * (pmax - pend)
        gcmd.respond_info(
            'XL Z EXTENTS: configured %.1f..%.1f mm, home zero %.1f mm; '
            'software from zero UP %.1f mm (Z-), DOWN %.1f mm (Z+). NO MOVEMENT.'
            % (pmin, pmax, pend, max(0., pend-pmin), max(0., pmax-pend)))
        gcmd.respond_info(
            'XL Z USER ESTIMATES (not measured): UP %.1f mm, DOWN %.1f mm; '
            'software leaves UP %.1f mm, DOWN %.1f mm unaddressed.'
            % (up_est, down_est, up_est-max(0.,pend-pmin),
               down_est-max(0.,pmax-pend)))
        gcmd.respond_info(
            'XL Z G28: theoretical MAX search %.1f mm (1.5x). '
            'allow_homing=%s, software max_search=%.1f mm / %.2f mm/s; '
            'no physical limit switches, NEVER infer safe stroke from this report.'
            % (search, probe.allow_homing, probe.max_test_travel_mm,
               probe.max_test_speed))

    def cmd_bidir_pulse(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('Use XL_Z_BIDIR_PULSE CONFIRM=1 DOWN=2 UP=2 '
                             'only at X<0 with verified free space for both directions')
        probe, toolhead = self._get_objects(gcmd)
        down = gcmd.get_float('DOWN', 2., minval=0.1, maxval=5.)
        up = gcmd.get_float('UP', 2., minval=0.1, maxval=5.)
        speed = gcmd.get_float('SPEED', 1., minval=0.1, maxval=2.)
        # This is NOT a range-end discovery. There is no Z hard-stop signal.
        toolhead.wait_moves()
        status = toolhead.get_status(self.reactor.monotonic())
        axes = status.get('homed_axes', '')
        if 'x' not in axes or 'y' not in axes or 'z' in axes:
            raise gcmd.error('XL Z pulse requires homed XY and UNHOMED Z')
        xy = toolhead.get_position()
        if xy[0] > probe.park_x_max + 1e-6:
            raise gcmd.error('Move nozzle OFF GLASS (X<=%.1f) before Z pulse'
                             % probe.park_x_max)
        v, noise = self._adc(gcmd)
        if noise > self.noise_limit_mv:
            raise gcmd.error('PB1 unstable before pulse: %.1f mV' % noise)
        if v <= probe.raw_min_v + .05 or v >= probe.raw_max_v - .20:
            raise gcmd.error('PB1 close to ADC saturation; pulse refused')
        # Synthetic Z coordinate is confined to this function; always clear it.
        kin = toolhead.get_kinematics()
        pos = list(toolhead.get_position())
        pos[2] = 50.
        gcmd.respond_info('XL Z PULSE: from CURRENT physical position: '
                          'Z+ %.2f (bed DOWN), back; Z- %.2f (bed UP), back. '
                          'Speed %.2f mm/s. NOT full-stroke check.'
                          % (down, up, speed))
        try:
            toolhead.set_position(pos, homing_axes='z')
            for name, dz in [('DOWN', down), ('BACK', 0.),
                             ('UP', -up), ('RETURN', 0.)]:
                dest = list(pos)
                dest[2] = pos[2] + dz
                toolhead.manual_move(dest, speed)
                toolhead.wait_moves()
                gcmd.respond_info('XL Z PULSE: %s OK (commanded Z %.2f)'
                                  % (name, dest[2]))
        finally:
            kin.clear_homing_state('z')
            gcmd.respond_info('XL Z PULSE: synthetic homing CLEARED. '
                              'No G28 Z permissions changed.')

    def cmd_grid_start(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('Use XL_FORCE_GRID_START CONFIRM=1 '
                             'with UNLOADED nozzle and scales positioned safely')
        probe, toolhead = self._get_objects(gcmd)
        v, noise = self._adc(gcmd)
        if noise > self.noise_limit_mv:
            raise gcmd.error('XL FORCE: zero unstable (%.1f mV)' % noise)
        if v < probe.raw_min_v + .05 or v > probe.raw_max_v - .3:
            raise gcmd.error('XL FORCE: zero out of usable ADC range')
        requested_from = gcmd.get_float('FROM', 1.6, minval=0., maxval=3.3)
        requested_to = gcmd.get_float('TO', 3.3, minval=0.1, maxval=3.3)
        if requested_to <= requested_from:
            raise gcmd.error('XL FORCE: TO must exceed FROM')
        # Lower endpoint: can't get positive compression below current unloaded V.
        # Upper endpoint: near 3.3 V ADC is clipped, so never target it.
        usable_high = min(requested_to, probe.raw_max_v - .15,
                          probe.vref - .20, 3.10)
        usable_low = max(requested_from, v)
        if usable_high < usable_low + .20:
            raise gcmd.error('XL FORCE: less than 200 mV usable span; '
                             'reposition/unload sensor')
        self.zero = v
        self.targets = linear_targets(usable_low, usable_high)
        self.records = []
        self.started_at = datetime.now().strftime('%Y%m%d-%H%M%S')
        gcmd.respond_info(
            'XL FORCE GRID: requested %.3f..%.3f V, actually usable '
            '%.3f..%.3f V; 10 manual points. '
            'ADC >%.3f V is not targeted (saturation margin). '
            'No Z movement. Enter grams from EXTERNAL scales.'
            % (requested_from, requested_to, usable_low, usable_high,
               usable_high))
        self.cmd_grid_status(gcmd)

    def cmd_grid_status(self, gcmd):
        v, noise = self._adc(gcmd)
        if not self.targets:
            gcmd.respond_info('XL FORCE GRID: not started; current PB1 %.5f V '
                              '(noise %.1f mV)' % (v, noise))
            return
        index = len(self.records)
        if index == len(self.targets):
            gcmd.respond_info('XL FORCE GRID: 10/10 COMPLETE; '
                              'use XL_FORCE_GRID_TABLE')
            return
        target = self.targets[index]
        gcmd.respond_info('XL FORCE GRID: point %d/10, goal %.4f V, '
                          'currently %.4f V (difference %+.1f mV), '
                          'noise %.1f mV. Hold FORCE on scales, then '
                          'XL_FORCE_GRID_RECORD GRAMS=...'
                          % (index+1, target, v, (v-target)*1000., noise))

    def cmd_grid_record(self, gcmd):
        if not self.targets:
            raise gcmd.error('XL FORCE GRID: run XL_FORCE_GRID_START')
        index = len(self.records)
        if index >= 10:
            raise gcmd.error('XL FORCE GRID: already complete')
        grams = gcmd.get_float('GRAMS', minval=0., maxval=10000.)
        v, noise = self._adc(gcmd)
        target = self.targets[index]
        if noise > self.noise_limit_mv:
            raise gcmd.error('XL FORCE GRID: unstable PB1 %.1f mV' % noise)
        if abs(v-target)*1000. > self.max_record_error_mv:
            raise gcmd.error('XL FORCE GRID: PB1 %.4f V differs from goal %.4f '
                             'by %.1f mV; reapply force and retry'
                             % (v,target,abs(v-target)*1000.))
        if v > self.probe.raw_max_v-.12 or v > self.probe.vref-.15:
            raise gcmd.error('XL FORCE GRID: ADC too close to clipping')
        self.records.append((index+1, target, v, (v-self.zero)*1000., grams,
                             grams * 0.00980665, noise))
        gcmd.respond_info('XL FORCE GRID RECORD %d/10: target=%.4f V '
                          'PB1=%.4f V, delta=%+.1f mV; scale=%.1f g (%.3f N)'
                          % (index+1,target,v,(v-self.zero)*1000.,grams,
                             grams*.00980665))
        if len(self.records)==10:
            self._write_csv(gcmd)
            self.cmd_grid_table(gcmd)
        else:
            # User may release force before preparing the next level.
            self.cmd_grid_status(gcmd)

    def _write_csv(self, gcmd):
        try:
            self.log_dir.mkdir(parents=True,exist_ok=True)
            path = self.log_dir / ('xl_force_grid_%s.csv'%self.started_at)
            with path.open('w',newline='',encoding='utf-8') as f:
                w=csv.writer(f)
                w.writerow(['point','target_v','actual_v','delta_mv',
                            'scale_g','force_n','noise_mv','unloaded_v'])
                for row in self.records:
                    w.writerow(list(row)+[self.zero])
            gcmd.respond_info('XL FORCE GRID SAVED: '+str(path))
        except OSError as e:
            gcmd.respond_info('XL FORCE GRID: CSV save failed: '+str(e))

    def cmd_grid_table(self, gcmd):
        if not self.records:
            gcmd.respond_info('XL FORCE GRID TABLE: no records')
            return
        gcmd.respond_info('XL FORCE TABLE: unloaded %.4f V, %d/10 points'
                          % (self.zero,len(self.records)))
        for num,target,v,delta,g,n,noise in self.records:
            gcmd.respond_info('%02d | target %.3f V | actual %.4f V | '
                              '+%.0f mV | %.1f g | %.3f N | noise %.1f mV'
                              % (num,target,v,delta,g,n,noise))

    def cmd_grid_reset(self,gcmd):
        self.zero=None
        self.targets=[]
        self.records=[]
        self.started_at=None
        gcmd.respond_info('XL FORCE GRID: reset. No movement.')


def load_config(config):
    return MalevichXLZRangeForce(config)
