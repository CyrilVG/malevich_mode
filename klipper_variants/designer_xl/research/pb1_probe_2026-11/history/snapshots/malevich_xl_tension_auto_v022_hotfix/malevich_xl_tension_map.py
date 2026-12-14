# Malevich XL XY tension mapping v0.2.2 - delayed ADC stream handling; no Z motions/MCU patches.
# SPDX-License-Identifier: GPL-3.0-or-later
import csv
import datetime
import html
import math
import os
from pathlib import Path
import statistics
import zipfile

XS = (20., 67., 113., 160., 207., 253., 300.)
YS = (20., 63., 107., 150., 193., 237., 280.)
PARK = (-10., 100.)
REPEATS = 3


def _median(vals):
    return statistics.median(vals)


def _percentile(sorted_vals, q):
    k = (len(sorted_vals) - 1) * q
    a = int(k)
    b = min(a + 1, len(sorted_vals) - 1)
    return sorted_vals[a] + (sorted_vals[b] - sorted_vals[a]) * (k - a)


def _color(value, ceiling):
    norm = max(-1., min(1., value / ceiling))
    start = (255, 249, 246) if norm >= 0 else (249, 250, 255)
    end = (189, 29, 43) if norm >= 0 else (16, 79, 161)
    return '#%02x%02x%02x' % tuple(round(a + (b-a) * abs(norm))
                                   for a, b in zip(start, end))


def _make_svg(rows, field, title, ceiling):
    values = {(float(r['x_mm']), float(r['y_mm'])): float(r[field])
              for r in rows}
    cell = 85
    left, top = 74, 108
    width = left + 7 * cell + 35
    height = top + 7 * cell + 35
    body = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">' % (width, height, width, height),
            '<rect width="100%" height="100%" fill="white"/>',
            '<text x="%d" y="38" text-anchor="middle" font-size="19" font-family="sans-serif">%s</text>' % (width // 2, html.escape(title)),
            '<text x="%d" y="62" text-anchor="middle" font-size="12" font-family="sans-serif">X to right; Y upward; millivolts. No Z movements.</text>' % (width // 2)]
    for xi, x in enumerate(XS):
        body.append('<text x="%g" y="98" text-anchor="middle" font-size="13">%d</text>' % (left + (xi + 0.5) * cell, x))
    for yi, y in enumerate(reversed(YS)):
        yp = top + yi * cell
        body.append('<text x="60" y="%g" text-anchor="end" font-size="13">%d</text>' % (yp + 0.55 * cell, y))
        for xi, x in enumerate(XS):
            val = values[(x, y)]
            xp = left + xi * cell
            body.append('<rect x="%g" y="%g" width="%d" height="%d" rx="5" fill="%s" stroke="#ccc"/>' % (xp, yp, cell-2, cell-2, _color(val, ceiling)))
            body.append('<text x="%g" y="%g" text-anchor="middle" font-family="sans-serif" font-size="14" font-weight="bold">%+.0f</text>' % (xp + cell/2, yp + cell/2+5, val))
    return '\n'.join(body + ['</svg>']) + '\n'


def _snake():
    return [(x, y) for yi, y in enumerate(YS)
            for x in (XS if yi % 2 == 0 else reversed(XS))]


class XLMap:
    cmd_XL_TENSION_MAP_RUN_help = 'Automatically scan XY PB1 tension (no Z movement)'
    cmd_XL_TENSION_MAP_STATUS_help = 'Show last XY tension map output'

    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.toolhead = None  # Resolve only after Klipper finishes loading
        self.scan_speed = config.getfloat('scan_speed', 60., minval=5., maxval=100.)
        self.settle = config.getfloat('settle_time', 0.70, minval=0.3, maxval=3.)
        self.sample_window = config.getfloat('sample_window', 0.15, minval=0.08, maxval=0.50)
        self.threshold_mv = config.getfloat('map_threshold_mv', 200., minval=10., maxval=500.)
        self.outdir = os.path.expanduser(config.get('output_dir', '~/printer_data/logs/xl_tension_maps'))
        self.x_min = config.getsection('stepper_x').getfloat('position_min')
        self.x_max = config.getsection('stepper_x').getfloat('position_max')
        self.y_min = config.getsection('stepper_y').getfloat('position_min')
        self.y_max = config.getsection('stepper_y').getfloat('position_max')
        for x, y in [PARK] + _snake():
            if not (self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max):
                raise config.error('XL tension map point X%.1f Y%.1f outside software XY limits' % (x, y))
        self._running = False
        self._last_path = None
        self.gcode.register_command('XL_TENSION_MAP_RUN', self.cmd_XL_TENSION_MAP_RUN,
                                    desc=self.cmd_XL_TENSION_MAP_RUN_help)
        self.gcode.register_command('XL_TENSION_MAP_STATUS', self.cmd_XL_TENSION_MAP_STATUS,
                                    desc=self.cmd_XL_TENSION_MAP_STATUS_help)

    def _pause(self, seconds):
        self.reactor.pause(self.reactor.monotonic() + seconds)

    def _move_xy(self, x, y):
        # Manual move does not alter G90/G91, extruder, or Z coordinate.
        pos = list(self.toolhead.get_position())
        pos[0], pos[1] = x, y
        self.toolhead.manual_move(pos, self.scan_speed)
        self.toolhead.wait_moves()

    def _fresh_voltage(self, sensor):
        # MCU ADC reports may be delivered in batches, so sleeping for a single
        # sample_window is NOT sufficient. Wait for the timestamp of the final
        # ADC sample to cover the *whole* window after its start.
        start = sensor._mcu.estimated_print_time(self.reactor.monotonic())
        target_end = start + self.sample_window
        deadline = self.reactor.monotonic() + max(1.5, self.sample_window + 1.)
        required = max(8, int(sensor.rate_hz * self.sample_window * .75))
        observed = 0
        latest = None
        while True:
            now = self.reactor.monotonic()
            samples = list(sensor.samples)
            if samples:
                latest = samples[-1][0]
                values = [frac * sensor.vref for t, frac in samples
                          if start <= t <= target_end]
                observed = len(values)
                current_mcu_time = sensor._mcu.estimated_print_time(now)
                age = current_mcu_time - latest
                # Do not accept a dead stream, nor readings from far in the
                # future due to clock synchronization issues.
                if latest >= target_end and observed >= required:
                    if age > 0.25 or age < -0.05:
                        raise self.printer.command_error(
                            'XL MAP: ADC sample time invalid (age %.0f ms)'
                            % (age * 1000.,))
                    value = _median(values)
                    if not (sensor.raw_min_v + .02 < value
                            < sensor.raw_max_v - .02):
                        raise self.printer.command_error(
                            'XL MAP: PB1 outside ADC usable voltage range')
                    vals = sorted(values)
                    noise = (_percentile(vals, .95)
                             - _percentile(vals, .05)) * 1000.
                    return value, noise, observed
            if now >= deadline:
                last_age = ('none' if latest is None else
                            '%.0f ms' % ((sensor._mcu.estimated_print_time(now)
                                          - latest) * 1000.,))
                raise self.printer.command_error(
                    'XL MAP: ADC window timeout (%d/%d samples; latest age %s)'
                    % (observed, required, last_age))
            self.reactor.pause(min(now + 0.05, deadline))

    def _park_baseline(self, sensor):
        self._move_xy(*PARK)
        self._pause(max(self.settle, sensor.tare_window_s + .15))
        frac, noise_frac, _ = sensor._read_stable_idle(sensor.park_max_noise_mv)
        volts = frac * sensor.vref
        noise = noise_frac * sensor.vref * 1000.
        if noise >= sensor.threshold_mv:
            raise self.printer.command_error('XL MAP: parked noise >= trigger threshold')
        return volts, noise

    def _check_state(self):
        virtual = self.printer.lookup_object('virtual_sdcard', None)
        if virtual is not None:
            state = virtual.get_status(self.reactor.monotonic())
            if state.get('is_active'):
                raise self.printer.command_error('XL MAP: cannot run during virtual SD printing')
        stats = self.printer.lookup_object('print_stats', None)
        if stats is not None:
            s = stats.get_status(self.reactor.monotonic()).get('state')
            if s in ('printing', 'paused'):
                raise self.printer.command_error('XL MAP: printer is printing/paused')

    def _make_rows(self, readings, parks):
        pts = _snake()
        by_pass = {name: {} for name in ('forward','reverse')}
        for p, idx, x, y, rep, parked, voltage, noise, count in readings:
            by_pass[p].setdefault((x, y), []).append((voltage - parked) * 1000.)
        out = []
        for y in YS:
            for x in XS:
                f = by_pass['forward'][(x, y)]
                r = by_pass['reverse'][(x, y)]
                f_med, r_med = _median(f), _median(r)
                d = .5 * (f_med + r_med)
                out.append({'x_mm': x, 'y_mm': y,
                            'forward_delta_mv':round(f_med, 2),
                            'reverse_delta_mv':round(r_med, 2),
                            'map_delta_mv': round(d, 2),
                            'hysteresis_mv':round(abs(f_med-r_med), 2),
                            'forward_repeat_range_mv':round(max(f)-min(f), 2),
                            'reverse_repeat_range_mv':round(max(r)-min(r), 2),
                            'uncorrected_margin_mv':round(self.threshold_mv-d, 2)})
        return out

    def _run(self, gcmd, sensor):
        output = Path(self.outdir)
        output.mkdir(parents=True, exist_ok=True)
        if not output.is_dir():
            raise gcmd.error('XL MAP: output directory unavailable')
        now = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        dest = output / ('xl_tension_' + now)
        suffix = 1
        while dest.exists():
            dest = output / ('xl_tension_' + now + '_' + str(suffix))
            suffix += 1
        dest.mkdir(mode=0o750)
        csv_path = dest / 'raw_readings.partial.csv'
        readings, parks = [], {}
        points = _snake()
        header = ['pass','index','x_mm','y_mm','repeat','park_v','adc_v','delta_mv','noise_mv','n_samples']
        with csv_path.open('w', newline='', encoding='utf-8') as out:
            writer = csv.writer(out)
            writer.writerow(header)
            for name, seq in [('forward', points), ('reverse', list(reversed(points)))]:
                parked, park_noise = self._park_baseline(sensor)
                parks[name] = {'start': parked, 'noise': park_noise}
                gcmd.respond_info('XL MAP %s: park %.5f V, noise %.1f mV; scanning 49 points' % (name, parked, park_noise))
                for idx, (x, y) in enumerate(seq, 1):
                    self._move_xy(x, y)
                    self._pause(self.settle)
                    for rep in range(1, REPEATS + 1):
                        v, noise, count = self._fresh_voltage(sensor)
                        readings.append((name, idx, x, y, rep, parked, v, noise, count))
                        writer.writerow([name,idx,x,y,rep,'%.6f'%parked,'%.6f'%v,
                                         '%.3f'%((v-parked)*1000.), '%.3f'%noise,count])
                    out.flush()
                    if idx % 7 == 0:
                        gcmd.respond_info('XL MAP %s: %d/49' % (name, idx))
                self._move_xy(*PARK)
                self._pause(self.settle)
                end_v, end_noise, _ = self._fresh_voltage(sensor)
                parks[name]['end_drift_mv'] = (end_v - parked)*1000.
                parks[name]['end_noise_mv'] = end_noise
                gcmd.respond_info('XL MAP %s: park drift %+.1f mV' % (name, parks[name]['end_drift_mv']))
        csv_path.rename(dest / 'raw_readings.csv')
        rows = self._make_rows(readings, parks)
        with (dest / 'xy_tension_map.csv').open('w',newline='',encoding='utf-8') as out:
            writer = csv.DictWriter(out, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        (dest / 'xy_tension_map.svg').write_text(
            _make_svg(rows, 'map_delta_mv', 'PICASO XL: XY tension map', 225.),
            encoding='utf-8')
        (dest / 'xy_hysteresis.svg').write_text(
            _make_svg(rows,'hysteresis_mv','PICASO XL: forward/reverse hysteresis',100.),
            encoding='utf-8')
        max_h = max(r['hysteresis_mv'] for r in rows)
        max_spread = max(max(r['forward_repeat_range_mv'],r['reverse_repeat_range_mv']) for r in rows)
        max_offset = max(r['map_delta_mv'] for r in rows)
        drift = max(abs(p['end_drift_mv']) for p in parks.values())
        warning = max_h>35 or max_spread>35 or drift>25 or max_offset>self.threshold_mv-35
        report = ['Malevich XL tension map -- DIAGNOSTIC ONLY',
                  '49 XY points, 3 ADC measurements, forward and reverse scans; NO Z MOVEMENTS',
                  'Forward park: %.5f V, noise %.1f mV, end drift %+.1f mV' % (parks['forward']['start'],parks['forward']['noise'],parks['forward']['end_drift_mv']),
                  'Reverse park: %.5f V, noise %.1f mV, end drift %+.1f mV' % (parks['reverse']['start'],parks['reverse']['noise'],parks['reverse']['end_drift_mv']),
                  'Worst forward/reverse disagreement %.1f mV' % max_h,
                  'Worst repeat spread %.1f mV' % max_spread,
                  'Max positive XY shift %+.1f mV; residual threshold margin %.1f mV' % (max_offset, self.threshold_mv-max_offset),
                  'WARNING: verify hysteresis, baseline drift, and Z dependence' if warning else 'Exploratory repeatability limits were not exceeded',
                  'This map is not automatically applied to a probe trigger; MCU unchanged.']
        (dest / 'report.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
        archive = dest.with_suffix('.zip')
        with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as z:
            for file in sorted(dest.iterdir()):
                if file.is_file():
                    z.write(file, arcname=file.name)
        return archive, report

    def cmd_XL_TENSION_MAP_RUN(self, gcmd):
        if gcmd.get_int('CONFIRM', 0) != 1:
            raise gcmd.error('Confirm physical XY nozzle clearance: XL_TENSION_MAP_RUN CONFIRM=1')
        if self._running:
            raise gcmd.error('XL MAP: scan already running')
        self._check_state()
        sensor = self.printer.lookup_object('malevich_xl_z_probe', None)
        if sensor is None or not hasattr(sensor, '_read_stable_idle') or not hasattr(sensor,'samples'):
            raise gcmd.error('XL MAP requires MCU probe with ADC stream and park tare (v0.3.2)')
        now = self.reactor.monotonic()
        if sensor._probe_active or sensor._home_prepared or sensor._arm_expires > now:
            raise gcmd.error('XL MAP: Z probe armed/busy')
        if sensor.allow_homing or sensor.allow_probing:
            raise gcmd.error('XL MAP: keep allow_homing=False and allow_probing=False for diagnostic scan')
        self.toolhead = self.printer.lookup_object('toolhead')
        self._running = True
        try:
            axes = self.toolhead.get_status(self.reactor.monotonic()).get('homed_axes','')
            if not all(a in axes for a in 'xy'):
                gcmd.respond_info('XL MAP: homing XY automatically (G28 X Y), Z untouched')
                self.gcode.run_script_from_command('G28 X Y')
                self.toolhead.wait_moves()
                axes = self.toolhead.get_status(self.reactor.monotonic()).get('homed_axes','')
                if not all(a in axes for a in 'xy'):
                    raise gcmd.error('XL MAP: XY homing failed')
            archive, report = self._run(gcmd, sensor)
            self._last_path = str(archive)
            for line in report:
                gcmd.respond_info(line)
            gcmd.respond_info('XL MAP READY: %s (copy this single ZIP from Pi)' % archive)
        finally:
            self._running = False

    def cmd_XL_TENSION_MAP_STATUS(self, gcmd):
        gcmd.respond_info('XL MAP: %s' % (self._last_path or 'No completed scan in this Klipper session'))


def load_config(config):
    return XLMap(config)
