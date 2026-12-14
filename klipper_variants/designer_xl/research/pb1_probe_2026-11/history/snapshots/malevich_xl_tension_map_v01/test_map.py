import io
import random
import tempfile
import unittest
from pathlib import Path
from make_scans import snake_points, XS, YS, OUT
from analyze_map import read_run, main

class MapTest(unittest.TestCase):
    def test_files_no_z(self):
        for filename in ('xl_map_forward.gcode','xl_map_reverse.gcode'):
            content=(OUT/filename).read_text()
            commands=[line.strip() for line in content.splitlines() if line.strip() and not line.startswith(';')]
            self.assertEqual(commands.count('XL_Z_PARK_TARE'),1)
            self.assertEqual(commands.count('XL_Z_PARK_COMPARE'),150)
            self.assertFalse(any(line.startswith(('G28','PROBE','G1 Z','G0 Z','SET_KINEMATIC_POSITION','XL_Z_ARM','M104','M140')) for line in commands))
    def test_order(self):
        pts=snake_points()
        self.assertEqual(len(pts),49)
        self.assertEqual(pts[0],(20,20))
        self.assertEqual(pts[-1],(300,280))
    def create_log(self, path,order,shift=0):
        lines=[f'// XL PARK TARE: 1.49245 V, p05-p95 8.0 mV; next trigger uses this zero once (max age 300s)']
        for x,y in order:
            delta=(x*0.2 + y*0.1 + shift)
            for jitter in (-1,0,1):
                lines.append(f'// XL PARK COMPARE: parked 1.49245 V, here 1.00000 V, delta {delta+jitter:+.1f} mV; contact threshold +200.0 mV; positive margin 99.0 mV')
        for _ in range(3):
            lines.append('// XL PARK COMPARE: parked 1.49245 V, here 1.49245 V, delta +0.0 mV; contact threshold +200.0 mV; positive margin 200.0 mV')
        path.write_text('\n'.join(lines))
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            forward=tmp/'forward.log'; reverse=tmp/'reverse.log'
            self.create_log(forward,snake_points())
            self.create_log(reverse,list(reversed(snake_points())))
            a=read_run(forward,snake_points())
            b=read_run(reverse,list(reversed(snake_points())))
            self.assertEqual(a['points'][(300,280)]['delta'],88.0)
            self.assertEqual(b['points'][(300,280)]['delta'],88.0)
            self.assertEqual(a['drift_mv'],0.0)
            import sys
            old=list(sys.argv)
            try:
                sys.argv=['analyze_map.py',str(forward),str(reverse),str(tmp/'results')]
                self.assertEqual(main(),0)
            finally:
                sys.argv=old
            for n in ['xy_tension_map.csv','xy_tension_map.svg','xy_hysteresis.svg','report.txt']:
                self.assertTrue((tmp/'results'/n).exists())
            with (tmp/'results/xy_tension_map.csv').open() as table:
                self.assertEqual(sum(1 for _ in table), 50)
    def test_missing_points_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'a.txt'
            p.write_text('// XL PARK TARE: 1.45 V, p05-p95 5.0 mV\n// XL PARK COMPARE: parked 1.4 V, here 1.5 V, delta +100.0 mV')
            with self.assertRaises(ValueError): read_run(p,snake_points())

if __name__ == '__main__': unittest.main()
