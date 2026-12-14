#!/usr/bin/env python3
"""Conservative Malevich XL Klipper addon installer.

Only the extras module is installed. Does not flash, restart, or move hardware.
No config or macros are silently modified. Backup and rollback are available.
"""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from datetime import datetime

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'payload/malevich_xl_z_probe.py'
KNOWN_MARKERS = ('# XL_PREHOME_CLEAR_AND_PROBE_XY_FIX_V3',
                 '# XL_DUAL_STAGE_STANDARD_PROBE_V1',
                 '# XL_TWO_STAGE_Z_HOME_V1')

def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def inspect(home, klipper_dir=None, config_dir=None):
    kdir = klipper_dir or (home/'klipper')
    cdir = config_dir or (home/'printer_data/config')
    extras = kdir/'klippy/extras'
    dst = extras/'malevich_xl_z_probe.py'
    messages = []
    required = {
        'Klipper extras directory': extras,
        'Klipper analog trigger support': extras/'trigger_analog.py',
        'Klipper probe helper': extras/'probe.py',
        'Klipper core mcu.py': kdir/'klippy/mcu.py',
        'printer.cfg': cdir/'printer.cfg',
    }
    for name, path in required.items():
        print(('[OK] ' if path.exists() else '[MISSING] ') + name+': '+str(path))
        if not path.is_file() and name != 'Klipper extras directory':
            messages.append('Missing: '+str(path))
        if name == 'Klipper extras directory' and not path.is_dir():
            messages.append('Missing directory: '+str(path))
    if dst.exists():
        text = dst.read_text(errors='replace')
        print('[INFO] Current module '+str(dst)+' SHA256 '+checksum(dst))
        if not all(m in text for m in KNOWN_MARKERS):
            print('[WARN] Existing module differs; --replace-unknown required to install')
    else:
        print('[INFO] Module does not yet exist')
    if cdir.exists():
        sections=[]
        for p in cdir.glob('*.cfg'):
            try:
                s=p.read_text(errors='replace')
            except OSError:continue
            for i,line in enumerate(s.splitlines(),1):
                if line.strip().lower() in ('[gcode_macro g28]', '[homing_override]',
                                            '[malevich_xl_z_probe]'):
                    sections.append((p.name,i,line.strip()))
        for name,line,section in sections:
            print(f'[INFO] {name}:{line} {section}')
        if len([v for v in sections if v[2].lower()=='[gcode_macro g28]'])>1:
            messages.append('Duplicate [gcode_macro G28] among config files')
        if len([v for v in sections if v[2].lower()=='[malevich_xl_z_probe]'])>1:
            messages.append('Duplicate [malevich_xl_z_probe] among config files')
    if SOURCE.is_file():
        ast.parse(SOURCE.read_text())
        print('[OK] bundled module syntax and SHA256: '+checksum(SOURCE))
    else:messages.append('Bundled source file missing')
    return dst, cdir, messages

def atomic_copy(src,dest):
    mode=dest.stat().st_mode&0o777 if dest.exists() else 0o644
    fd,tmp=tempfile.mkstemp(dir=dest.parent,prefix='.malevich-module-')
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(src.read_bytes());f.flush();os.fsync(f.fileno())
        os.chmod(tmp,mode)
        os.replace(tmp,dest)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=('check','install','rollback'))
    p.add_argument('--home',type=Path,default=Path('/home/pi'))
    p.add_argument('--klipper-dir',type=Path)
    p.add_argument('--config-dir',type=Path)
    p.add_argument('--ack-hardware',action='store_true',help='I verified the exact board/axes/ADC and accepted the physical risks')
    p.add_argument('--replace-unknown',action='store_true',help='Explicitly overwrite a different local probe module (backup made)')
    p.add_argument('--manifest',type=Path,help='Manifest path for rollback')
    a=p.parse_args()
    if a.action=='rollback':
        if a.manifest is None:
            p.error('rollback requires --manifest from the install output')
        manifest=a.manifest.resolve()
        meta=json.loads(manifest.read_text())
        dst=Path(meta['destination'])
        if dst.name!='malevich_xl_z_probe.py':
            raise SystemExit('Refuse rollback: unexpected destination')
        previous=meta['previous']
        if previous is None:
            if dst.exists():
                if checksum(dst)!=meta['installed_sha256']:
                    raise SystemExit('Target modified since install; not removing')
                dst.unlink();print('Removed installed module',dst)
        else:
            old=manifest.parent/previous
            if not old.is_file() or checksum(old)!=meta['previous_sha256']:
                raise SystemExit('Backup missing or checksum mismatch')
            if dst.exists() and checksum(dst)!=meta['installed_sha256']:
                raise SystemExit('Target modified since install; not overwriting')
            atomic_copy(old,dst);print('Restored',dst)
        print('Restart Klipper service when safe: sudo systemctl restart klipper')
        return
    home=a.home.expanduser().resolve()
    dst,cdir,issues=inspect(home,a.klipper_dir,a.config_dir)
    if a.action=='check':
        print('\nPreflight:', 'PASSED for host files' if not issues else 'FAILED')
        for x in issues:print(' - '+x)
        print('Manual hardware/config validation is ALWAYS required.')
        return 1 if issues else 0
    if issues:
        raise SystemExit('INSTALL REFUSED: '+ '; '.join(issues))
    if not a.ack_hardware:
        raise SystemExit('INSTALL REFUSED: --ack-hardware required; read README_RU.md')
    if dst.is_symlink():
        raise SystemExit('INSTALL REFUSED: target is symlink')
    if dst.exists() and checksum(dst)==checksum(SOURCE):
        print('Already installed. Nothing changed.');return
    if dst.exists() and not all(x in dst.read_text(errors='replace') for x in KNOWN_MARKERS) and not a.replace_unknown:
        raise SystemExit('INSTALL REFUSED: existing local module is different; inspect first, then --replace-unknown')
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder=cdir/'.malevich_xl_release_backups'/stamp
    folder.mkdir(parents=True,exist_ok=False)
    old=None
    if dst.exists():
        old='malevich_xl_z_probe.py.previous'
        shutil.copy2(dst,folder/old)
    meta={'schema':1,'destination':str(dst),'previous':old,
          'previous_sha256':checksum(folder/old) if old else None,
          'installed_sha256':checksum(SOURCE),
          'timestamp':stamp,
          'version':'v0.5.0-rc1'}
    (folder/'manifest.json').write_text(json.dumps(meta,indent=2,ensure_ascii=False)+'\n')
    try:
        atomic_copy(SOURCE,dst)
        if checksum(dst)!=checksum(SOURCE):raise IOError('Hash mismatch after installation')
    except Exception:
        if old:atomic_copy(folder/old,dst)
        elif dst.exists():dst.unlink()
        raise
    print('Installed',dst)
    print('Backup manifest',folder/'manifest.json')
    print('Not modified: printer.cfg, macros.cfg, xl_z_probe.cfg, MCU firmware')
    print('Review example configs. Then fully restart host Python service: sudo systemctl restart klipper')

if __name__=='__main__':
    try:
        sys.exit(main() or 0)
    except (OSError, ValueError, SyntaxError, json.JSONDecodeError) as e:
        print('ERROR:',e,file=sys.stderr)
        sys.exit(2)
