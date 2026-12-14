#!/usr/bin/env python3
"""Generate non-Z-moving diagnostic G-code using existing XL_Z_PARK_* commands."""
from pathlib import Path

OUT = Path(__file__).resolve().parent
XS = [20, 67, 113, 160, 207, 253, 300]
YS = [20, 63, 107, 150, 193, 237, 280]
REPEATS = 3

def snake_points():
    return [(x, y) for yi, y in enumerate(YS)
            for x in (XS if yi % 2 == 0 else reversed(XS))]

def emit(name, points):
    lines = [
        '; MALEVICH XL: XY TENSION MAP — DIAGNOSTICS ONLY',
        '; !!! NO Z MOVEMENTS; REQUIRES PHYSICAL NOZZLE-TO-BED CLEARANCE',
        '; !!! DO NOT RUN UNTIL XY AXES HOMED AND FREE XY PATH CONFIRMED',
        '; !!! No G28, no SET_KINEMATIC_POSITION, no heaters, no trigger',
        '; Copy complete XL PARK TARE and XL PARK COMPARE output for this pass.',
        'G90',
        'G1 X-10 Y100 F3600',
        'M400',
        'G4 P700',
        'XL_Z_PARK_TARE',
    ]
    for i, (x, y) in enumerate(points, 1):
        lines.extend([
            f'; Point {i:02d}/49 X{x} Y{y}',
            f'G1 X{x} Y{y} F3600',
            'M400',
            'G4 P700',
        ])
        for k in range(REPEATS):
            lines.append('XL_Z_PARK_COMPARE')
            if k != REPEATS-1:
                lines.append('G4 P150')
    lines.extend([
        '; Final return to the same park point to estimate baseline drift',
        'G1 X-10 Y100 F3600', 'M400', 'G4 P700',
        'XL_Z_PARK_COMPARE', 'G4 P150', 'XL_Z_PARK_COMPARE', 'G4 P150',
        'XL_Z_PARK_COMPARE',
        '; END - total 150 XL PARK COMPARE messages expected',
    ])
    path = OUT/name
    path.write_text('\n'.join(lines)+'\n', encoding='utf-8')
    return path

def main():
    pts = snake_points()
    emit('xl_map_forward.gcode', pts)
    emit('xl_map_reverse.gcode', list(reversed(pts)))
    print('Wrote forward and reverse scans; 49 points, 3 readings each, 3 park-end readings each.')

if __name__ == '__main__':
    main()
