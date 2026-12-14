#!/usr/bin/env python3
"""Malevich XL: read-only legacy inspection, full backup, inactive v0.2.2 staging.

This program NEVER changes an active Klipper file, never invokes a service,
and never changes STM32 firmware. The optional G28 fix is a separate script.
"""
import argparse
import datetime as dt
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

INCLUDE_RE = re.compile(r'^\s*\[include\s+([^\]]+)\]\s*(?:#.*)?$', re.I)
SECTION_RE = re.compile(r'^\s*\[([^\]]+)\]\s*(?:#.*)?$', re.I)
EXTRAS = (
    'malevich_xl_z_probe.py', 'malevich_xl_force_cal.py',
    'malevich_xl_inputs.py', 'malevich_xl_diag_guard.py',
    'homing.py', 'probe.py', 'trigger_analog.py',
)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def read(path):
    return path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''


def ctx(home):
    return (home / 'printer_data/config', home / 'klipper/klippy/extras',
            home / 'malevich-xl-probe-review')


def graph(root):
    queue = [root / 'printer.cfg']
    visited, missing = set(), []
    while queue:
        p = queue.pop().resolve()
        if p in visited:
            continue
        visited.add(p)
        if not p.is_file():
            missing.append(f'MISSING: {p}')
            continue
        for line, item in enumerate(read(p).splitlines(), 1):
            m = INCLUDE_RE.match(item)
            if not m:
                continue
            targets = glob.glob(str(p.parent / m.group(1).strip()))
            if not targets:
                missing.append(f'UNRESOLVED: {p}:{line}: {m.group(1)}')
            queue.extend(Path(t) for t in targets)
    return visited, missing


def entries(active):
    for p in sorted(active):
        for n, ln in enumerate(read(p).splitlines(), 1):
            m = SECTION_RE.match(ln)
            if m:
                yield p, n, m.group(1).strip().lower()


def check(home):
    root, extras, _ = ctx(home)
    if not (root/'printer.cfg').is_file():
        raise ValueError(f'printer.cfg missing at {root}')
    active, missing = graph(root)
    if missing:
        print('INCLUDE WARNINGS:')
        for x in missing: print('  ',x)
    print('ACTIVE CFG:', len(active), 'unresolved:', len(missing))
    sections = list(entries(active))
    macros = [(p, n) for p, n, s in sections if s == 'gcode_macro g28']
    print('G28 definitions:', len(macros))
    for p,n in macros: print(f'  {p}:{n}')
    if len(macros) != 1:
        print('BLOCKER: G28 duplicate / missing. Do NOT restart until resolved.')
    else:
        print('G28: one active definition')
    p = extras/'malevich_xl_z_probe.py'
    old = read(p)
    native = 'trigger_analog.MCU_trigger_analog' in old
    print('ACTIVE Z PROBE FILE:', p if p.is_file() else 'MISSING')
    if p.is_file(): print('  sha256:', sha(p))
    print('NATIVE MCU threshold (trigger_analog):', native)
    if not native:
        print('WARNING: installed probe differs from the uploaded MCU implementation')
    for f in ('malevich_xl_force_cal.py','malevich_xl_inputs.py','malevich_xl_diag_guard.py','trigger_analog.py'):
        fpath = extras/f
        print(f'MODULE {f}:', 'exists' if fpath.is_file() else 'not found')
    force = any(s == 'malevich_xl_force_cal' for _,_,s in sections)
    print('FORCE CAL active:', force)
    if force and '._trigger' in read(extras/'malevich_xl_force_cal.py'):
        print('BLOCKER: force-cal depends on old probe._trigger; replacement alone will crash on ready')
    print('MCU/XY FILES PRESERVED: homing.py / malevich_xl_diag_guard.py')
    # Report dangerous legacy settings without changing them.
    for p, _, sec in sections:
        if sec != 'malevich_xl_z_probe':
            continue
        content = read(p)
        m = re.search(r'^\s*\[malevich_xl_z_probe\]\s*$([\s\S]*?)(?=^\s*\[|\Z)', content, re.I|re.M)
        if not m: continue
        values = {}
        for ln in m.group(1).splitlines():
            if ln.lstrip().startswith('#') or ':' not in ln: continue
            key, val = ln.split(':', 1)
            values[key.strip().lower()] = val.split('#')[0].strip()
        for key in ('reference_idle_voltage','max_idle_deviation_mv','threshold_mv',
                    'allow_homing','arm_required','max_test_travel_mm','max_test_speed'):
            print(f'  LEGACY {key}: {values.get(key,"<default>")}')
        try:
            tolerance = float(values.get('max_idle_deviation_mv','80'))
            threshold = float(values.get('threshold_mv','50'))
            if tolerance >= threshold:
                print('SAFETY WARNING: idle tolerance >= contact threshold; '
                      'preloaded nozzle may be accepted during tare')
        except ValueError: pass
        if values.get('allow_homing','false').lower() == 'true' and values.get('arm_required','true').lower() == 'false':
            print('SAFETY WARNING: legacy G28 Z is enabled without one-shot XL_Z_ARM')
    for p, n, s in sections:
        if s in ('malevich_xl_z_probe', 'malevich_xl_force_cal', 'malevich_xl_diag_guard', 'z_tilt'):
            print(f'  ACTIVE SECTION [{s}]: {p}:{n}')
    for p in sorted(active):
        if p.name != 'printer.cfg': continue
        text = read(p)
        m = re.search(r'^\s*\[stepper_z\]\s*$([\s\S]*?)(?=^\s*\[|\Z)', text, re.M | re.I)
        if m:
            for item in m.group(1).splitlines():
                if re.match(r'^\s*(endstop_pin|position_endstop|position_max|homing_speed|homing_positive_dir)\s*:',item,re.I):
                    print('  Z:',item.strip())
    print('\nCONCLUSION: review only. Do not replace active MCU probe with host v0.2.2 automatically.')


def backup(home):
    root, extras, state = ctx(home)
    if not (root / 'printer.cfg').is_file():
        raise ValueError('printer.cfg missing')
    state.mkdir(parents=True,exist_ok=True)
    session = state / ('snapshot-' + dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    session.mkdir(mode=0o700)
    archive = session / 'snapshot.tar.gz'
    inventory = []
    with tarfile.open(archive,'w:gz',dereference=False) as tf:
        for folder, label in [(root,'printer_data/config'),(home/'fluidd-config','fluidd-config')]:
            if folder.exists():
                tf.add(folder,arcname=label,recursive=True)
                inventory.append(str(folder))
        for f in EXTRAS:
            p = extras / f
            if p.is_file() or p.is_symlink():
                tf.add(p,arcname='klipper/klippy/extras/'+f,recursive=False)
                inventory.append(str(p))
        p = home/'klipper/klippy/mcu.py'
        if p.is_file():
            tf.add(p,arcname='klipper/klippy/mcu.py',recursive=False)
            inventory.append(str(p))
    manifest = {'archive':str(archive),'sha256':sha(archive),'paths':inventory,
                'created':dt.datetime.now().isoformat(), 'restoration':'manual only'}
    (session/'manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('BACKUP:',archive)
    print('SHA256:',manifest['sha256'])
    print('No active files changed. Restore is MANUAL, after reviewing current files.')
    return session


def stage(home, bundle):
    root, extras, state = ctx(home)
    if not (root/'printer.cfg').is_file() or not (extras/'malevich_xl_z_probe.py').is_file():
        raise ValueError('Expected Klipper layout not present')
    paths = [bundle/'payload/malevich_xl_z_probe.py',bundle/'payload/xl_z_probe.cfg']
    for p in paths:
        if not p.is_file() or p.is_symlink(): raise ValueError('Missing stage payload: '+str(p))
    backup_session = backup(home)
    # Stage entirely OUTSIDE klipper/klippy/extras and printer_data/config.
    stage_base = home/'malevich-xl-probe-stage'
    if stage_base.is_symlink(): raise ValueError('Refusing symlink stage directory')
    stage_base.mkdir(parents=True,exist_ok=True)
    session = stage_base/('v0.2.2-'+dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    session.mkdir(mode=0o700)
    manifest={'version':'0.2.2','backup':str(backup_session),'files':{}}
    for p in paths:
        target=session / p.name
        shutil.copy2(p,target)
        manifest['files'][p.name]=sha(target)
    (session/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print('STAGED (INACTIVE):',session)
    print('Snapshot:',backup_session)
    print('No active files, Klipper services, homing, or MCU firmware modified.')
    return session


def main():
    ap=argparse.ArgumentParser(description='Malevich XL read-only legacy review + safe staging')
    ap.add_argument('command',choices=['audit','backup','stage'])
    ap.add_argument('--home',type=Path,default=Path.home())
    a=ap.parse_args()
    try:
        home=a.home.expanduser().resolve()
        if a.command=='audit':check(home)
        elif a.command=='backup':backup(home)
        else:stage(home,Path(__file__).resolve().parent)
    except (OSError,ValueError,tarfile.TarError) as ex:
        print('ABORT:',ex,file=sys.stderr)
        return 2
    return 0

if __name__=='__main__':sys.exit(main())
