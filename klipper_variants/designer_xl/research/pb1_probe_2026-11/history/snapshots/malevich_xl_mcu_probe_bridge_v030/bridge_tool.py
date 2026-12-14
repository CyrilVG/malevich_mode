#!/usr/bin/env python3
"""Conservative installer for the *exact* PICASO XL module supplied on 2026-11-12.
No cfg editing, firmware writes, service restarts, or hardware motions.
"""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile

ROOT = Path(__file__).resolve().parent
PATCH = ROOT / 'payload' / 'malevich_xl_z_probe.py'
LEGACY_SHA = '5bee1e0d239f85e62c46bf221cc708fec44b00d7d604f8fe927c14fe98475060'
BACKUP_ROOT = Path.home() / 'malevich-xl-mcu-probe-bridge-backups'

def sha256(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def paths(home):
    return (home / 'klipper/klippy/extras/malevich_xl_z_probe.py',
            home / 'printer_data/config',
            home / 'klipper/klippy/extras')

def do_check(home):
    target, cfg, extras = paths(home)
    print('MCU Probe bridge: read-only preflight')
    print('Target:', target)
    if not target.is_file():
        raise RuntimeError('Original module missing')
    got = sha256(target)
    print('Current hash:', got)
    print('Legacy hash: ', LEGACY_SHA)
    print('Patch hash:  ', sha256(PATCH))
    print('Original match:', got == LEGACY_SHA)
    print('Already patched:', got == sha256(PATCH))
    print('Config exists:', cfg.exists())
    for f in ('trigger_analog.py', 'probe.py', 'homing.py',
              'malevich_xl_force_cal.py', 'malevich_xl_diag_guard.py'):
        print(f, 'OK' if (extras/f).exists() else 'MISSING')
    if not (extras/'trigger_analog.py').exists():
        print('STOP: trigger_analog.py not found, firmware path cannot be checked')
    print('No files changed. Firmware and service untouched.')

def install(home):
    target, cfg, extras = paths(home)
    if target.is_symlink() or not target.is_file():
        raise RuntimeError('Refusing symlink or missing module')
    actual = sha256(target)
    if actual != LEGACY_SHA:
        raise RuntimeError('Refusing overwrite: current module does not match supplied original; SHA256='+actual)
    if not cfg.is_dir():
        raise RuntimeError('Config directory not found')
    if not (extras/'trigger_analog.py').is_file():
        raise RuntimeError('trigger_analog.py missing, abort')
    BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = BACKUP_ROOT/stamp
    backup.mkdir(mode=0o700)
    shutil.copy2(target, backup / 'malevich_xl_z_probe.py.original')
    with tarfile.open(backup/'config_before.tar.gz', 'w:gz') as t:
        t.add(cfg, arcname='config', recursive=True)
    for f in ('probe.py','homing.py','trigger_analog.py','malevich_xl_force_cal.py',
              'malevich_xl_diag_guard.py'):
        p=extras/f
        if p.is_file(): shutil.copy2(p,backup/f)
    meta={'original_sha256':actual,'patched_sha256':sha256(PATCH),'target':str(target)}
    (backup/'manifest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2)+'\n')
    tmp=target.with_name(target.name+'.bridge-new')
    if tmp.exists():
        raise RuntimeError('Temporary target already exists: '+str(tmp))
    try:
        shutil.copy2(PATCH,tmp)
        os.replace(tmp,target)
    finally:
        if tmp.exists(): tmp.unlink()
    if sha256(target) != meta['patched_sha256']:
        raise RuntimeError('Install verification failed; restore from '+str(backup))
    print('Bridge code copied; no change to cfg, Klipper service, MCU firmware.')
    print('Backup:', backup)
    print('Now inspect/edit xl_z_probe.cfg, do not RESTART until resolved G28 duplicates.')

def rollback(folder, home):
    folder=folder.expanduser().resolve()
    target, _, _=paths(home)
    meta=json.loads((folder/'manifest.json').read_text())
    if str(target) != meta['target']:
        raise RuntimeError('Target mismatch')
    if not target.is_file() or sha256(target)!=meta['patched_sha256']:
        raise RuntimeError('Refusing rollback: current target differs from patch (preserving new changes)')
    original=folder/'malevich_xl_z_probe.py.original'
    if sha256(original)!=meta['original_sha256']:
        raise RuntimeError('Original backup checksum mismatch')
    tmp=target.with_name(target.name+'.restore-new')
    if tmp.exists():
        raise RuntimeError('Temporary target exists')
    try:
        shutil.copy2(original,tmp)
        os.replace(tmp,target)
    finally:
        if tmp.exists(): tmp.unlink()
    print('Python module restored:', target)
    print('CONFIG NOT RESTORED automatically; revert bridge options in xl_z_probe.cfg manually.')
    print('No service restarts.')

def main():
    p=argparse.ArgumentParser()
    p.add_argument('command',choices=['check','install','rollback'])
    p.add_argument('backup_dir',nargs='?')
    p.add_argument('--home',type=Path, default=Path.home(),help=argparse.SUPPRESS)
    a=p.parse_args()
    try:
        if a.command=='check': do_check(a.home)
        elif a.command=='install': install(a.home)
        elif a.command=='rollback':
            if not a.backup_dir: p.error('rollback requires backup_dir')
            rollback(Path(a.backup_dir),a.home)
    except (RuntimeError,OSError,ValueError) as e:
        print('ERROR:',e,file=sys.stderr)
        raise SystemExit(1)

if __name__=='__main__':main()
