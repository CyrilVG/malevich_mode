# Host-side Z probe for an analog load cell (strain gauge + amplifier) on an
# MCU ADC pin. v0.2.2. No MCU firmware changes: ADC samples are streamed to the
# host, the contact decision is made on the host and the stop is delivered to
# the steppers through the trsync mechanism used by Klipper endstops.
#
# Copyright (C) 2026
# This file may be distributed under the terms of the GNU GPLv3 license.
import collections, math, threading
import mcu
from . import probe

ADC_SAMPLE_TIME = 0.0002
ADC_SAMPLE_COUNT = 8
WATCHDOG_PERIOD = 0.02


def _median(values):
    s = sorted(values)
    n = len(s)
    if n % 2:
        return s[n // 2]
    return 0.5 * (s[n // 2 - 1] + s[n // 2])


class LoadCellEndstop:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name()
        self.vref = config.getfloat('adc_vref', 3.3, above=0.)
        self.sens_v = config.getfloat('sensitivity_mv_per_g', 1.0,
                                      above=0.) / 1000.
        self.trigger_g = config.getfloat('trigger_force', 70., above=0.)
        self.safety_g = config.getfloat('force_safety_limit', 1000., above=0.)
        self.min_v = config.getfloat('min_voltage', 0.10, minval=0.)
        self.max_v = config.getfloat('max_voltage', 3.20, above=0.)
        if self.min_v >= self.max_v:
            raise config.error("min_voltage must be below max_voltage")
        self.idle_v = config.getfloat('idle_voltage')
        self.max_offset_v = config.getfloat('max_tare_offset_mv', 25.,
                                            above=0.) / 1000.
        if self.max_offset_v >= self.trigger_g * self.sens_v:
            raise config.error("max_tare_offset_mv must be below the trigger"
                               " force expressed in mV")
        self.max_noise_v = config.getfloat('max_noise_mv', 40.,
                                           above=0.) / 1000.
        self.tare_time = config.getfloat('tare_time', 0.25, above=0.)
        self.trigger_samples = config.getint('trigger_samples', 3, minval=1)
        self.filter_samples = config.getint('filter_samples', 5,
                                            minval=1, maxval=31)
        self.rate = config.getfloat('sample_rate', 250., minval=50.,
                                    maxval=1000.)
        self.sample_timeout = config.getfloat('sample_timeout', 0.1,
                                              above=0.)
        self.sample_max_age = config.getfloat('sample_max_age', 0.1,
                                              above=0.)
        self._lock = threading.Lock()
        self._collect = None
        self._win = collections.deque(maxlen=self.filter_samples)
        self._tare_v = None
        self._last_g = 0.
        self._last_rx = 0.
        self._last_t = None
        self._armed = False
        self._arm_time = 0.
        self._hits = 0
        self._trig_time = None
        self._fault = None
        self._timer = None
        self._last_trigger = None
        self._trigger_cmd = None
        ppins = self.printer.lookup_object('pins')
        self.adc = ppins.setup_pin('adc', config.get('sensor_pin'))
        self.mcu = self.adc.get_mcu()
        self.adc.setup_adc_sample(1. / self.rate, ADC_SAMPLE_TIME,
                                  ADC_SAMPLE_COUNT, 1, 0., 1.)
        self.adc.setup_adc_callback(self._on_adc)
        self.dispatch = mcu.TriggerDispatch(self.mcu)
        self.mcu.register_config_callback(self._build_config)

    def _build_config(self):
        self._trigger_cmd = self.mcu.lookup_command(
            "trsync_trigger oid=%c reason=%c",
            cq=self.dispatch.get_command_queue())

    # Runs in the serial reader thread
    def _on_adc(self, samples):
        with self._lock:
            self._last_rx = self.reactor.monotonic()
            if samples:
                self._last_t = samples[-1][0]
            for t, frac in samples:
                v = frac * self.vref
                col = self._collect
                if col is not None and t >= col[0] and len(col[2]) < col[1]:
                    col[2].append(v)
                self._win.append(v)
                if self._tare_v is None:
                    continue
                g = (_median(self._win) - self._tare_v) / self.sens_v
                self._last_g = g
                if not self._armed or t < self._arm_time:
                    continue
                age = self.mcu.estimated_print_time(self.reactor.monotonic()) - t
                if age > self.sample_max_age:
                    self._fire(t, None, "ADC sample is %.0f ms old"
                               % (age * 1000.,))
                    break
                if not self.min_v <= v <= self.max_v:
                    self._fire(t, g, "load cell voltage %.3f V outside"
                               " %.2f-%.2f V" % (v, self.min_v, self.max_v))
                elif g >= self.safety_g:
                    self._fire(t, g, "force %.0f g exceeds force_safety_limit"
                               % (g,))
                elif g >= self.trigger_g:
                    self._hits += 1
                    if self._hits >= self.trigger_samples:
                        self._fire(t, g, None)
                else:
                    self._hits = 0
                if not self._armed:
                    break

    # Caller must hold self._lock
    def _fire(self, t, g, fault):
        self._armed = False
        self._trig_time = t
        self._fault = fault
        self._last_trigger = {'time': t, 'force_g': None if g is None
                              else round(g, 1), 'fault': fault}
        self._trigger_cmd.send([self.dispatch.get_oid(),
                                mcu.MCU_trsync.REASON_ENDSTOP_HIT])

    def _watchdog(self, eventtime):
        with self._lock:
            if not self._armed:
                return self.reactor.NEVER
            stale = eventtime - self._last_rx
            if stale > self.sample_timeout:
                self._fire(None, None, "no ADC packets for %.0f ms"
                           % (stale * 1000.,))
                return self.reactor.NEVER
            if self._last_t is None:
                age = float('inf')
            else:
                age = self.mcu.estimated_print_time(eventtime) - self._last_t
            if age > self.sample_max_age:
                self._fire(None, None, "ADC data is %.0f ms old"
                           % (age * 1000.,))
                return self.reactor.NEVER
        return eventtime + WATCHDOG_PERIOD

    # MCU_endstop-compatible interface used by homing.py
    def get_mcu(self):
        return self.mcu

    def add_stepper(self, stepper):
        self.dispatch.add_stepper(stepper)

    def get_steppers(self):
        return self.dispatch.get_steppers()

    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        completion = self.dispatch.start(print_time)
        with self._lock:
            self._arm_time = print_time
            self._hits = 0
            self._fault = None
            self._trig_time = None
            self._last_rx = self.reactor.monotonic()
            self._armed = True
        self._timer = self.reactor.register_timer(
            self._watchdog, self.reactor.monotonic() + WATCHDOG_PERIOD)
        return completion

    def home_wait(self, home_end_time):
        self.dispatch.wait_end(home_end_time)
        with self._lock:
            self._armed = False
            t, fault = self._trig_time, self._fault
        if self._timer is not None:
            self.reactor.unregister_timer(self._timer)
            self._timer = None
        res = self.dispatch.stop()
        if res >= mcu.MCU_trsync.REASON_COMMS_TIMEOUT:
            raise self.printer.command_error(
                "Communication timeout during probing")
        if fault is not None:
            raise self.printer.command_error("Probe aborted: " + fault)
        if res != mcu.MCU_trsync.REASON_ENDSTOP_HIT or t is None:
            return 0.
        return t

    def query_endstop(self, print_time):
        with self._lock:
            return self._tare_v is not None and self._last_g >= self.trigger_g

    # Only samples taken after this call are used
    def sample(self, duration):
        toolhead = self.printer.lookup_object('toolhead')
        toolhead.wait_moves()
        now = self.mcu.estimated_print_time(self.reactor.monotonic())
        start = max(now, toolhead.get_last_move_time())
        count = max(4, int(duration * self.rate))
        deadline = (self.reactor.monotonic() + max(0., start - now)
                    + duration + self.sample_timeout + 1.)
        with self._lock:
            self._collect = [start, count, []]
        try:
            while True:
                with self._lock:
                    vals = self._collect[2]
                    if len(vals) >= count:
                        return list(vals)
                if self.reactor.monotonic() > deadline:
                    raise self.printer.command_error(
                        "Load cell: no new ADC samples received")
                self.reactor.pause(self.reactor.monotonic() + 0.02)
        finally:
            with self._lock:
                self._collect = None

    def check_stable(self, vals, what):
        half = len(vals) // 2
        first = sum(vals[:half]) / half
        second = sum(vals[half:]) / (len(vals) - half)
        mean = sum(vals) / len(vals)
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        if std > self.max_noise_v:
            raise self.printer.command_error(
                "%s: signal too noisy (%.1f mV RMS)" % (what, std * 1000.))
        if abs(second - first) > 0.5 * self.max_noise_v:
            raise self.printer.command_error(
                "%s: load changed during sampling (%.1f mV)"
                % (what, (second - first) * 1000.))
        return mean, std

    def tare(self):
        vals = self.sample(self.tare_time)
        mean, std = self.check_stable(vals, "tare")
        offset = mean - self.idle_v
        if abs(offset) > self.max_offset_v:
            raise self.printer.command_error(
                "Load cell baseline %.4f V is %.1f mV from idle %.4f V:"
                " check wiring, contact or re-measure idle_voltage"
                % (mean, offset * 1000., self.idle_v))
        with self._lock:
            self._tare_v = mean
        return mean, std

    def get_tare(self):
        with self._lock:
            return self._tare_v

    def force_g(self):
        with self._lock:
            if self._tare_v is None or not self._win:
                return None, None
            v = _median(self._win)
            return (v - self._tare_v) / self.sens_v, v

    def check_sensitivity(self, mv_per_g):
        if mv_per_g <= 0.01:
            raise self.printer.command_error(
                "Sensitivity %.4f mV/g is not valid" % (mv_per_g,))
        trigger_mv = self.trigger_g * mv_per_g
        if self.max_offset_v * 1000. >= trigger_mv:
            raise self.printer.command_error(
                "Sensitivity %.4f mV/g gives a %.1f mV trigger, not above the"
                " %.1f mV tare tolerance; increase trigger_force or reduce"
                " max_tare_offset_mv" % (mv_per_g, trigger_mv,
                                         self.max_offset_v * 1000.))

    def set_sensitivity(self, mv_per_g):
        self.check_sensitivity(mv_per_g)
        self.sens_v = mv_per_g / 1000.

    def get_status(self):
        g, v = self.force_g()
        with self._lock:
            last = dict(self._last_trigger) if self._last_trigger else None
        return {'force_g': None if g is None else round(g, 1),
                'voltage': None if v is None else round(v, 4),
                'tare_voltage': self.get_tare(),
                'sensitivity_mv_per_g': round(self.sens_v * 1000., 4),
                'trigger_force_g': self.trigger_g,
                'last_trigger': last}


class MalevichXLZProbe:
    cmd_XL_PROBE_TARE_help = "Zero the load cell at the current load"
    cmd_XL_PROBE_READ_help = "Show current load and voltage"
    cmd_XL_PROBE_DIAG_help = "Measure load cell noise at rest"
    cmd_XL_PROBE_CALIBRATE_help = "Calibrate sensitivity with a known weight"

    def __init__(self, config):
        self.printer = config.get_printer()
        self.name = config.get_name()
        self.load = LoadCellEndstop(config)
        self.probe_offsets = probe.ProbeOffsetsHelper(config)
        self.param_helper = probe.ProbeParameterHelper(config)
        self.homing_helper = probe.DescendToEndstopHelper(
            config, self.load, self.probe_offsets, self.param_helper)
        self.probe_session = probe.SampleAveragingHelper(
            config, self.param_helper, self._begin_session)
        self.cmd_helper = probe.ProbeCommandHelper(config, self,
                                                   self.load.query_endstop)
        probe.HomingViaProbeHelper(config, self.probe_offsets.get_offsets()[2],
                                   self.load.query_endstop)
        gcode = self.printer.lookup_object('gcode')
        gcode.register_command('XL_PROBE_TARE', self.cmd_XL_PROBE_TARE,
                               desc=self.cmd_XL_PROBE_TARE_help)
        gcode.register_command('XL_PROBE_READ', self.cmd_XL_PROBE_READ,
                               desc=self.cmd_XL_PROBE_READ_help)
        gcode.register_command('XL_PROBE_DIAG', self.cmd_XL_PROBE_DIAG,
                               desc=self.cmd_XL_PROBE_DIAG_help)
        gcode.register_command('XL_PROBE_CALIBRATE',
                               self.cmd_XL_PROBE_CALIBRATE,
                               desc=self.cmd_XL_PROBE_CALIBRATE_help)
        self.printer.add_object('probe', self)

    def get_probe_params(self, gcmd=None):
        return self.param_helper.get_probe_params(gcmd)

    def get_offsets(self, gcmd=None):
        return self.probe_offsets.get_offsets(gcmd)

    def get_status(self, eventtime):
        status = self.cmd_helper.get_status(eventtime)
        status.update(self.load.get_status())
        return status

    def start_probe_session(self, gcmd):
        return self.probe_session.start_probe_session(gcmd)

    def _begin_session(self, gcmd):
        self.homing_helper.clear_trigger_positions()
        return self

    def run_probe(self, gcmd):
        self.load.tare()
        self.homing_helper.descend_until_trigger(gcmd)

    def pull_probed_results(self):
        return self.homing_helper.pull_trigger_positions()

    def end_probe_session(self):
        self.homing_helper.clear_trigger_positions()

    def cmd_XL_PROBE_TARE(self, gcmd):
        mean, std = self.load.tare()
        gcmd.respond_info("Tare: %.4f V, noise %.1f mV RMS"
                          % (mean, std * 1000.))

    def cmd_XL_PROBE_READ(self, gcmd):
        g, v = self.load.force_g()
        if g is None:
            raise gcmd.error("Run XL_PROBE_TARE first")
        gcmd.respond_info("Load: %.1f g, %.4f V" % (g, v))

    def cmd_XL_PROBE_DIAG(self, gcmd):
        duration = gcmd.get_float('TIME', 2., minval=0.5, maxval=30.)
        vals = self.load.sample(duration)
        mean = sum(vals) / len(vals)
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / len(vals))
        gcmd.respond_info(
            "Samples %d, mean %.4f V, p-p %.1f mV, RMS %.1f mV"
            % (len(vals), mean, (max(vals) - min(vals)) * 1000.,
               std * 1000.))

    def cmd_XL_PROBE_CALIBRATE(self, gcmd):
        grams = gcmd.get_float('GRAMS', minval=10., maxval=5000.)
        tare = self.load.get_tare()
        if tare is None:
            raise gcmd.error("Run XL_PROBE_TARE with no load first")
        vals = self.load.sample(1.0)
        mean, _ = self.load.check_stable(vals, "calibration")
        mv_per_g = (mean - tare) * 1000. / grams
        if mv_per_g <= 0.01:
            raise gcmd.error("Voltage did not rise under load: check polarity"
                             " and wiring")
        self.load.set_sensitivity(mv_per_g)
        configfile = self.printer.lookup_object('configfile')
        configfile.set(self.name, 'sensitivity_mv_per_g', '%.4f' % (mv_per_g,))
        gcmd.respond_info("Sensitivity %.4f mV/g. SAVE_CONFIG to store it."
                          % (mv_per_g,))


def load_config(config):
    return MalevichXLZProbe(config)
