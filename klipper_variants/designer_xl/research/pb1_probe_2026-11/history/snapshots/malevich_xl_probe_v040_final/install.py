#!/usr/bin/env python3
"""Malevich XL 0.4.0: transactional upgrade v0.3.3 -> nominal 1 kgf probe.

No motion, no MCU writes, no systemctl. Refuse unknown code/config changes.
"""
import argparse, hashlib, json, os, re, shutil, sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PAYLOAD = ROOT / 'payload/malevich_xl_z_probe.py'
BEDCFG = ROOT / 'payload/xl_bed_mesh.cfg'
OLD_SHA = hashlib.sha256((ROOT/'tests/fixtures/malevich_xl_z_probe_v033.py').read_bytes()).hexdigest()
FALSE = {'false','off','no','0'}
TRUE = {'true','on','yes','1'}

G28_033 = '''        # MCU v0.3.3: take PB1 zero OUTSIDE glass before each G28 Z.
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
G28_040 = '''        # v0.4: parked baseline + short MCU stop, NEVER default 927mm G28.1 Z.
        # Physical nozzle must first be within 2mm of the bed (operator check).
        G1 X-10 Y100 F3600
        M400
        XL_Z_PARK_TARE
        G1 X100 Y100 F3600
        M400
        XL_Z_HOME_LIMITED TRAVEL=2 CONFIRM=1'''
INCLUDE = '[include xl_bed_mesh.cfg]'
SAVE_RE = re.compile(r'(?m)^#\*#\s*<[^\n]*SAVE_CONFIG[^\n]*$')


def sha(data):return hashlib.sha256(data).hexdigest()

def filemap(home):
    c=home/'printer_data/config'
    return {'module':home/'klipper/klippy/extras/malevich_xl_z_probe.py',
            'cfg':c/'xl_z_probe.cfg','printer':c/'printer.cfg',
            'macros':c/'macros.cfg','mesh':c/'xl_bed_mesh.cfg'}


def section(text,name):
    pattern=rf'(?mi)^\[{re.escape(name)}\][ \t]*$'
    items=list(re.finditer(pattern,text))
    if len(items)!=1: raise RuntimeError('Expected one [%s], got %s'%(name,len(items)))
    a=items[0].end()
    after=re.search(r'(?m)^\[[^\n]+\]',text[a:])
    b=a+after.start() if after else len(text)
    return a,b


def set_option(txt, section_name, key, value, required=True):
    a,b=section(txt,section_name)
    body=txt[a:b]
    rex=re.compile(r'(?mi)^([ \t]*'+re.escape(key)+r'[ \t]*:[ \t]*)[^\n#]*(?P<comment>[ \t]*(?:\#[^\n]*)?)$')
    hits=list(rex.finditer(body))
    if len(hits)>1: raise RuntimeError('Duplicate option %s in %s'%(key,section_name))
    if not hits:
        if required: raise RuntimeError('Missing required %s in %s'%(key,section_name))
        body=body.rstrip('\r\n')+'\n'+key+': '+value+'\n'
    else:
        m=hits[0]
        body=body[:m.start()]+m.group(1)+value + ((' '+m.group('comment').strip()) if m.group('comment').strip() else '') + body[m.end():]
    return txt[:a]+body+txt[b:]


def get_option(txt,section_name,key):
    a,b=section(txt,section_name)
    hits=re.findall(r'(?mi)^[ \t]*'+re.escape(key)+r'[ \t]*:[ \t]*([^\n#]+)',txt[a:b])
    if len(hits)!=1:raise RuntimeError('Expected one %s in %s'%(key,section_name))
    return hits[0].strip()


def transform_probe(text):
    if get_option(text,'malevich_xl_z_probe','require_park_tare').lower() not in TRUE:
        raise RuntimeError('require_park_tare must already be true')
    if get_option(text,'malevich_xl_z_probe','allow_homing').lower() not in FALSE:
        raise RuntimeError('Refusing unsafe native G28: allow_homing must be false')
    for key,value in (
        ('threshold_mv','1493.0'),('max_idle_deviation_mv','300.0'),
        ('park_max_noise_mv','300.0'),('park_max_age_s','300.0'),
        ('auto_park_probe','True'),('enable_probe_bridge','True'),
        ('allow_probing','True'),('max_probe_travel_mm','6.0'),
        ('max_probe_speed','0.75'),('park_safe_z','5.0'),
        ('z_offset','0.0'),('speed','0.5'),('lift_speed','2.0'),
        ('samples','1'),('sample_retract_dist','2.0'),
        ('park_previous_limit_mv','500.0'),
        ('max_limited_home_mm','2.0'),('limited_home_speed','0.25'),
        ('limited_home_retract_mm','2.0')):
        if key == 'z_offset':
            try:
                get_option(text,'malevich_xl_z_probe','z_offset')
                continue  # retain existing measured z-offset
            except RuntimeError:
                pass
        text=set_option(text,'malevich_xl_z_probe',key,value,required=key not in {
            'park_previous_limit_mv','max_limited_home_mm','limited_home_speed',
            'limited_home_retract_mm','z_offset','speed','lift_speed','samples',
            'sample_retract_dist','enable_probe_bridge','allow_probing',
            'max_probe_travel_mm','max_probe_speed','park_safe_z'})
    return text


def transform_macro(text):
    section(text,'gcode_macro G28')
    if text.count(G28_033)==1:
        return text.replace(G28_033,G28_040)
    if text.count(G28_040)==1:
        return text
    raise RuntimeError('G28 macro is not known v0.3.3 or v0.4.0; refusing changes')


def transform_printer(text):
    if '[bed_mesh]' in text.lower():
        raise RuntimeError('Existing bed_mesh in printer.cfg: inspect manually')
    old=get_option(text,'stepper_z','position_min')
    if float(old) not in (-5.0,-0.5):
        raise RuntimeError('Unexpected stepper_z position_min %s; expected -5 or -0.5'%old)
    text=set_option(text,'stepper_z','position_min','-0.5')
    # Correct the known invalid points without changing motor mount positions.
    a,b=section(text,'z_tilt')
    zbody=text[a:b]
    mm=re.search(r'(?mi)^[ \t]*points:[^\n]*\n(?P<coords>(?:[ \t]*[^\n]*\n)+?)(?=[ \t]*(?:speed|horizontal_move_z|retries|retry_tolerance):)',zbody)
    if not mm:raise RuntimeError('Cannot safely locate z_tilt points')
    parsed=[]
    for line in mm.group('coords').splitlines():
        line=line.split('#',1)[0].strip()
        if not line:continue
        nums=[x.strip() for x in line.split(',')]
        if len(nums)!=2: raise RuntimeError('Unrecognized z_tilt coordinate')
        parsed.append(tuple(float(x) for x in nums))
    expected=[(12.,12.),(363.,12.),(363.,368.),(12.,368.)]
    newpoints=[(30.,30.),(300.,30.),(300.,280.),(30.,280.)]
    if parsed==expected:
        txt='    30, 30\n    300, 30\n    300, 280\n    30, 280\n'
        zbody=zbody[:mm.start('coords')]+txt+zbody[mm.end('coords'):]
        text=text[:a]+zbody+text[b:]
    elif parsed==newpoints:
        pass
    else:
        raise RuntimeError('z_tilt points customized, refusing unreviewed changes: '+repr(parsed))
    # Search/replace case-insensitively, handle forced include after SAVE_CONFIG.
    includes=list(re.finditer(r'(?mi)^[ \t]*\[include\s+xl_bed_mesh\.cfg\][ \t]*$',text))
    if len(includes)>1:raise RuntimeError('Duplicate xl_bed_mesh include')
    if includes:
        text=text[:includes[0].start()]+text[includes[0].end():]
    marker=SAVE_RE.search(text)
    if marker is None:
        if 'SAVE_CONFIG' in text and '#*#' in text:
            raise RuntimeError('Cannot identify SAVE_CONFIG marker')
        return text.rstrip('\r\n')+'\n\n'+INCLUDE+'\n'
    return text[:marker.start()].rstrip('\r\n')+'\n'+INCLUDE+'\n\n'+text[marker.start():]


def plan(home):
    ps=filemap(home)
    for key,p in ps.items():
        if key=='mesh':
            if p.is_symlink(): raise RuntimeError('Symlink mesh refused')
            continue
        if not p.is_file() or p.is_symlink():raise RuntimeError('Missing/unsafe '+str(p))
    cur=ps['module'].read_bytes()
    incoming=PAYLOAD.read_bytes()
    if sha(cur) not in (OLD_SHA,sha(incoming)):
        raise RuntimeError('Unknown installed Z probe SHA256 '+sha(cur)+' (requires v0.3.3)')
    raw={k:ps[k].read_bytes() if ps[k].exists() else None for k in ps}
    def decode(k):return raw[k].decode('utf-8')
    transformed={'module':incoming,
                 'cfg':transform_probe(decode('cfg')).encode('utf-8'),
                 'macros':transform_macro(decode('macros')).encode('utf-8'),
                 'printer':transform_printer(decode('printer')).encode('utf-8'),
                 'mesh':BEDCFG.read_bytes()}
    if raw['mesh'] is not None and raw['mesh']!=transformed['mesh']:
        raise RuntimeError('Existing custom xl_bed_mesh.cfg; refusing overwrite')
    # basic active-configuration duplicate guard
    if '[bed_mesh]' in decode('cfg').lower():
        raise RuntimeError('Existing [bed_mesh] in xl_z_probe.cfg')
    return ps,{k:v for k,v in transformed.items() if raw[k]!=v},raw


def replace(path,data):
    tmp=path.with_name('.'+path.name+'.xl040.tmp')
    try:
        with tmp.open('xb') as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        if path.exists():shutil.copymode(path,tmp)
        os.replace(tmp,path)
    finally:
        if tmp.exists():tmp.unlink()


def install(home):
    ps,changes,raw=plan(home)
    if not changes:
        print('Already installed v0.4.0')
        return None
    folder=home/'malevich-xl-final-backups'/datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    folder.mkdir(parents=True,mode=0o700,exist_ok=False)
    manifest=[]
    for k,val in changes.items():
        before=raw[k]
        if before is not None:(folder/('before_'+k)).write_bytes(before)
        manifest.append({'key':k,'path':str(ps[k]),'exists':before is not None,
                         'before_sha':None if before is None else sha(before),
                         'after_sha':sha(val)})
    (folder/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    done=[]
    try:
        for k,val in changes.items():replace(ps[k],val);done.append(k)
    except Exception:
        for k in reversed(done):
            m=next(x for x in manifest if x['key']==k)
            if sha(ps[k].read_bytes())!=m['after_sha']:continue
            if m['exists']:replace(ps[k],(folder/('before_'+k)).read_bytes())
            else:ps[k].unlink()
        raise
    print('Installed v0.4.0: '+', '.join(changes))
    print('BACKUP:',folder)
    print('Normal G28.1 Z remains DISABLED; macro G28 Z now limited to 2mm')
    print('Do not test against glass without physical clearance check.')
    return folder


def rollback(folder):
    entries=json.loads((folder/'manifest.json').read_text(encoding='utf-8'))
    for e in entries:
        p=Path(e['path'])
        if not p.is_file() or p.is_symlink() or sha(p.read_bytes())!=e['after_sha']:
            raise RuntimeError('Modified since install: '+str(p))
        if e['exists']:
            b=folder/('before_'+e['key'])
            if not b.is_file() or sha(b.read_bytes())!=e['before_sha']:
                raise RuntimeError('Corrupt backup: '+str(b))
    for e in entries:
        p=Path(e['path'])
        if e['exists']:replace(p,(folder/('before_'+e['key'])).read_bytes())
        else:p.unlink()
    print('Rolled back',folder)


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('action',choices=['check','install','rollback'])
    ap.add_argument('backup',nargs='?')
    ap.add_argument('--home',type=Path,default=Path.home())
    args=ap.parse_args()
    if args.action=='rollback':
        if not args.backup:raise RuntimeError('Rollback requires backup directory')
        rollback(Path(args.backup));return
    ps,changes,_=plan(args.home)
    print('v0.4.0:', ', '.join(changes) if changes else 'no changes')
    print('Threshold +1493mV ~=1kgf per 2026-11-13 scales, previous park delta <=500mV')
    if args.action=='install':install(args.home)

if __name__=='__main__':
    try:main()
    except (OSError,ValueError,RuntimeError,UnicodeError,KeyError) as e:
        print('ERROR:',e,file=sys.stderr);sys.exit(1)
