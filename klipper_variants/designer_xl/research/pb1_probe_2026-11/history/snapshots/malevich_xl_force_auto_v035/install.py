#!/usr/bin/env python3
"""Safe additive installer for XL MCU force calibration v0.3.5."""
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
MODULE=ROOT/'payload/malevich_xl_force_auto.py'
CFG=ROOT/'payload/xl_force_auto.cfg'
PROBE_SHA='67771ada5f6c1002e5aee475c99d071bd6a26babe9198acbdab90a77349b22b3'
INCLUDE='[include xl_force_auto.cfg]'


def sha(data):return hashlib.sha256(data).hexdigest()


def validate(home):
    d={'module':home/'klipper/klippy/extras/malevich_xl_force_auto.py',
       'cfg':home/'printer_data/config/xl_force_auto.cfg',
       'printer':home/'printer_data/config/printer.cfg',
       'probe':home/'klipper/klippy/extras/malevich_xl_z_probe.py'}
    for name in ('printer','probe'):
        if not d[name].is_file() or d[name].is_symlink():
            raise RuntimeError('%s missing or symlink: %s' % (name,d[name]))
    if sha(d['probe'].read_bytes())!=PROBE_SHA:
        raise RuntimeError('Installed MCU probe differs from verified v0.3.3; refusing to install')
    source=d['printer'].read_text('utf-8')
    if not re.search(r'^\s*\[include\s+xl_z_probe\.cfg\s*\]',source,re.M|re.I):
        raise RuntimeError('xl_z_probe.cfg include is missing')
    if len(re.findall(r'^\s*\[include\s+xl_force_auto\.cfg\s*\]',source,re.M|re.I))>1:
        raise RuntimeError('duplicate xl_force_auto.cfg includes')
    if not re.search(r'^\s*\[include\s+xl_force_auto\.cfg\s*\]',source,re.M|re.I):
        source=source.rstrip('\n')+'\n'+INCLUDE+'\n'
    new={'module':MODULE.read_bytes(), 'cfg':CFG.read_bytes(), 'printer':source.encode('utf-8')}
    for name in ('module','cfg'):
        if d[name].is_symlink():raise RuntimeError('Symlink %s' % d[name])
        if d[name].exists() and d[name].read_bytes()!=new[name]:
            raise RuntimeError('Existing %s differs; refuse overwrite' % d[name])
    return d,new


def atomic(path,data):
    tmp=path.with_name(path.name+'.force_auto_tmp')
    if tmp.exists():raise RuntimeError('Stale temp file: %s' % tmp)
    try:
        with tmp.open('wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        if path.is_file():shutil.copymode(path,tmp)
        os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()


def install(home):
    d,new=validate(home)
    changes=[k for k in new if not d[k].exists() or d[k].read_bytes()!=new[k]]
    if not changes:
        print('Already installed; no changes');return None
    folder=home/'malevich-force-auto-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(mode=0o700,parents=True,exist_ok=False)
    manifest=[]
    for k in changes:
        old=d[k].read_bytes() if d[k].exists() else None
        if old is not None:(folder/('before_'+k)).write_bytes(old)
        manifest.append({'kind':k,'path':str(d[k]),'old_sha':sha(old) if old is not None else None,
                         'new_sha':sha(new[k]),'backup':'before_'+k if old is not None else None})
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    changed=[]
    try:
        for k in changes:
            atomic(d[k],new[k]);changed.append(k)
    except Exception:
        for k in reversed(changed):
            m=next(e for e in manifest if e['kind']==k)
            if d[k].is_file() and sha(d[k].read_bytes())==m['new_sha']:
                if m['backup']:atomic(d[k],(folder/m['backup']).read_bytes())
                else:d[k].unlink()
        raise
    print('Installed XL FORCE AUTO v0.3.5 (additive): '+', '.join(changes))
    print('BACKUP: '+str(folder))
    print('No edits to Z probe, G28, homing.py, driver config, MCU. Restart Klipper separately.')
    return folder


def rollback(folder):
    items=json.loads((folder/'manifest.json').read_text('utf-8'))
    planned=[]
    for m in items:
        p=Path(m['path'])
        if p.is_symlink() or not p.is_file() or sha(p.read_bytes())!=m['new_sha']:
            raise RuntimeError('Changed file, refuse rollback: '+str(p))
        old=(folder/m['backup']).read_bytes() if m['backup'] else None
        if old is not None and sha(old)!=m['old_sha']:
            raise RuntimeError('Backup hash mismatch: '+str(p))
        planned.append((p,old))
    for p,old in planned:
        if old is None:p.unlink()
        else:atomic(p,old)
    print('Rollback complete. Restart Klipper.')


def main():
    a=argparse.ArgumentParser()
    a.add_argument('action',choices=('check','install','rollback'))
    a.add_argument('backup',nargs='?')
    a.add_argument('--home',default=str(Path.home()))
    args=a.parse_args()
    if args.action=='rollback':
        if not args.backup:raise RuntimeError('Rollback requires backup folder')
        rollback(Path(args.backup));return
    home=Path(args.home);d,new=validate(home)
    for k in new:
        print('%s: %s' % (k,'same' if d[k].is_file() and d[k].read_bytes()==new[k] else 'install'))
    if args.action=='install':install(home)

if __name__=='__main__':
    try:main()
    except (OSError,RuntimeError,ValueError,KeyError) as e:
        print('ERROR:',e,file=sys.stderr);sys.exit(1)
