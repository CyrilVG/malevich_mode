# Malevich Designer XL PB1 strain gauge load/force calibration helper.
# This module is used ONLY for supervised calibration with a digital scale.
# It uses native MCU trigger_analog + trsync to halt all four Z steppers.
# It deliberately does not modify probe baseline / reference or G28 settings.
# SPDX-License-Identifier: GPL-3.0-or-later

import math
import statistics

from .malevich_xl_z_probe import calculate_baseline, ADC_MAX

Z_NAMES = frozenset(('stepper_z', 'stepper_z1', 'stepper_z2', 'stepper_z3'))


def mv_to_counts(mv, vref):
    if not (math.isfinite(mv) and 0. < mv and math.isfinite(vref) and vref > 0.):
        raise ValueError('invalid threshold voltage')
    return max(1, int(round(mv / (1000. * vref) * ADC_MAX)))


def clamp_target(target_mv, max_mv, zero_v, raw_max):
    if not math.isfinite(target_mv) or target_mv < 20. or target_mv > max_mv:
        raise ValueError('MV must be 20..%.0f mV' % max_mv)
    if zero_v + target_mv / 1000. > raw_max - 0.12:
        raise ValueError('target too close to sensor saturation')
    return target_mv


class MalevichXLForceCal:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.reactor = self.printer.get_reactor()
        self.max_target_mv = config.getfloat('max_target_mv', 500.,
                                              minval=50., maxval=800.)
        self.speed = config.getfloat('speed', 0.30, above=0., maxval=1.)
        self.max_single_move = config.getfloat('max_single_move', 3.,
                                               above=0., maxval=10.)
        self.noise_limit_mv = config.getfloat('noise_limit_mv', 15.,
                                              above=0., maxval=30.)
        self._zero_frac = None
        self._last_target = None
        self._last_hit_z = None
        self._records = []
        self.printer.register_event_handler('klippy:ready', self._ready)
        self.gcode.register_command('XL_FORCE_ZERO', self.cmd_zero,
                                    desc='Calibrate PB1 unloaded zero for scale experiment')
        self.gcode.register_command('XL_FORCE_STATUS', self.cmd_status,
                                    desc='Show PB1 voltage and calibration zero')
        self.gcode.register_command('XL_FORCE_APPROACH', self.cmd_approach,
                                    desc='Lift bed until MCU analog threshold reached')
        self.gcode.register_command('XL_FORCE_RECORD', self.cmd_record,
                                    desc='Record digital scale grams at the last contact')
        self.gcode.register_command('XL_FORCE_TABLE', self.cmd_table,
                                    desc='Show force versus PB1 signal measurements')
        self.gcode.register_command('XL_FORCE_RESET', self.cmd_reset,
                                    desc='Clear experiment calibration in RAM')

    def _ready(self):
        self.probe = self.printer.lookup_object('malevich_xl_z_probe')
        self.toolhead = self.printer.lookup_object('toolhead')
        self.kin = self.toolhead.get_kinematics()
        self.trigger = self.probe._trigger
        names = {s.get_name() for s in self.trigger.get_steppers()}
        if names != Z_NAMES:
            raise self.printer.config_error(
                'XL force cal: analog MCU trigger must control all 4 Z steppers, got %s'
                % ', '.join(sorted(names)))
        axes_max = self.kin.get_status(self.reactor.monotonic())['axis_maximum']
        axes_min = self.kin.get_status(self.reactor.monotonic())['axis_minimum']
        # Test uses an arbitrary coordinate to allow short moves before actual homing.
        if not (axes_min[2] <= 50. and axes_max[2] >= 60.):
            raise self.printer.config_error(
                'XL force cal: Z configuration must allow artificial Z=50..60')

    def _ready_for_command(self):
        if not hasattr(self, 'probe'):
            raise self.gcode.error('XL force cal: Klipper not ready')
        if self.printer.get_state_message()[1] != 'ready':
            raise self.gcode.error('XL force cal: printer not ready')
        self.toolhead.wait_moves()

    def _recent_voltage(self, window_s=0.12):
        samples = list(self.probe.samples)
        if not samples:
            raise self.gcode.error('XL force cal: no PB1 samples')
        last_time = samples[-1][0]
        now_pt = self.probe._mcu.estimated_print_time(self.reactor.monotonic())
        if not math.isfinite(last_time) or now_pt - last_time > 0.45:
            raise self.gcode.error('XL force cal: ADC stream is stale')
        recent = [v for t, v in samples if last_time - window_s <= t <= last_time]
        if len(recent) < 12:
            raise self.gcode.error('XL force cal: too few recent ADC samples')
        return statistics.median(recent) * self.probe.vref

    def cmd_zero(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('XL_FORCE_ZERO CONFIRM=1 only when nozzle is NOT touching the scale')
        self._ready_for_command()
        # Independent zero for the experiment: the existing G28 Z drift guard
        # remains unchanged and will still reject MALEVICH_XL_TARE if needed.
        try:
            fraction, noise, last_time = calculate_baseline(
                self.probe.samples, sample_window_s=0.24, min_samples=25,
                max_noise_fraction=self.noise_limit_mv / 1000. / self.probe.vref)
        except ValueError as e:
            raise gcmd.error('XL FORCE ZERO rejected: %s' % e)
        now_pt = self.probe._mcu.estimated_print_time(self.reactor.monotonic())
        if now_pt - last_time > 0.45:
            raise gcmd.error('XL FORCE ZERO rejected: ADC stale')
        voltage = fraction * self.probe.vref
        if not (self.probe.raw_min_v + 0.05 < voltage
                < self.probe.raw_max_v - 0.2):
            raise gcmd.error('XL FORCE ZERO rejected: raw voltage out of range')
        self._zero_frac = fraction
        self._records = []
        self._last_target = self._last_hit_z = None
        deviation = (voltage - self.probe.reference_idle_v) * 1000.
        gcmd.respond_info('XL FORCE ZERO: unloaded PB1=%.5f V, noise=%.2f mV, '
                          'difference from G28 reference=%+.1f mV. '
                          'Only calibration zero changed (G28 safety unchanged).'
                          % (voltage, noise * self.probe.vref * 1000., deviation))

    def cmd_status(self, gcmd):
        self._ready_for_command()
        v = self._recent_voltage()
        if self._zero_frac is None:
            gcmd.respond_info('XL FORCE: PB1=%.5f V; no force-calibration ZERO' % v)
            return
        zero = self._zero_frac * self.probe.vref
        delta = (v - zero) * 1000.
        gcmd.respond_info('XL FORCE: PB1=%.5f V, zero=%.5f V, '
                          'delta=%+.1f mV, last_target=%s mV, records=%d'
                          % (v, zero, delta,
                             str(self._last_target) if self._last_target else 'none',
                             len(self._records)))

    def _setup_threshold(self, target_mv):
        zero_v = self._zero_frac * self.probe.vref
        clamp_target(target_mv, self.max_target_mv, zero_v,
                     self.probe.raw_max_v)
        baseline_count = int(round(self._zero_frac * ADC_MAX))
        delta_count = mv_to_counts(target_mv, self.probe.vref)
        sos = self.trigger.get_sos_filter()
        if sos is None:
            raise self.gcode.error('XL force cal: MCU SOS filter unavailable')
        self.trigger.set_raw_range(
            int(round(self.probe.raw_min_v / self.probe.vref * ADC_MAX)),
            int(round(self.probe.raw_max_v / self.probe.vref * ADC_MAX)))
        sos.set_offset_scale(-baseline_count, 1.)
        self.trigger.set_trigger('gt', delta_count)

    def cmd_approach(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('Use XL_FORCE_APPROACH MV=50 CONFIRM=1 (scale under nozzle)')
        self._ready_for_command()
        if self._zero_frac is None:
            raise gcmd.error('Run XL_FORCE_ZERO CONFIRM=1 with nozzle unloaded first')
        target = gcmd.get_float('MV', minval=20., maxval=self.max_target_mv)
        dist = gcmd.get_float('MAX_MOVE', self.max_single_move,
                              above=0., maxval=10.)
        speed = gcmd.get_float('SPEED', self.speed, above=0., maxval=1.)
        zero_v = self._zero_frac * self.probe.vref
        try:
            clamp_target(target, self.max_target_mv, zero_v,
                         self.probe.raw_max_v)
        except ValueError as e:
            raise gcmd.error('XL FORCE: %s' % e)
        v_before = self._recent_voltage()
        d_before = (v_before - zero_v) * 1000.
        if d_before < -30.:
            raise gcmd.error('XL FORCE: baseline shifted DOWN %.1f mV; '
                             'unload and repeat ZERO' % d_before)
        if d_before >= target - 5.:
            gcmd.respond_info('XL FORCE: already at %.1f mV >= target %.1f; '
                              'no movement. Record scale or pick a higher target.'
                              % (d_before, target))
            self._last_target = target
            self._last_hit_z = None
            return
        self._setup_threshold(target)
        # Set a known, synthetic coordinate ONLY for this short measurement.
        # This does not calibrate physical Z. The four steppers retain their
        # commanded physical step positions, and native trsync halts all four.
        origin = list(self.toolhead.get_position())
        origin[2] = 50.
        self.toolhead.set_position(origin, homing_axes='z')
        destination = list(origin)
        destination[2] -= dist  # Z- lifts the XL bed towards the nozzle.
        self._last_target = self._last_hit_z = None
        gcmd.respond_info('XL FORCE: moving bed UP, max %.2f mm at %.2f mm/s; '
                          'MCU stop target +%.1f mV above %.5f V'
                          % (dist, speed, target, zero_v))
        try:
            homing = self.printer.lookup_object('homing')
            stop = homing.manual_home(
                self.toolhead, [(self.trigger, 'xl_force_cal_pb1')],
                destination, speed, probe_pos=True, triggered=True,
                check_triggered=True)
            if self.trigger.get_last_trigger_time() <= 0.:
                raise gcmd.error('XL FORCE: MCU did not report trigger')
        except Exception:
            # Invalidates temporary z-homed flag after incomplete approach.
            self.kin.clear_homing_state('z')
            raise
        self.toolhead.wait_moves()
        self._last_target = target
        self._last_hit_z = float(stop[2])
        # Waiting for 100 ms permits spring/scale and host ADC reports to settle.
        self.reactor.pause(self.reactor.monotonic() + 0.12)
        v_after = self._recent_voltage()
        delta_after = (v_after - zero_v) * 1000.
        gcmd.respond_info('XL FORCE HIT: requested +%.1f mV; '
                          'PB1 after stop +%.1f mV, moved %.4f mm. '
                          'Read scale then XL_FORCE_RECORD GRAMS=...'
                          % (target, delta_after, float(origin[2] - stop[2])))

    def cmd_record(self, gcmd):
        self._ready_for_command()
        if self._last_target is None or self._zero_frac is None:
            raise gcmd.error('XL FORCE RECORD: first use XL_FORCE_APPROACH')
        grams = gcmd.get_float('GRAMS', minval=0., maxval=10000.)
        v = self._recent_voltage()
        delta_mv = (v - self._zero_frac * self.probe.vref) * 1000.
        if delta_mv < -30.:
            raise gcmd.error('XL FORCE RECORD: PB1 drifted below ZERO; invalid')
        self._records.append((self._last_target, delta_mv, grams))
        gcmd.respond_info('XL FORCE DATA: target=%6.1f mV, actual=%+7.1f mV, '
                          'scale=%8.2f g, force=%7.4f N'
                          % (self._last_target, delta_mv, grams,
                             grams * 0.00980665))

    def cmd_table(self, gcmd):
        if not self._records:
            gcmd.respond_info('XL FORCE TABLE: no measurements')
            return
        for idx, (target, actual, grams) in enumerate(self._records, 1):
            gcmd.respond_info('XL FORCE TABLE #%d: set=%.1f mV, PB1=%.1f mV, '
                              'scale=%.2f g, force=%.4f N'
                              % (idx, target, actual, grams, grams * 0.00980665))

    def cmd_reset(self, gcmd):
        self._zero_frac = None
        self._last_target = self._last_hit_z = None
        self._records = []
        gcmd.respond_info('XL FORCE: calibration reset (no motion)')


def load_config(config):
    return MalevichXLForceCal(config)
