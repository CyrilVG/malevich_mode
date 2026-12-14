#!/usr/bin/env python3
"""Parse Fluidd console output of two tension-map runs; stdlib only."""
import csv
import html
import re
import statistics as st
import sys
from pathlib import Path
from make_scans import XS, YS, snake_points

TARE = re.compile(r'XL PARK TARE:\s*([0-9.]+) V,\s*p05-p95\s*([0-9.]+) mV')
COMPARE = re.compile(r'XL PARK COMPARE:\s*parked\s*([0-9.]+) V,\s*here\s*([0-9.]+) V,\s*delta\s*([+-]?[0-9.]+) mV')


def read_run(path, order):
    content = Path(path).read_text(encoding='utf-8-sig')
    # Use last tare as the exact run anchor. Only output following this tare is accepted.
    tares = list(TARE.finditer(content))
    if not tares:
        raise ValueError(f'{path}: no XL PARK TARE command output found')
    tail = content[tares[-1].end():]
    samples = [float(m.group(3)) for m in COMPARE.finditer(tail)]
    wanted = len(order)*3+3
    if len(samples) != wanted:
        raise ValueError(f'{path}: {len(samples)} values, expected {wanted} '
                         '(49 grid positions x 3 readings + 3 park-end readings). '
                         'Copy one complete console scan, without any later XL_Z_PARK_TARE.')
    pts = {}
    for i, xy in enumerate(order):
        vals = samples[3*i:3*i+3]
        pts[xy] = {'delta': st.median(vals), 'range': max(vals)-min(vals)}
    return {'tare_v': float(tares[-1].group(1)),
            'tare_noise_mv': float(tares[-1].group(2)),
            'points': pts, 'drift_mv': st.median(samples[-3:])}


def color(value, ceiling):
    # interpolated diverging palette blue-white-red
    r = max(-1., min(1., value/ceiling))
    if r >= 0:
        base = (255, 247, 244)
        end = (188, 24, 43)
        t = r
    else:
        base = (248, 250, 255)
        end = (18, 74, 167)
        t = -r
    return '#%02x%02x%02x' % tuple(round(a + (b-a)*t) for a,b in zip(base,end))


def svg(rows, key, output, title, ceiling, unit='mV'):
    by_xy = {(int(r['x_mm']),int(r['y_mm'])): r for r in rows}
    cell, side, top = 85, 70, 95
    width = side*2 + len(XS)*cell
    height = top + 70 + len(YS)*cell
    body = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<rect width="100%" height="100%" fill="white"/>',
            f'<text x="{width//2}" y="37" font-size="20" text-anchor="middle" font-family="Arial">{html.escape(title)}</text>',
            f'<text x="{width//2}" y="62" font-size="12" text-anchor="middle" font-family="Arial">X →; Y ↑; {unit}. Measurements at Z clear of glass.</text>']
    for ix,x in enumerate(XS):
        xx = side+ix*cell
        body.append(f'<text x="{xx+cell//2}" y="{top+10}" text-anchor="middle" font-size="12" font-family="Arial">{x}</text>')
    for iy,y in enumerate(reversed(YS)):
        yy=top+24+iy*cell
        body.append(f'<text x="{side-14}" y="{yy+cell//2+4}" text-anchor="end" font-size="12" font-family="Arial">{y}</text>')
        for ix,x in enumerate(XS):
            v=float(by_xy[(x,y)][key]); xx=side+ix*cell
            body.append(f'<rect x="{xx}" y="{yy}" width="{cell-2}" height="{cell-2}" rx="6" fill="{color(v,ceiling)}" stroke="#dddddd"/>')
            body.append(f'<text x="{xx+cell/2}" y="{yy+cell/2+5}" font-size="13" font-weight="bold" text-anchor="middle" font-family="Arial" fill="black">{v:+.0f}</text>')
    body.append('</svg>')
    Path(output).write_text('\n'.join(body), encoding='utf-8')


def main():
    if len(sys.argv) not in (3,4):
        print('Usage: python3 analyze_map.py forward.log reverse.log [output_dir]',file=sys.stderr)
        return 2
    forward_order=snake_points()
    f=read_run(sys.argv[1], forward_order)
    b=read_run(sys.argv[2], list(reversed(forward_order)))
    out=Path(sys.argv[3] if len(sys.argv)==4 else 'xl_map_results')
    out.mkdir(parents=True, exist_ok=True)
    rows=[]
    for y in YS:
        for x in XS:
            fp=f['points'][(x,y)]; bp=b['points'][(x,y)]
            d=(fp['delta']+bp['delta'])/2
            rows.append({'x_mm':x,'y_mm':y,
                         'forward_delta_mv': round(fp['delta'],2),
                         'reverse_delta_mv': round(bp['delta'],2),
                         'map_delta_mv': round(d,2),
                         'hysteresis_mv': round(abs(fp['delta']-bp['delta']),2),
                         'forward_repeat_range_mv': round(fp['range'],2),
                         'reverse_repeat_range_mv':round(bp['range'],2),
                         'uncorrected_margin_mv':round(200-d,2)})
    with (out/'xy_tension_map.csv').open('w',newline='',encoding='utf-8') as file:
        writer=csv.DictWriter(file,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    svg(rows,'map_delta_mv',out/'xy_tension_map.svg','PICASO XL · XY tension ΔV',225)
    svg(rows,'hysteresis_mv',out/'xy_hysteresis.svg','PICASO XL · Forward/reverse disagreement',100)
    err=max(r['hysteresis_mv'] for r in rows)
    spreads=max(max(r['forward_repeat_range_mv'],r['reverse_repeat_range_mv']) for r in rows)
    max_shift=max(r['map_delta_mv'] for r in rows)
    report=[
        'PICASO XL · XY tension map — DIAGNOSTIC ONLY',
        f'Forward park idle {f["tare_v"]:.5f} V, noise {f["tare_noise_mv"]:.1f} mV p05-p95, end drift {f["drift_mv"]:+.1f} mV',
        f'Reverse park idle {b["tare_v"]:.5f} V, noise {b["tare_noise_mv"]:.1f} mV p05-p95, end drift {b["drift_mv"]:+.1f} mV',
        f'Max forward/reverse disagreement: {err:.1f} mV',
        f'Max three-measurement spread at any point: {spreads:.1f} mV',
        f'Largest positive XY shift: {max_shift:+.1f} mV (without compensation margin: {200-max_shift:.1f} mV)',
        '',
        'This does NOT activate compensation or permit Z probing.',
        'XY map is only useful if hysteresis, thermal drift and Z-dependence are small or compensated.',
        'Review the heatmaps before attempting any real probe trigger.',
    ]
    (out/'report.txt').write_text('\n'.join(report)+'\n',encoding='utf-8')
    print('\n'.join(report))
    print(f'Files: {out}/xy_tension_map.csv, xy_tension_map.svg, xy_hysteresis.svg, report.txt')
    if err>35 or abs(f['drift_mv'])>25 or abs(b['drift_mv'])>25 or spreads>35:
        print('WARNING: repeatability/drift exceeds exploratory limits; do NOT trust a static map.')
    return 0

if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError) as exc:
        print(f'ERROR: {exc}',file=sys.stderr)
        sys.exit(1)
