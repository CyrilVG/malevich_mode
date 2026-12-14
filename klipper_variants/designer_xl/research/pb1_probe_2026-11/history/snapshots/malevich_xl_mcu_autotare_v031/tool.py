#!/usr/bin/env python3
"""Safe, exact-hash updater: Malevich XL MCU Probe Bridge 0.3.0 -> 0.3.1.
Never edits cfg, restarts Klipper, changes MCU firmware, or moves axes.
"""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tarfile

ROOT=Path(__file__).resolve().parent
PATCH=ROOT/'payload/malevich_xl_z_probe.py'
EXPECTED='f117f1cd1816e915dfd74132b9c7700d4a89ba4a6e1ba48ebebb2d5957282ad9'
BACKUP_NAME='malevich-xl-mcu-autotare-backups'

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def locate(home):
    return home/'klipper/klippy/extras/malevich_xl_z_probe.py', home/'printer_data/config'

def safety_check(config_dir):
    cfg=config_dir/'xl_z_probe.cfg'
    if not cfg.is_file():
        raise RuntimeError('xl_z_probe.cfg missing; cannot verify motion gates')
    txt=cfg.read_text()
    import configparser
    cp=configparser.ConfigParser(interpolation=None, strict=True)
    cp.read_string(txt)
    if not cp.has_section('malevich_xl_z_probe'):
        raise RuntimeError('Missing [malevich_xl_z_probe]')
    section=cp['malevich_xl_z_probe']
    if section.get('allow_homing', 'false').strip().lower() not in ('false','no','off','0'):
        raise RuntimeError('Set allow_homing: False before installing')
    if section.get('allow_probing', 'false').strip().lower() not in ('false','no','off','0'):
        raise RuntimeError('Set allow_probing: False before installing')
    if 'enable_probe_bridge' not in section:
        raise RuntimeError('Expected existing v0.3 bridge config, not found')
    return cfg

def check(home):
    target,cfg=locate(home)
    print('Target:',target)
    print('Installed SHA256:',sha(target) if target.is_file() else 'MISSING')
    print('Required v0.3.0:',EXPECTED)
    print('Upgrade payload:',sha(PATCH))
    print('Config gates:',safety_check(cfg))
    print('Check does not change anything')

def install(home):
    target,config=locate(home)
    if target.is_symlink() or not target.is_file():
        raise RuntimeError('Missing/symlink module: stop')
    got=sha(target)
    if got!=EXPECTED:
        raise RuntimeError('Version mismatch, refusing to overwrite: '+got)
    safety_check(config)
    backup_root=home/BACKUP_NAME
    backup_root.mkdir(mode=0o700, parents=True,exist_ok=True)
    folder=backup_root/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(mode=0o700)
    shutil.copy2(target,folder/'module.before.py')
    with tarfile.open(folder/'config_snapshot.tar.gz','w:gz') as tar:
        tar.add(config,arcname='config')
    meta={'original_sha256':got,'patched_sha256':sha(PATCH),'target':str(target)}
    (folder/'manifest.json').write_text(json.dumps(meta,indent=2)+'\n')
    tmp=target.with_name(target.name+'.v031-new')
    if tmp.exists():
        raise RuntimeError('Temporary file exists, abort: '+str(tmp))
    try:
        shutil.copy2(PATCH,tmp)
        os.replace(tmp,target)
    finally:
        if tmp.exists():tmp.unlink()
    if sha(target)!=meta['patched_sha256']:
        raise RuntimeError('Verification failed; backup at '+str(folder))
    print('Module updated; configs, firmware and service NOT touched.')
    print('Backup:',folder)
    print('No Z movement is enabled by this update.')

def rollback(home,folder):
    target,_=locate(home)
    folder=folder.expanduser().resolve()
    meta=json.loads((folder/'manifest.json').read_text())
    old=folder/'module.before.py'
    if meta['target']!=str(target):raise RuntimeError('Backup target mismatch')
    if sha(target)!=meta['patched_sha256']:raise RuntimeError('Current file differs; refuse rollback')
    if sha(old)!=meta['original_sha256']:raise RuntimeError('Backup corrupted')
    tmp=target.with_name(target.name+'.v031-restore')
    if tmp.exists():raise RuntimeError('Restore temporary file exists')
    try:
        shutil.copy2(old,tmp)
        os.replace(tmp,target)
    finally:
        if tmp.exists():tmp.unlink()
    print('Original module restored; configs and service untouched')

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['check','install','rollback'])
    parser.add_argument('backup',nargs='?')
    parser.add_argument('--home',type=Path,default=Path.home(),help=argparse.SUPPRESS)
    args=parser.parse_args()
    try:
        if args.action=='check':check(args.home)
        elif args.action=='install':install(args.home)
        else:
            if not args.backup:parser.error('rollback needs backup directory')
            rollback(args.home,Path(args.backup))
    except (RuntimeError,OSError,ValueError,KeyError) as e:
        print('ERROR:',e,file=sys.stderr)
        return 1
    return 0
if __name__=='__main__':sys.exit(main())
