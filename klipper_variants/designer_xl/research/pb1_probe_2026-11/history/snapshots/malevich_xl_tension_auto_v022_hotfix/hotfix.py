#!/usr/bin/env python3
"""Safe in-place hotfix for v0.2.1 -> v0.2.2 (ADC batch wait)."""
from pathlib import Path
import argparse
import datetime
import hashlib
import json
import os
import py_compile
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FILENAME = 'malevich_xl_tension_map.py'
OLD_SHA256 = '557682584a423679cad42a818d7405fafb2b46fa1a2229c53546c95ff0a1b998'
NEW_SHA256 = '1b530981375f262dafd0350e960387e9098c0e7d420efb044df5157c8772cfc3'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def target(home):
    return home / 'klipper' / 'klippy' / 'extras' / FILENAME


def check(home):
    current = target(home)
    if not current.is_file() or current.is_symlink():
        raise RuntimeError('Module not found or is symlink: ' + str(current))
    if sha(HERE / FILENAME) != NEW_SHA256:
        raise RuntimeError('Hotfix payload checksum mismatch')
    digest = sha(current)
    if digest == NEW_SHA256:
        print('ALREADY PATCHED v0.2.2', current)
    elif digest == OLD_SHA256:
        print('PATCHABLE v0.2.1 -> v0.2.2:', current)
    else:
        raise RuntimeError('Unknown installed module SHA256: ' + digest
                           + '; nothing changed')
    return digest


def install(home):
    digest = check(home)
    if digest == NEW_SHA256:
        return
    current = target(home)
    py_compile.compile(str(HERE / FILENAME), doraise=True)
    backup = home / 'malevich-xl-tension-map-backups' / (
        'adc-window-hotfix-' + datetime.datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
    backup.mkdir(parents=True, exist_ok=False)
    shutil.copy2(current, backup / 'original.py')
    (backup / 'manifest.json').write_text(json.dumps({
        'target': str(current), 'before_sha256': OLD_SHA256,
        'after_sha256': NEW_SHA256}, indent=2), encoding='utf-8')
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=current.parent,
                                         prefix='.malevich_map_hotfix_',
                                         suffix='.py', delete=False) as f:
            tmp = Path(f.name)
            f.write((HERE / FILENAME).read_bytes())
        shutil.copymode(current, tmp)
        os.replace(tmp, current)
        if sha(current) != NEW_SHA256:
            raise RuntimeError('Installed checksum mismatch')
    except Exception:
        if tmp and tmp.exists():
            tmp.unlink()
        shutil.copy2(backup / 'original.py', current)
        raise
    print('PATCH APPLIED. Backup:', backup)
    print('Restart with: sudo systemctl restart klipper.service')


def rollback(home):
    backups = home / 'malevich-xl-tension-map-backups'
    candidates = sorted(backups.glob('adc-window-hotfix-*/manifest.json'))
    if not candidates:
        raise RuntimeError('No hotfix backup found')
    manifest = candidates[-1]
    backup = manifest.parent
    current = target(home)
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if str(current) != data['target']:
        raise RuntimeError('Backup target mismatch')
    if sha(current) != data['after_sha256']:
        raise RuntimeError('Installed file changed since patch; not overwriting')
    if sha(backup / 'original.py') != data['before_sha256']:
        raise RuntimeError('Backup checksum mismatch')
    shutil.copy2(backup / 'original.py', current)
    print('RESTORED:', current)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('action', choices=['check', 'install', 'rollback'])
    ap.add_argument('--home', type=Path, default=Path.home())
    args = ap.parse_args()
    {'check': check, 'install': install, 'rollback': rollback}[args.action](args.home)

if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print('ERROR:', exc, file=sys.stderr)
        sys.exit(1)
