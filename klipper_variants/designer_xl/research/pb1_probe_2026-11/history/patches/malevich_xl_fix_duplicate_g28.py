#!/usr/bin/env python3
# Malevich XL: stage-0 safe duplicate-G28 include fix. Does not restart Klipper.
import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

RX_INCLUDE = re.compile(r'^(\s*)\[include\s+xl_global_homing\.cfg\](\s*(?:#.*)?)$', re.I)
RX_G28 = re.compile(r'^\s*\[gcode_macro\s+G28\]\s*(?:#.*)?$', re.I | re.M)
RX_RENAME = re.compile(r'^\s*rename_existing\s*:\s*G28\.1\s*(?:#.*)?$', re.I | re.M)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_write(path, raw):
    mode = path.stat().st_mode & 0o777
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(prefix='.xl-g28-', dir=path.parent, delete=False) as f:
            f.write(raw)
            tmp = Path(f.name)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        if tmp and tmp.exists():
            tmp.unlink()


def apply(cfg, backup_root):
    printer = cfg / 'printer.cfg'
    macros = cfg / 'macros.cfg'
    duplicate = cfg / 'xl_global_homing.cfg'
    for p in (printer, macros, duplicate):
        if not p.is_file() or p.is_symlink():
            raise ValueError('Missing/symlink; refuse to modify: %s' % p)
    old = printer.read_bytes()
    data = old.decode('utf-8')
    mdata = macros.read_text(encoding='utf-8')
    ddata = duplicate.read_text(encoding='utf-8')
    if len(RX_G28.findall(mdata)) != 1 or len(RX_G28.findall(ddata)) != 1:
        raise ValueError('Expected exactly one G28 section in each macro file')
    if not RX_RENAME.search(mdata):
        raise ValueError('macros.cfg does not rename native G28 to G28.1')
    if '\r' in data:
        raise ValueError('CRLF/nonstandard printer.cfg; inspect manually')
    lines = data.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if RX_INCLUDE.fullmatch(line.rstrip('\n'))]
    if len(hits) != 1:
        raise ValueError('Expected exactly one active [include xl_global_homing.cfg], got %d' % len(hits))
    i = hits[0]
    lines[i] = '# DISABLED duplicate G28 by malevich_xl_fix_duplicate_g28.py: ' + lines[i]
    new = ''.join(lines).encode('utf-8')
    print('Will disable ONLY: %s line %d' % (printer, i + 1))
    print('Preserves macros.cfg, xl_global_homing.cfg, Z probe, homing.py and other includes')
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    session = backup_root / ('g28-fix-' + stamp)
    session.mkdir(parents=True, mode=0o700, exist_ok=False)
    (session / 'printer.cfg.before').write_bytes(old)
    (session / 'printer.cfg.after').write_bytes(new)
    manifest = {'path': str(printer.resolve()), 'before': sha(old), 'after': sha(new)}
    (session / 'manifest.json').write_text(json.dumps(manifest, indent=2), encoding='utf-8')
    if printer.read_bytes() != old:
        raise ValueError('printer.cfg changed during preparation; nothing written')
    safe_write(printer, new)
    print('STAGED. No Klipper restart. Backup session:', session)
    print('Rollback: python3 malevich_xl_fix_duplicate_g28.py --rollback', session)


def rollback(session):
    manifest = json.loads((session / 'manifest.json').read_text(encoding='utf-8'))
    path = Path(manifest['path'])
    if not path.is_file() or path.is_symlink():
        raise ValueError('Target missing or symlink; no changes made')
    current = path.read_bytes()
    original = (session / 'printer.cfg.before').read_bytes()
    if sha(current) != manifest['after'] or sha(original) != manifest['before']:
        raise ValueError('File changed since fix or backup corrupted; refuse to overwrite')
    safe_write(path, original)
    print('RESTORED:', path, '(no Klipper restart)')


def main():
    ap = argparse.ArgumentParser(description='Disable only duplicate XL G28 include, with backup/rollback')
    ap.add_argument('--config-dir', default=str(Path.home() / 'printer_data/config'))
    ap.add_argument('--backup-root', default=str(Path.home() / 'malevich-xl-probe-backups'))
    ap.add_argument('--apply', action='store_true', help='Explicitly apply change')
    ap.add_argument('--rollback', type=Path, help='Restore a saved g28-fix session')
    args = ap.parse_args()
    try:
        if args.rollback:
            rollback(args.rollback.expanduser().resolve())
            return 0
        cfg = Path(args.config_dir).expanduser().resolve()
        printer, macros, duplicate = (cfg / f for f in ('printer.cfg', 'macros.cfg', 'xl_global_homing.cfg'))
        for f in (printer, macros, duplicate):
            if not f.is_file():
                raise ValueError('Missing %s' % f)
        text = printer.read_text(encoding='utf-8')
        hits = [i for i,l in enumerate(text.splitlines(),1) if RX_INCLUDE.fullmatch(l)]
        if not hits:
            print('No active xl_global_homing.cfg include found; nothing to change.')
            return 0
        print('Found duplicate global G28 candidate: printer.cfg line(s)', hits)
        if not args.apply:
            print('DRY RUN. Re-run with --apply to comment out this include only.')
            return 0
        apply(cfg, Path(args.backup_root).expanduser().resolve())
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        print('ABORTED (fail closed):', exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
