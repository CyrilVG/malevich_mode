#!/usr/bin/env python3
"""Install additive diagnostic companion. Does not change probe module or macros."""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parent
MOD=ROOT/'payload/malevich_xl_z_range_force.py'
CFG=ROOT/'payload/xl_z_range_force.cfg'
INCLUDE='[include xl_z_range_force.cfg]'


def digest(data):return hashlib.sha256(data).hexdigest()


def where(home):
    return {
        'module':home/'klipper/klippy/extras/malevich_xl_z_range_force.py',
        'cfg':home/'printer_data/config/xl_z_range_force.cfg',
        'printer':home/'printer_data/config/printer.cfg',
        'probe':home/'klipper/klippy/extras/malevich_xl_z_probe.py',
    }


def validate(home):
    p=where(home)
    if not p['probe'].is_file() or p['probe'].is_symlink():
        raise RuntimeError('MCU probe module not found (need installed v0.3.3)')
    text=p['probe'].read_text('utf-8')
    if 'v0.3.3' not in text or "class MalevichXLZProbe" not in text:
        raise RuntimeError('Unexpected MCU probe version; need v0.3.3')
    if not p['printer'].is_file() or p['printer'].is_symlink():
        raise RuntimeError('printer.cfg missing/symlink')
    source=p['printer'].read_text('utf-8')
    if not re.search(r'^\s*\[include\s+xl_z_probe\.cfg\s*\]',source,re.M|re.I):
        raise RuntimeError('xl_z_probe.cfg include not found in printer.cfg')
    if len(re.findall(r'^\s*\[include\s+xl_z_range_force\.cfg\s*\]',source,re.M|re.I))>1:
        raise RuntimeError('Duplicate range/force include')
    if not re.search(r'^\s*\[include\s+xl_z_range_force\.cfg\s*\]',source,re.M|re.I):
        source=source.rstrip('\r\n')+'\n'+INCLUDE+'\n'
    new={'module':MOD.read_bytes(),'cfg':CFG.read_bytes(),
         'printer':source.encode('utf-8')}
    for k in ('module','cfg'):
        if p[k].is_symlink():raise RuntimeError('Refusing symlink: '+str(p[k]))
        if p[k].exists() and p[k].read_bytes()!=new[k]:
            raise RuntimeError('Existing '+str(p[k])+' differs: refusing overwrite')
    return p,new


def atomic(path,data):
    t=path.with_name(path.name+'.rangeforce_tmp')
    if t.exists():raise RuntimeError('Temp exists: '+str(t))
    try:
        with t.open('wb') as fp:fp.write(data);fp.flush();os.fsync(fp.fileno())
        if path.exists():shutil.copymode(path,t)
        os.replace(t,path)
    finally:
        if t.exists():t.unlink()


def install(home):
    paths,new=validate(home)
    changes=[k for k in new if not paths[k].exists() or paths[k].read_bytes()!=new[k]]
    if not changes:
        print('XL RANGE/FORCE: already installed. No changes.');return None
    backup=home/'malevich-xl-rangeforce-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup.mkdir(parents=True,exist_ok=False,mode=0o700)
    manifest=[]
    for k in changes:
        old=paths[k].read_bytes() if paths[k].exists() else None
        if old is not None:(backup/('before_'+k)).write_bytes(old)
        manifest.append({'kind':k,'path':str(paths[k]),'old_sha':digest(old) if old is not None else None,
                         'new_sha':digest(new[k]),'backup':'before_'+k if old is not None else None})
    (backup/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    done=[]
    try:
        for k in changes:
            atomic(paths[k],new[k]);done.append(k)
    except Exception:
        for k in reversed(done):
            item=next(e for e in manifest if e['kind']==k)
            if paths[k].exists() and digest(paths[k].read_bytes())==item['new_sha']:
                if item['backup']:atomic(paths[k],(backup/item['backup']).read_bytes())
                else:paths[k].unlink()
        raise
    print('Installed XL RANGE/FORCE diagnostic v0.3.4: '+', '.join(changes))
    print('BACKUP: '+str(backup))
    print('NO Z move, no MCU flashing; restart Klipper separately')
    return backup


def rollback(folder):
    items=json.loads((folder/'manifest.json').read_text('utf-8'))
    planned=[]
    for e in items:
        p=Path(e['path'])
        if p.is_symlink() or not p.is_file() or digest(p.read_bytes())!=e['new_sha']:
            raise RuntimeError('File changed: refusing rollback: '+str(p))
        before=(folder/e['backup']).read_bytes() if e['backup'] else None
        if before is not None and digest(before)!=e['old_sha']:
            raise RuntimeError('Backup damaged: '+str(p))
        planned.append((p,before))
    for p,b in planned:
        if b is None:p.unlink()
        else:atomic(p,b)
    print('Rolled back range/force companion. Restart Klipper.')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['check','install','rollback'])
    ap.add_argument('backup',nargs='?')
    ap.add_argument('--home',default=str(Path.home()))
    args=ap.parse_args()
    if args.action=='rollback':
        if not args.backup:raise RuntimeError('Specify backup folder')
        rollback(Path(args.backup));return
    paths,new=validate(Path(args.home))
    for k in new:
        print('%s: %s'%(k,'same' if paths[k].is_file() and paths[k].read_bytes()==new[k] else 'install'))
    if args.action=='install':install(Path(args.home))

if __name__=='__main__':
    try:main()
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print('ERROR: '+str(exc),file=sys.stderr);sys.exit(1)
