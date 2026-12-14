#!/usr/bin/env python3
"""Install standalone malevich_xl_tension_map extra without changing probe or homing."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent
MODULE = 'malevich_xl_tension_map.py'
CONFIG = 'xl_tension_map.cfg'
INCLUDE = '[include xl_tension_map.cfg]'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paths(home):
    return (home/'klipper/klippy/extras'/MODULE,
            home/'printer_data/config'/CONFIG,
            home/'printer_data/config/printer.cfg',
            home/'klipper/klippy/extras/malevich_xl_z_probe.py',
            home/'printer_data/config/xl_z_probe.cfg')


def check(home):
    module, cfg, printer, probe, probe_cfg = paths(home)
    errors = []
    for file in [printer, probe, probe_cfg]:
        if not file.is_file():
            errors.append('missing %s' % file)
    if errors:
        raise RuntimeError('; '.join(errors))
    content = probe.read_text(encoding='utf-8')
    for token in ('_read_stable_idle', '_adc_callback', 'park_max_noise_mv'):
        if token not in content:
            errors.append('installed probe lacks %s' % token)
    config = probe_cfg.read_text(encoding='utf-8')
    for name in ('allow_homing', 'allow_probing'):
        m = re.search(r'^\s*'+name+r'\s*:\s*(\S+)',config,re.M|re.I)
        if not m or m.group(1).lower() not in ('false','off','0'):
            errors.append('%s must be explicitly False in xl_z_probe.cfg' % name)
    ptext = printer.read_text(encoding='utf-8')
    includes = re.findall(r'^\s*\[include\s+xl_tension_map\.cfg\s*\]\s*$',ptext,re.M|re.I)
    if len(includes)>1:
        errors.append('duplicate '+INCLUDE)
    if cfg.exists() and ('[malevich_xl_tension_map]' not in cfg.read_text(encoding='utf-8')):
        errors.append('existing xl_tension_map.cfg is not ours; refusing overwrite')
    if errors:
        raise RuntimeError('; '.join(errors))
    return module,cfg,printer,probe,probe_cfg


def install(home):
    module,cfg,printer,probe,probe_cfg = check(home)
    if module.exists() and sha(module) != sha(ROOT/MODULE):
        raise RuntimeError('Different '+str(module)+' exists; refusing overwrite')
    if cfg.exists() and sha(cfg) != sha(ROOT/CONFIG):
        raise RuntimeError('Different '+str(cfg)+' exists; refusing overwrite')
    timestamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    backup = home/'malevich-xl-tension-map-backups'/timestamp
    backup.mkdir(parents=True,exist_ok=False)
    manifest={'files': {}, 'install':str(backup)}
    for name, file in [('module',module),('cfg',cfg),('printer',printer)]:
        present=file.exists()
        if present:
            shutil.copy2(file, backup/(name+'.original'))
        manifest['files'][name]={'path':str(file), 'present':present,
                                  'sha256':sha(file) if present else None}
    (backup/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    # Changes only the two new files and one include line in printer.cfg.
    try:
        shutil.copy2(ROOT/MODULE,module)
        shutil.copy2(ROOT/CONFIG,cfg)
        content=printer.read_text(encoding='utf-8')
        if not re.search(r'^\s*\[include\s+xl_tension_map\.cfg\s*\]\s*$', content, re.M|re.I):
            printer.write_text(INCLUDE+'\n'+content,encoding='utf-8')
    except Exception:
        # Keep the printer as it was if any intermediate write fails.
        for name, path in [('module',module),('cfg',cfg),('printer',printer)]:
            was=manifest['files'][name]['present']
            if was:
                shutil.copy2(backup/(name+'.original'),path)
            elif path.exists():
                path.unlink()
        raise
    (backup/'installed.json').write_text(json.dumps({
        'module_sha':sha(module),'cfg_sha':sha(cfg),'printer_sha':sha(printer)},indent=2),encoding='utf-8')
    print('INSTALLED; backup:', backup)
    print('Modified:', module, cfg, printer)
    print('Existing MCU probe and homing.py NOT changed.')
    return backup


def rollback(home,backup):
    module,cfg,printer,_,_=paths(home)
    backup=Path(backup)
    manifest=json.loads((backup/'manifest.json').read_text(encoding='utf-8'))
    installed=json.loads((backup/'installed.json').read_text(encoding='utf-8'))
    expected={'module':installed['module_sha'],'cfg':installed['cfg_sha'],'printer':installed['printer_sha']}
    for name, file in [('module',module),('cfg',cfg),('printer',printer)]:
        if not file.exists() or sha(file)!=expected[name]:
            raise RuntimeError('Refusing rollback: %s changed since install; restore manually from %s' % (file,backup))
    for name, file in [('module',module),('cfg',cfg),('printer',printer)]:
        old=manifest['files'][name]
        if old['present']:
            shutil.copy2(backup/(name+'.original'),file)
        else:
            file.unlink()
    print('ROLLED BACK from',backup)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['check','install','rollback'])
    ap.add_argument('--home',type=Path,default=Path.home())
    ap.add_argument('--backup',type=Path)
    args=ap.parse_args()
    if args.action=='check':
        m,c,p,probe,pcfg=check(args.home)
        print('READY: probe is compatible, homing/probing disabled, new module may be installed')
        print('probe:',probe,'SHA256',sha(probe))
    elif args.action=='install': install(args.home)
    else:
        if args.backup is None:
            bdir=args.home/'malevich-xl-tension-map-backups'
            candidates=sorted(p for p in bdir.iterdir() if (p/'installed.json').is_file())
            if not candidates:raise RuntimeError('No backup found')
            args.backup=candidates[-1]
        rollback(args.home,args.backup)

if __name__=='__main__':
    try: main()
    except Exception as e:
        print('ERROR:',e,file=sys.stderr)
        sys.exit(1)
