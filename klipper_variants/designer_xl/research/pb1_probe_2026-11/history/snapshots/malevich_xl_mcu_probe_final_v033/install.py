#!/usr/bin/env python3
"""Malevich XL MCU probe final v0.3.3. Safe install, idempotent check, rollback.

Requires a known v0.3.2 module, keeps homing and probing permissions OFF.
No shell commands, service restarts, printer moves, or MCU flashing.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PAYLOAD = ROOT / 'payload' / 'malevich_xl_z_probe.py'
PREVIOUS_SHA = 'd96bc2eb5ce7b079cbde828fbcf7fa75736894a437edfded14f3f90f0c54cc54'
FALSE_VALUES = {'false', 'off', 'no', '0'}
G28_OLD = '''        # X100 Y100 is inside the XL glass after assigning its corner X0 Y0.
        # The underlying XL PB1 module auto-tares on each Z homing.
        G1 X100 Y100 F6000
        # Finish XY motion, then let the strain gauge settle before tare.
        M400
        G4 P3000
        G28.1 Z'''
G28_PARKED_032 = '''        # Capture off-glass PB1 zero before moving above the glass.
        # WARNING: an unobstructed XY path at the current Z is required.
        G1 X-10 Y100 F3600
        M400
        G4 P800
        XL_Z_PARK_TARE
        G1 X100 Y100 F3600
        M400
        G4 P600
        # Arming still performs physical Z bounds preflight.
        XL_Z_ARM CONFIRM=1
        G28.1 Z'''
G28_NEW = '''        # MCU v0.3.3: take PB1 zero OUTSIDE glass before each G28 Z.
        # Requires unobstructed XY clearance at present physical Z height.
        G1 X-10 Y100 F3600
        M400
        G4 P800
        XL_Z_PARK_TARE
        G1 X100 Y100 F3600
        M400
        G4 P600
        # Existing XL_Z_ARM and homing travel preflight still apply.
        XL_Z_ARM CONFIRM=1
        G28.1 Z'''


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha(p):
    return sha_bytes(p.read_bytes())


def paths(home):
    config = home/'printer_data/config'
    return {
        'module': home/'klipper/klippy/extras/malevich_xl_z_probe.py',
        'cfg': config/'xl_z_probe.cfg',
        'printer': config/'printer.cfg',
        'macros': config/'macros.cfg',
    }


def body_bounds(txt):
    m = list(re.finditer(r'^\s*\[malevich_xl_z_probe\]\s*$', txt, re.M|re.I))
    if len(m) != 1:
        raise RuntimeError('Expected exactly one [malevich_xl_z_probe] section')
    start = m[0].end()
    end = re.search(r'^\s*\[[^\]]+\]', txt[start:], re.M)
    return start, start + end.start() if end else len(txt)


def opt_get(body, key):
    pattern = r'^[ \t]*'+re.escape(key)+r'[ \t]*:[ \t]*([^#\n\r]+)'
    m = list(re.finditer(pattern,body,re.M|re.I))
    if len(m)!=1: raise RuntimeError('Expected exactly one option '+key)
    return m[0].group(1).strip()


def opt_set(body,key,value):
    p = re.compile(r'^([ \t]*'+re.escape(key)+r'[ \t]*:[ \t]*)[^\n\r#]*(\s*(?:#[^\n\r]*)?)$', re.M|re.I)
    matches=list(p.finditer(body))
    if len(matches)!=1:raise RuntimeError('Expected exactly one option '+key)
    m=matches[0]
    return body[:m.start()]+m.group(1)+value + (('  '+m.group(2).strip()) if m.group(2).lstrip().startswith('#') else '') + body[m.end():]


def config_transform(txt):
    a,b=body_bounds(txt)
    body=txt[a:b]
    for key in ('allow_homing','allow_probing'):
        if opt_get(body,key).lower() not in FALSE_VALUES:
            raise RuntimeError('Refuse install: '+key+' must be False')
    if opt_get(body,'require_park_tare').lower() not in {'true','on','1','yes'}:
        raise RuntimeError('Require existing v0.3.2 require_park_tare: True')
    for key in ('threshold_mv','max_idle_deviation_mv','park_max_noise_mv','park_max_age_s','auto_park_probe'):
        opt_get(body,key)
    for key,value in (
        ('threshold_mv','1000.0'),
        ('max_idle_deviation_mv','300.0'),
        ('park_max_noise_mv','300.0'),
        ('park_max_age_s','300.0'),
        ('auto_park_probe','True'),
    ):
        body=opt_set(body,key,value)
    return txt[:a]+body+txt[b:]


def macros_transform(txt):
    if len(re.findall(r'^\s*\[gcode_macro G28\]\s*$',txt,re.M|re.I))!=1:
        raise RuntimeError('Need exactly one [gcode_macro G28] in macros.cfg')
    if txt.count(G28_OLD)==1:
        return txt.replace(G28_OLD,G28_NEW), 'upgraded G28 from legacy'
    if txt.count(G28_PARKED_032)==1:
        return txt.replace(G28_PARKED_032,G28_NEW), 'upgraded G28 from v0.3.2'
    if txt.count(G28_NEW)==1:
        return txt, 'G28 already auto-parking'
    raise RuntimeError('Unknown G28 macro body; refusing automatic edit')


def printer_transform(txt):
    pattern=re.compile(r'^([ \t]*)\[include[ \t]+xl_tension_map\.cfg[ \t]*\]([ \t]*(?:\#[^\r\n]*)?)$',re.M|re.I)
    ms=list(pattern.finditer(txt))
    if len(ms)>1:raise RuntimeError('Multiple xl_tension_map.cfg includes')
    if not ms:return txt,'no map include found'
    m=ms[0]
    disabled=m.group(1)+'# [include xl_tension_map.cfg]  # disabled: MCU probe v0.3.3 no XY map'
    return txt[:m.start()]+disabled+txt[m.end():], 'disabled XY map include'


def check(home):
    ps=paths(home)
    for key,p in ps.items():
        if not p.is_file() or p.is_symlink():raise RuntimeError('Missing/symlink '+key+': '+str(p))
    cur=sha(ps['module'])
    allowed={PREVIOUS_SHA,sha(PAYLOAD)}
    if cur not in allowed:raise RuntimeError('Unknown installed module SHA256 '+cur+'; expected v0.3.2 or v0.3.3')
    transformed={
        'module':PAYLOAD.read_bytes(),
        'cfg': config_transform(ps['cfg'].read_text(encoding='utf-8')).encode('utf-8'),
    }
    new_macro,macro_action=macros_transform(ps['macros'].read_text(encoding='utf-8'))
    transformed['macros']=new_macro.encode('utf-8')
    new_printer,printer_action=printer_transform(ps['printer'].read_text(encoding='utf-8'))
    transformed['printer']=new_printer.encode('utf-8')
    return ps,transformed,macro_action,printer_action


def atomic_replace(p,data):
    tmp=p.with_name(p.name+'.malevich_v033_tmp')
    if tmp.exists():raise RuntimeError('Temporary path already exists: '+str(tmp))
    try:
        with tmp.open('wb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        shutil.copymode(p,tmp)
        os.replace(tmp,p)
    finally:
        if tmp.exists():tmp.unlink()


def install(home):
    ps,new,macro_action,printer_action=check(home)
    changes=[k for k in ps if ps[k].read_bytes()!=new[k]]
    if not changes:
        print('Already installed; no changes')
        return None
    back=home/'malevich-xl-probe-final-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    back.mkdir(parents=True,exist_ok=False,mode=0o700)
    manifest={'version':'0.3.3','files':[]}
    for i,k in enumerate(changes):
        old=ps[k].read_bytes()
        f=back/('before_%s'%k)
        f.write_bytes(old)
        manifest['files'].append({'key':k,'path':str(ps[k]),'backup':f.name,'old_sha':sha_bytes(old),'new_sha':sha_bytes(new[k])})
    (back/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    done=[]
    try:
        for k in changes:
            atomic_replace(ps[k],new[k]);done.append(k)
    except Exception:
        for k in reversed(done):
            item=next(i for i in manifest['files'] if i['key']==k)
            if sha(ps[k])==item['new_sha']:
                atomic_replace(ps[k],(back/item['backup']).read_bytes())
        raise
    print('Installed v0.3.3. Changed: '+', '.join(changes))
    print('G28:',macro_action)
    print('XY map:',printer_action)
    print('BACKUP:',back)
    print('Z MOVES STILL DISABLED: allow_homing=False, allow_probing=False')
    print('No MCU firmware flashing or Klipper restart performed')
    return back


def rollback(folder):
    folder=Path(folder).resolve()
    manifest=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    entries=[]
    for item in manifest['files']:
        p=Path(item['path']);backup=folder/item['backup']
        if not p.is_file() or p.is_symlink() or sha(p)!=item['new_sha']:
            raise RuntimeError('Target modified; refusing rollback: '+str(p))
        if sha(backup)!=item['old_sha']:
            raise RuntimeError('Backup modified: '+str(backup))
        entries.append((p,backup.read_bytes()))
    for p,b in entries:atomic_replace(p,b)
    print('Rolled back '+str(folder)+'; restart Klipper separately')


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=('check','install','rollback'))
    ap.add_argument('backup',nargs='?')
    ap.add_argument('--home',type=Path,default=Path.home())
    args=ap.parse_args()
    if args.action=='rollback':
        if not args.backup:raise RuntimeError('Provide backup directory argument')
        rollback(args.backup);return
    ps,new,macro_action,printer_action=check(args.home)
    print('MCU module:',sha(ps['module']))
    print('Current state:',', '.join('%s=%s'%(k,'same' if ps[k].read_bytes()==new[k] else 'update') for k in ps))
    print('G28:',macro_action)
    print('XY map:',printer_action)
    print('Settings: 1000 mV trigger, 300 mV offset, 300 mV park noise, 300s park TTL')
    print('Z homing and probing: DISABLED (unchanged)')
    if args.action=='install':install(args.home)

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,KeyError,RuntimeError) as e:
        print('ERROR:',e,file=sys.stderr);sys.exit(1)
