# PICASO Designer XL: staged motor-driven force/voltage characterization.
# Uses native Klipper HomingMove + existing MCU_trigger_analog for per-step STOP.
# DOES NOT change G28 permissions, primary probe, or apply an XY map.
# Intended for supervised experiments with a scale under a cold nozzle.
# SPDX-License-Identifier: GPL-3.0-or-later
import csv
import math
import statistics
from datetime import datetime
from pathlib import Path
from . import homing  # Klipper loads extras as a top-level Python package

ADC_COUNTS = 4095


def percentile(sorted_values, fraction):
    index = (len(sorted_values) - 1) * fraction
    i = int(index)
    j = min(i + 1, len(sorted_values) - 1)
    return sorted_values[i] + (sorted_values[j] - sorted_values[i]) * (index - i)


def measure(probe, reactor, window=0.24, min_samples=25, max_age=0.45):
    samples = list(probe.samples)
    if not samples:
        raise ValueError('No PB1 data')
    now = probe._mcu.estimated_print_time(reactor.monotonic())
    end = samples[-1][0]
    if not math.isfinite(end) or end > now + .1 or now - end > max_age:
        raise ValueError('PB1 data stale')
    volts = sorted(v * probe.vref for t, v in samples if end-window <= t <= end)
    if len(volts) < min_samples:
        raise ValueError('PB1 insufficient samples: %d/%d' % (len(volts), min_samples))
    return statistics.median(volts), 1000. * (percentile(volts,.95)-percentile(volts,.05))


def targets_from_zero(zero, high, points=10):
    if (points != 10 or not math.isfinite(zero) or not math.isfinite(high)
            or high-zero < 0.2):
        raise ValueError('insufficient ADC range for 10 points')
    return [zero+(high-zero)*i/(points-1) for i in range(points)]


class MalevichXLForceAuto:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object('gcode')
        self.reactor = self.printer.get_reactor()
        self.speed = config.getfloat('speed', 0.15, above=0., maxval=0.25)
        self.step_mm = config.getfloat('step_mm', 0.04, above=0., maxval=0.05)
        self.max_stage_mm = config.getfloat('max_stage_mm', 0.25, above=0., maxval=0.4)
        self.max_total_mm = config.getfloat('max_total_mm', 1.6, above=0., maxval=2.0)
        self.noise_limit_mv = config.getfloat('noise_limit_mv', 50., above=0., maxval=100.)
        self.max_grams = config.getfloat('max_grams', 500., above=0., maxval=2000.)
        self.settle_s = config.getfloat('settle_s', 0.45, minval=.3, maxval=2.)
        self.log_dir = Path(config.get('log_dir', '/home/pi/printer_data/logs/xl_force_auto'))
        self.session = None
        self.printer.register_event_handler('klippy:ready', self._ready)
        for name, handler, explanation in [
            ('XL_FORCE_AUTO_START', self.cmd_start, 'Automatic MCU-stopped XY-local force grid'),
            ('XL_FORCE_AUTO_RECORD', self.cmd_record, 'Record scale grams; move to next voltage'),
            ('XL_FORCE_AUTO_STATUS', self.cmd_status, 'Show current force-grid state'),
            ('XL_FORCE_AUTO_SELFTEST', self.cmd_selftest, 'Read-only import/MCU probe preflight'),
            ('XL_FORCE_AUTO_ABORT', self.cmd_abort, 'Stop/disable force-grid session'),
            ('XL_FORCE_AUTO_TABLE', self.cmd_table, 'Show force/voltage measurements'),
            ('XL_FORCE_AUTO_RELEASE', self.cmd_release, 'Supervised short Z+ retract (bed down)')]:
            self.gcode.register_command(name, handler, desc=explanation)

    def _ready(self):
        self.probe = self.printer.lookup_object('malevich_xl_z_probe')
        self.toolhead = self.printer.lookup_object('toolhead')

    def _objects(self, gcmd):
        if not hasattr(self, 'probe'):
            raise gcmd.error('XL FORCE AUTO: Klipper not ready')
        return self.probe, self.toolhead

    def _read(self, gcmd, settle=True):
        probe, th = self._objects(gcmd)
        th.wait_moves()
        if settle:
            self.reactor.pause(self.reactor.monotonic()+self.settle_s)
        try:
            v, noise = measure(probe, self.reactor)
        except ValueError as exc:
            raise gcmd.error('XL FORCE AUTO: '+str(exc))
        return v, noise

    def _preflight(self, gcmd):
        probe, th = self._objects(gcmd)
        th.wait_moves()
        status = th.get_status(self.reactor.monotonic())
        axes = status.get('homed_axes', '')
        if 'x' not in axes or 'y' not in axes or 'z' in axes:
            raise gcmd.error('XL FORCE AUTO: home XY, leave Z UNHOMED; position nozzle above scales')
        if getattr(probe,'_home_prepared',False) or getattr(probe,'_probe_active',False):
            raise gcmd.error('XL FORCE AUTO: main Z probe currently active')
        if getattr(probe,'_arm_expires',0.) > self.reactor.monotonic():
            raise gcmd.error('XL FORCE AUTO: cancel armed G28 Z first')
        names = {s.get_name() for s in probe._trigger.get_steppers()}
        if names != {'stepper_z','stepper_z1','stepper_z2','stepper_z3'}:
            raise gcmd.error('XL FORCE AUTO: expected four Z drivers, got %r' % sorted(names))
        if getattr(probe, 'rate_hz', 0) < 100:
            raise gcmd.error('XL FORCE AUTO: unexpected ADC sample rate')
        return probe, th

    def _trigger_config(self, probe, base, target):
        # Configure *the existing MCU* trigger directly for a relative threshold.
        # We use the same 4-stage MCU SOS filter and trsync connected to all Z drivers.
        # No host-side ADC polling is used to stop an in-flight move.
        if (not math.isfinite(target) or target <= base + .0001
            or target >= probe.raw_max_v - .10
            or target >= probe.vref - .12):
            raise self.printer.command_error('XL FORCE AUTO: invalid MCU target or ADC headroom')
        trig = probe._trigger
        filt = trig.get_sos_filter()
        if filt is None:
            raise self.printer.command_error('XL FORCE AUTO: MCU filter unavailable')
        offset = int(round(base / probe.vref * ADC_COUNTS))
        delta = int(round((target-base) / probe.vref * ADC_COUNTS))
        if delta < 1 or offset < 0 or offset >= ADC_COUNTS:
            raise self.printer.command_error('XL FORCE AUTO: invalid ADC counts')
        trig.set_raw_range(int(round(probe.raw_min_v/probe.vref*ADC_COUNTS)),
                           int(round(probe.raw_max_v/probe.vref*ADC_COUNTS)))
        filt.set_offset_scale(-offset, 1.)
        trig.set_trigger('gt', delta)

    def _move_slice_mcu(self, gcmd, base, target, distance):
        probe, th = self._objects(gcmd)
        self._trigger_config(probe, base, target)
        # UART setup commands need scheduling margin before arming.
        th.dwell(.5)
        # Reuse Klipper's native extras.homing implementation.
        current = list(th.get_position())
        destination = list(current)
        destination[2] -= distance   # Designer XL: Z- raises BED towards nozzle.
        move = homing.HomingMove(self.printer, [(probe._trigger, 'XL_FORCE')], toolhead=th)
        # check_triggered=False: a short slice without hit is not a fault;
        # next slice is only allowed after re-preflight.  probe_pos=True records
        # physical stop position rather than assigning a fake Z endstop zero.
        move.homing_move(destination, self.speed, probe_pos=True,
                         check_triggered=False)
        return probe._trigger.get_last_trigger_time() > 0.

    def _raise_until(self, gcmd, target):
        probe, th = self._preflight(gcmd)
        sess = self.session
        if sess is None:
            raise gcmd.error('XL FORCE AUTO: session not started')
        measured, noise = self._read(gcmd)
        if noise > self.noise_limit_mv:
            raise gcmd.error('XL FORCE AUTO: PB1 unstable before motion: %.1f mV' % noise)
        if measured > target + .080:
            raise gcmd.error('XL FORCE AUTO: ADC exceeds target before motion by %.1f mV'
                             % ((measured-target)*1000.))
        if measured >= target - .010:
            # Already at target. Never drive farther into a loaded scale.
            self._reached(gcmd, target)
            return
        # Bound automatic travel, so a wiring/sensor fault cannot produce a long Z move.
        remaining = min(self.max_stage_mm, self.max_total_mm-sess['total_mm'])
        if remaining < self.step_mm * .5:
            raise gcmd.error('XL FORCE AUTO: maximum total compression travel reached')
        distance_done = 0.
        kin = th.get_kinematics()
        start = list(th.get_position())
        start[2] = 50.0  # temporary synthetic coordinate; ALWAYS cleared below
        triggered = False
        try:
            th.set_position(start, homing_axes='z')
            while distance_done < remaining - 1e-8:
                # Obtain short movement with MCU-side trigger for each slice.
                step = min(self.step_mm, remaining-distance_done)
                before = th.get_position()[2]
                triggered = self._move_slice_mcu(gcmd, sess['zero_v'], target, step)
                after = th.get_position()[2]
                traveled = max(0., before-after)
                if not triggered and traveled < min(step*.5, .005):
                    raise gcmd.error('XL FORCE AUTO: motor did not move as commanded')
                distance_done += max(traveled, 0.)
                sess['total_mm'] += max(traveled, 0.)
                if triggered:
                    break
                # Guard any unexpected abrupt change in the raw ADC signal.
                v, ns = self._read(gcmd, settle=False)
                if v > target + .12:
                    raise gcmd.error('XL FORCE AUTO: PB1 overshot target without MCU HIT')
            if not triggered:
                sess['blocked'] = True
                raise gcmd.error('XL FORCE AUTO: %.3f mm stage limit reached '
                                 'without MCU HIT; no more motion. ABORT and inspect scale clearance'
                                 % distance_done)
        except Exception:
            sess['blocked'] = True
            raise
        finally:
            kin.clear_homing_state('z')
        self._reached(gcmd, target)

    def _reached(self, gcmd, target):
        self.reactor.pause(self.reactor.monotonic()+self.settle_s)
        v, noise = self._read(gcmd, settle=False)
        sess = self.session
        if noise > self.noise_limit_mv or abs(v-target) > .120:
            sess['blocked'] = True
            raise gcmd.error('XL FORCE AUTO: MCU STOP but readings unstable/off target '
                             '(PB1 %.4f V vs %.4f V, noise %.1f mV). ABORT and inspect'
                             % (v, target, noise))
        sess['awaiting'] = True
        sess['last_read_v'] = v
        index = len(sess['records']) + 1
        gcmd.respond_info('XL FORCE AUTO: MCU HIT — POINT %d/10; target %.4f V, '
                          'PB1 %.4f V, noise %.1f mV, total Z- %.3f mm. '
                          'READ SCALE. Enter: XL_FORCE_AUTO_RECORD GRAMS=...'
                          % (index, target, v, noise, sess['total_mm']))

    def cmd_start(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('XL FORCE AUTO: place 10kg scales directly UNDER cold nozzle '
                             'with <=0.2mm clearance, XY already homed, Z UNHOMED, '
                             'then XL_FORCE_AUTO_START CONFIRM=1')
        self._preflight(gcmd)
        if (self.session is not None and not self.session.get('done')
                and not self.session.get('blocked')):
            raise gcmd.error('XL FORCE AUTO: previous session active; use XL_FORCE_AUTO_ABORT')
        v, noise = self._read(gcmd)
        probe = self.probe
        if noise > self.noise_limit_mv:
            raise gcmd.error('XL FORCE AUTO: unloaded PB1 unstable %.1f mV' % noise)
        if v < probe.raw_min_v + .1 or v > probe.raw_max_v - .4:
            raise gcmd.error('XL FORCE AUTO: baseline near ADC saturation')
        high = min(3.10, probe.vref-.20, probe.raw_max_v-.15)
        try:
            targets = targets_from_zero(v, high)
        except ValueError as e:
            raise gcmd.error('XL FORCE AUTO: '+str(e))
        self.session = {'zero_v':v,'targets':targets,'records':[(1,targets[0],v,0.,0.,0.)],
                        'total_mm':0.,'awaiting':False, 'blocked':False, 'done':False,
                        'name':datetime.now().strftime('%Y%m%d-%H%M%S')}
        gcmd.respond_info('XL FORCE AUTO: point 1/10 AUTO ZERO %.4f V = 0 g '
                          '(scale must read zero); MCU-stopped approach to point 2/10; '
                          'target %.4f V, maximum %.2f mm for this stage, %.2f mm total'
                          % (v,targets[1],self.max_stage_mm,self.max_total_mm))
        self._raise_until(gcmd, targets[1])

    def cmd_record(self, gcmd):
        s=self.session
        if s is None or s['done'] or s['blocked'] or not s['awaiting']:
            raise gcmd.error('XL FORCE AUTO: no pending scale reading; XL_FORCE_AUTO_STATUS')
        grams = gcmd.get_float('GRAMS', minval=0., maxval=self.max_grams)
        if grams <= s['records'][-1][4] and len(s['records']) > 1:
            raise gcmd.error('XL FORCE AUTO: grams must rise between targets')
        v, noise = self._read(gcmd)
        target = s['targets'][len(s['records'])]
        if noise > self.noise_limit_mv or abs(v-target) > .12:
            raise gcmd.error('XL FORCE AUTO: unstable or unloaded after MCU stop '
                             '(%.4f V goal %.4f V, noise %.1f mV)' % (v,target,noise))
        index=len(s['records'])+1
        s['records'].append((index,target,v,(v-s['zero_v'])*1000.,grams,grams*.00980665))
        s['awaiting']=False
        self._save_csv(gcmd)
        gcmd.respond_info('XL FORCE AUTO: saved %d/10 — %.4f V = %.1f g. '
                          'Maximum permitted scale mass %.0f g.' % (index,v,grams,self.max_grams))
        if index==10:
            s['done']=True
            gcmd.respond_info('XL FORCE AUTO: COMPLETE. BED STILL PRESSED AGAINST SCALES; '
                              'run XL_FORCE_AUTO_RELEASE DOWN=1 CONFIRM=1 to unload; then inspect CSV.')
            self.cmd_table(gcmd)
        elif grams >= self.max_grams * .95:
            s['blocked']=True
            gcmd.respond_info('XL FORCE AUTO: mass approaching limit; AUTO MOTION BLOCKED. '
                              'Release bed, then abort.')
        else:
            self._raise_until(gcmd, s['targets'][index])

    def _save_csv(self, gcmd):
        s=self.session
        try:
            self.log_dir.mkdir(parents=True,exist_ok=True)
            p=self.log_dir / ('xl_force_auto_%s.csv' % s['name'])
            with p.open('w',newline='',encoding='utf-8') as f:
                w=csv.writer(f)
                w.writerow(['point','target_v','measured_v','delta_mv','grams','force_n','zero_v'])
                for r in s['records']:
                    w.writerow(list(r)+[s['zero_v']])
            if s['done']:
                gcmd.respond_info('XL FORCE AUTO CSV: '+str(p))
        except OSError as e:
            gcmd.respond_info('XL FORCE AUTO CSV save error: '+str(e))

    def cmd_selftest(self, gcmd):
        """Read-only check. Does not arm trigger, mark Z homed, or move axes."""
        probe, th = self._objects(gcmd)
        hmove = getattr(homing, 'HomingMove', None)
        if not callable(hmove):
            raise gcmd.error('XL FORCE AUTO: extras.homing.HomingMove is missing')
        names = sorted(s.get_name() for s in probe._trigger.get_steppers())
        expected = ['stepper_z', 'stepper_z1', 'stepper_z2', 'stepper_z3']
        if names != expected:
            raise gcmd.error('XL FORCE AUTO: incorrect Z steppers: %r' % names)
        axes = th.get_status(self.reactor.monotonic()).get('homed_axes', '')
        gcmd.respond_info('XL FORCE AUTO SELFTEST: import=%s, HomingMove=OK, '
                          'Z steppers=4, homed_axes=%s; NO MOVEMENT, NOT ARMED'
                          % (homing.__name__, axes or 'none'))

    def cmd_status(self,gcmd):
        s=self.session
        if s is None:
            gcmd.respond_info('XL FORCE AUTO: no session'); return
        gcmd.respond_info('XL FORCE AUTO: records %d/10, awaiting scale=%s, '
                          'blocked=%s, done=%s, total Z- %.3f mm, zero %.4f V'
                          % (len(s['records']), s['awaiting'],s['blocked'],s['done'],
                             s['total_mm'], s['zero_v']))
        if s['awaiting']:
            gcmd.respond_info('Enter XL_FORCE_AUTO_RECORD GRAMS=<value shown on scale>')

    def cmd_abort(self,gcmd):
        if self.session is not None:
            self.session['blocked']=True
            self.session['awaiting']=False
        gcmd.respond_info('XL FORCE AUTO: no further movement permitted. '
                          'Scale might still be compressed; use XL_FORCE_AUTO_RELEASE DOWN=1 CONFIRM=1')

    def cmd_release(self,gcmd):
        if gcmd.get_int('CONFIRM', 0)!=1:
            raise gcmd.error('XL FORCE AUTO RELEASE: DOWN=1 CONFIRM=1 (Z+ lowers bed)')
        _,th=self._objects(gcmd)
        th.wait_moves()
        if 'z' in th.get_status(self.reactor.monotonic()).get('homed_axes',''):
            raise gcmd.error('XL FORCE AUTO: Z must be unhomed for temporary-coordinate release')
        down=gcmd.get_float('DOWN',1.,above=0.,maxval=3.)
        kin=th.get_kinematics()
        p=list(th.get_position());p[2]=50.
        try:
            th.set_position(p,homing_axes='z')
            destination=list(p);destination[2]+=down
            th.manual_move(destination,min(self.speed,.25))
            th.wait_moves()
        finally:
            kin.clear_homing_state('z')
        if self.session is not None:
            self.session['blocked']=True
            self.session['awaiting']=False
        gcmd.respond_info('XL FORCE AUTO: BED LOWERED %.2f mm, synthetic Z cleared. '
                          'Session disabled. Re-run START for another attempt.' % down)

    def cmd_table(self,gcmd):
        if self.session is None:
            gcmd.respond_info('XL FORCE AUTO: no data');return
        for i,t,v,dm,g,n in self.session['records']:
            gcmd.respond_info('%02d | target %.4f V | actual %.4f V | +%.0f mV | %.1f g | %.3f N'
                              %(i,t,v,dm,g,n))


def load_config(config):
    return MalevichXLForceAuto(config)
