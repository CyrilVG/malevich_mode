# Malevich XL - guard against DIAG glitches during first sensorless homing.
# Targets the *existing* Klipper G28/G28.1 XY MCU endstops.
# Does not change Z homing, drivers, or MCU firmware.
import logging

class MalevichXLDiagGuard:
    NAME = 'malevich_xl_diag_guard'
    XY_NAMES = ('stepper_x', 'stepper_y')

    def __init__(self, config):
        self.printer = config.get_printer()
        self.preenable_xye = config.getboolean('preenable_xye', True)
        self.preenable_settle_ms = config.getint('preenable_settle_ms', 350,
                                                 minval=0, maxval=3000)
        self.printer.register_event_handler(
            'homing:home_rails_begin', self._pre_enable)
        self.settle_ms = config.getint('settle_ms', 350, minval=0, maxval=3000)
        self.idle_samples = config.getint('idle_samples', 5, minval=2, maxval=30)
        self.sample_interval_ms = config.getint('sample_interval_ms', 50,
                                                minval=5, maxval=500)
        self.stable_timeout_s = config.getfloat('stable_timeout_s', 2.0,
                                               above=0., maxval=20.)
        self.filter_sample_us = config.getint('filter_sample_us', 100,
                                              minval=15, maxval=1000)
        self.filter_count = config.getint('filter_count', 8, minval=4, maxval=32)
        self.min_travel_mm = config.getfloat('min_travel_mm', 0.5,
                                            minval=0., maxval=10.)
        self.diag_stats = {'passes': 0, 'prearm_blocks': 0,
                      'transients': 0, 'short_moves': 0}
        self.printer.lookup_object('gcode').register_command(
            'XL_DIAG_GUARD_STATUS', self.cmd_status,
            desc='Show Malevich XL X/Y DIAG pre-arm guard status')

    def _pre_enable(self, homing_state, rails):
        if not self.preenable_xye:
            return
        rail_names = [rail.get_name() for rail in rails]
        if not any(n in self.XY_NAMES for n in rail_names):
            return
        # Called from Homing._do_home_rails before homing_move_begin.
        # Enable X/Y/E and let async TMC _do_enable UART init finish
        # while StallGuard is still disabled. No physical motion.
        se = self.printer.lookup_object('stepper_enable')
        se.set_motors_enable(['stepper_x', 'stepper_y', 'extruder'], True)
        th = self.printer.lookup_object('toolhead')
        th.dwell(self.preenable_settle_ms / 1000.)
        th.wait_moves()
        # Read real CHOPCONF from all three drivers after the async
        # enable callbacks. The first G28 must not use an OFF driver.
        toff = {}
        for stepper in ('stepper_x', 'stepper_y', 'extruder'):
            driver = self.printer.lookup_object('tmc2209 ' + stepper)
            chopconf = driver.mcu_tmc.get_register('CHOPCONF')
            toff[stepper] = chopconf & 0x0f
        logging.info('XL DIAG GUARD: driver TOFF after pre-enable: %s',
                     ', '.join('%s=%d' % p for p in toff.items()))
        disabled = [name for name, value in toff.items() if value == 0]
        if disabled:
            raise self.printer.command_error(
                'XL DIAG GUARD: TMC driver still disabled after enable: %s'
                ' (CHOPCONF.TOFF=0). Homing blocked.'
                % ', '.join(disabled))
        logging.info('XL DIAG GUARD: pre-enabled X/Y/E before StallGuard %s',
                     ','.join(rail_names))

    def _xy_endstops(self, hmove):
        return [(endstop, name) for endstop, name in hmove.endstops
                if name in self.XY_NAMES]

    def before_arm(self, hmove):
        targets = self._xy_endstops(hmove)
        if not targets:
            return
        # This is deliberately called *after* homing_move_begin event handlers,
        # including TMCVirtualPinHelper's synchronous StallGuard UART writes,
        # and *before* MCU_endstop.home_start().
        th = hmove.toolhead
        reactor = self.printer.get_reactor()
        th.dwell(self.settle_ms / 1000.)
        th.wait_moves()
        deadline = reactor.monotonic() + self.stable_timeout_s
        good = 0
        transitions = 0
        last = None
        while good < self.idle_samples:
            # Query via actual configured endstop object (no PB1 tare needed).
            pt = th.get_last_move_time()
            states = [(name, bool(ep.query_endstop(pt))) for ep, name in targets]
            active = [name for name, value in states if value]
            if active:
                good = 0
                transitions += 1
                last = ', '.join(active)
            else:
                good += 1
            if good >= self.idle_samples:
                break
            now = reactor.monotonic()
            if now >= deadline:
                self.diag_stats['prearm_blocks'] += 1
                msg = ('XL DIAG GUARD: X/Y DIAG remains active before homing '
                       '(last=%s). Homing NOT armed; check shared X/Y/E DIAG.'
                       % (last or 'intermittent'))
                logging.warning(msg)
                raise self.printer.command_error(msg)
            reactor.pause(min(now + self.sample_interval_ms / 1000., deadline))
        if transitions:
            self.diag_stats['transients'] += transitions
            logging.warning('XL DIAG GUARD: %d transient active samples '
                            'before homing %s', transitions,
                            ','.join(name for ep, name in targets))
        self.diag_stats['passes'] += 1
        logging.info('XL DIAG GUARD: pre-arm line open (%d checks), axis=%s',
                     good, ','.join(name for ep, name in targets))

    def sample_config(self, name, default_time, default_count):
        if name not in self.XY_NAMES:
            return default_time, default_count
        # 0.1ms * 8 = 0.8ms sustained trigger (stock: 15us * 4).
        return self.filter_sample_us / 1_000_000., self.filter_count

    def after_homing_move(self, hmove):
        targets = self._xy_endstops(hmove)
        if not targets:
            return
        travels = []
        for sp in hmove.stepper_positions:
            if sp.trig_pos is None:
                continue
            step_dist = sp.stepper.get_step_dist()
            travels.append((sp.stepper_name,
                            abs(sp.trig_pos - sp.start_pos) * step_dist))
        if not travels:
            return
        # In CoreXY both X and Y motor positions change for any XY movement.
        # Averaging them estimates the commanded-axis travel in mm.
        avg = sum(mm for n, mm in travels) / len(travels)
        names = ','.join(name for ep, name in targets)
        logging.info('XL DIAG GUARD: endstop=%s triggered after %.3f mm '
                     '(per-motor=%s)', names, avg,
                     ', '.join('%s:%.3f' % (n, mm) for n, mm in travels))
        if avg < self.min_travel_mm:
            self.diag_stats['short_moves'] += 1
            msg = ('XL DIAG GUARD: %s triggered after only %.3f mm '
                   '(minimum %.3f mm); rejecting suspicious home '
                   'instead of assigning false zero.'
                   % (names, avg, self.min_travel_mm))
            logging.warning(msg)
            raise self.printer.command_error(msg)

    def cmd_status(self, gcmd):
        gcmd.respond_info('XL DIAG GUARD active: XYE preenable=%s/%dms; prearm settle=%dms, '
                          'idle=%d samples, debounce=%dus x %d, '
                          'minimum travel=%.2fmm; passes=%d blocks=%d '
                          'transients=%d short_moves=%d'
                          % (self.preenable_xye, self.preenable_settle_ms,
                             self.settle_ms, self.idle_samples,
                             self.filter_sample_us, self.filter_count,
                             self.min_travel_mm, self.diag_stats['passes'],
                             self.diag_stats['prearm_blocks'],
                             self.diag_stats['transients'],
                             self.diag_stats['short_moves']))

def load_config(config):
    return MalevichXLDiagGuard(config)
