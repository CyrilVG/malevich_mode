import importlib.util
from pathlib import Path
import shutil
import tempfile
import unittest
import sys

BASE=Path(__file__).resolve().parents[1]

def load(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj

m=load(BASE/'malevich_xl_tension_map.py','mapmod')
inst=load(BASE/'install.py','instmod')

class Reactor:
    def __init__(self):self.t=10.
    def monotonic(self):return self.t
    def pause(self, t):
        self.t=t
        if hasattr(self, 'sensor'):
            self.sensor.generate(t)

class MCU:
    def __init__(self,r):self.r=r
    def estimated_print_time(self, t):return t

class Sensor:
    def __init__(self,r,head):
        from collections import deque
        self.r=r;self.head=head;self.vref=3.3;self.rate_hz=250
        self.samples=deque(maxlen=256);self._mcu=MCU(r)
        self.raw_min_v=.2;self.raw_max_v=3.27
        self.tare_window_s=.24;self.park_max_noise_mv=150;self.threshold_mv=200
        self._probe_active=False;self._home_prepared=False;self._arm_expires=0
        self.allow_homing=False;self.allow_probing=False
        self.last_t=0
        r.sensor=self
        self.generate(r.t)
    def generate(self,t):
        p=self.head.pos
        voltage=1.50+(p[0]+10)*.00010+(p[1]-100)*.000035
        start=int(self.last_t*250)+1
        end=int(t*250)
        for tick in range(start,end+1):
            self.samples.append((tick/250.,(voltage+.00015*((tick%5)-2))/self.vref))
        self.last_t=t
    def _read_stable_idle(self, limit):
        arr=[v for t,v in self.samples if self.r.t-t<=.24]
        return (sum(arr)/len(arr), .002/3.3, self.r.t)

class Head:
    def __init__(self,r):self.r=r;self.pos=[0.,0.,50.,0.];self.z0=self.pos[2];self.homed='xy'
    def get_position(self):return list(self.pos)
    def manual_move(self,p,s):
        assert p[2]==self.z0, 'Z must stay fixed'
        self.pos=list(p)
        self.r.pause(self.r.t+.01)
    def wait_moves(self):pass
    def get_status(self,t):return {'homed_axes':self.homed}

class Gcmd:
    def __init__(self):self.lines=[]
    def respond_info(self,s):self.lines.append(s)
    def get_int(self,k,default):return 1
    def error(self,s):return RuntimeError(s)

class TestMap(unittest.TestCase):
    def test_grid(self):
        pts=m._snake()
        self.assertEqual(len(pts),49)
        self.assertEqual(len(set(pts)),49)
        self.assertEqual(pts[0],(20.,20.))
    def test_complete_scan(self):
        r=Reactor();h=Head(r);sensor=Sensor(r,h)
        t=m.XLMap.__new__(m.XLMap)
        t.reactor=r;t.printer=type('P',(),{'command_error':RuntimeError})()
        t.toolhead=h;t.scan_speed=60.;t.settle=.7;t.sample_window=.15;t.threshold_mv=200.
        with tempfile.TemporaryDirectory() as d:
            t.outdir=d
            archive,report=t._run(Gcmd(),sensor)
            self.assertTrue(archive.is_file())
            self.assertEqual(h.pos[2],50.)
            import zipfile,csv
            with zipfile.ZipFile(archive) as z:
                self.assertEqual(len(z.read('raw_readings.csv').decode().splitlines()),295)
                self.assertEqual(len(z.read('xy_tension_map.csv').decode().splitlines()),50)
                self.assertIn('svg',z.read('xy_tension_map.svg').decode())
            self.assertGreater(len(report),4)

class TestInstall(unittest.TestCase):
    def test_install_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            h=Path(d)
            extra=h/'klipper/klippy/extras';extra.mkdir(parents=True)
            cfg=h/'printer_data/config';cfg.mkdir(parents=True)
            (extra/'malevich_xl_z_probe.py').write_text('_read_stable_idle\n_adc_callback\npark_max_noise_mv\n')
            (cfg/'xl_z_probe.cfg').write_text('[malevich_xl_z_probe]\nallow_homing: False\nallow_probing: False\n')
            p=cfg/'printer.cfg';p.write_text('[mcu]\nserial: test\n')
            backup=inst.install(h)
            self.assertIn(inst.INCLUDE,p.read_text())
            self.assertTrue((extra/inst.MODULE).exists())
            inst.rollback(h,backup)
            self.assertEqual(p.read_text(),'[mcu]\nserial: test\n')
            self.assertFalse((extra/inst.MODULE).exists())
    def test_probing_enabled_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            h=Path(d); extra=h/'klipper/klippy/extras';extra.mkdir(parents=True)
            cfg=h/'printer_data/config';cfg.mkdir(parents=True)
            (extra/'malevich_xl_z_probe.py').write_text('_read_stable_idle\n_adc_callback\npark_max_noise_mv')
            (cfg/'xl_z_probe.cfg').write_text('allow_homing: True\nallow_probing: False\n')
            (cfg/'printer.cfg').write_text('abc\n')
            with self.assertRaises(RuntimeError):inst.check(h)

if __name__=='__main__':unittest.main()
