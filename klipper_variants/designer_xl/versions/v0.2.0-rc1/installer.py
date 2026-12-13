#!/usr/bin/env python3
"""Safe install / rollback for Malevich DIAG Guard v0.2.0-rc1."""
import argparse
import ast
import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from patch_homing import MARKER, patch_homing

VERSION = '0.2.0-rc1'
HERE = Path(__file__).resolve().parent
INSTALL_FILES = {
    'homing': 'klippy/extras/homing.py',
    'module': 'klippy/extras/malevich_diag_guard.py',
}
INCLUDE = '[include malevich_diag_guard.cfg]'


def sha256(payload):
    if isinstance(payload, Path):
        payload = payload.read_bytes()
    return hashlib.sha256(payload).hexdigest()


def save_atomic(path, data, mode=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmppath = tempfile.mkstemp(prefix='.malevich-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if mode is not None:
            os.chmod(tmppath, mode)
        os.replace(tmppath, path)
    finally:
        if os.path.exists(tmppath):
            os.unlink(tmppath)


def ensure_include(cfg):
    import re
    if re.search(r'^\s*\[include\s+malevich_diag_guard\.cfg\s*\]\s*$', cfg,
                 flags=re.M | re.I):
        return cfg
    return cfg.rstrip('\n') + '\n\n' + INCLUDE + '\n'


def paths(args):
    k = args.klipper_dir.expanduser().resolve()
    c = args.config_dir.expanduser().resolve()
    return {
        'homing': k / INSTALL_FILES['homing'],
        'module': k / INSTALL_FILES['module'],
        'cfg': c / 'malevich_diag_guard.cfg',
        'printer': c / 'printer.cfg',
    }


def restart(args):
    if args.no_restart:
        print('Klipper restart skipped (--no-restart).')
        return
    print('Restarting klipper via systemctl...')
    cp = subprocess.run(['sudo', 'systemctl', 'restart', 'klipper'],
                        check=False)
    if cp.returncode:
        print('WARNING: klipper restart failed. Inspect log; rollback '
              'is available.', file=sys.stderr)


def install(args):
    p = paths(args)
    for key in ('homing', 'printer'):
        if not p[key].is_file():
            raise ValueError('Required file not found: %s' % p[key])
    src_homing = p['homing'].read_text(encoding='utf-8')
    src_printer = p['printer'].read_text(encoding='utf-8')
    if MARKER in src_homing:
        if (p['module'].exists()
                and sha256(p['module']) == sha256(HERE / 'malevich_diag_guard.py')
                and INCLUDE.lower() in src_printer.lower()):
            print('Already installed: v%s (no changes)' % VERSION)
            return
        raise ValueError('Existing DIAG Guard v0.2.0-rc1 modification detected. '
                         'Rollback before reinstalling.')
    new_homing = patch_homing(src_homing).encode('utf-8')
    new_module = (HERE / 'malevich_diag_guard.py').read_bytes()
    new_cfg = (HERE / 'malevich_diag_guard.cfg').read_bytes()
    new_printer = ensure_include(src_printer).encode('utf-8')
    ast.parse(new_module.decode('utf-8'))
    ast.parse(new_homing.decode('utf-8'))
    new_content = {'homing': new_homing, 'module': new_module,
                   'cfg': new_cfg, 'printer': new_printer}
    print('Klipper path:', args.klipper_dir)
    print('Printer config:', args.config_dir)
    for key in ('homing', 'module', 'cfg', 'printer'):
        print('  %-7s: %s' % (key, p[key]))
    if args.dry_run:
        print('Dry run OK — compatible homing.py patch points found; no files written.')
        return
    backup_root = args.backup_dir.expanduser().resolve()
    backup_root.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    dest = backup_root / stamp
    counter = 1
    while dest.exists():
        dest = backup_root / ('%s-%02d' % (stamp, counter))
        counter += 1
    dest.mkdir(mode=0o700)
    manifest = {'release': VERSION, 'files': {}, 'backup_dir': str(dest)}
    for key, path in p.items():
        exists = path.exists()
        manifest['files'][key] = {
            'path': str(path), 'existed': exists,
            'before_sha256': sha256(path) if exists else None,
            'after_sha256': sha256(new_content[key]),
        }
        if exists:
            shutil.copy2(path, dest / (key + '.bak'))
    (dest / 'manifest.json').write_text(json.dumps(manifest, indent=2),
                                        encoding='utf-8')
    done = []
    try:
        for key in ('homing', 'module', 'cfg', 'printer'):
            path = p[key]
            old_mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
            save_atomic(path, new_content[key], old_mode)
            done.append(key)
    except Exception:
        for key in reversed(done):
            old = dest / (key + '.bak')
            if old.exists():
                shutil.copy2(old, p[key])
            else:
                p[key].unlink(missing_ok=True)
        raise
    save_atomic(backup_root / 'LATEST',
                (str(dest) + '\n').encode('utf-8'), 0o600)
    print('Installed v%s; backup: %s' % (VERSION, dest))
    restart(args)


def rollback(args):
    backup_root = args.backup_dir.expanduser().resolve()
    selected = args.backup.expanduser().resolve() if args.backup else None
    if selected is None:
        latest = backup_root / 'LATEST'
        if not latest.is_file():
            raise ValueError('LATEST backup pointer missing: %s' % latest)
        selected = Path(latest.read_text(encoding='utf-8').strip()).resolve()
    manifest_file = selected / 'manifest.json'
    if not manifest_file.is_file():
        raise ValueError('Backup manifest not found: %s' % manifest_file)
    manifest = json.loads(manifest_file.read_text(encoding='utf-8'))
    if manifest.get('release') != VERSION:
        raise ValueError('Wrong backup version; expected v%s' % VERSION)
    items = manifest['files']
    # Refuse to discard user edits made after installation unless forced.
    for key, entry in items.items():
        path = Path(entry['path'])
        expected = entry['after_sha256']
        if path.exists() and sha256(path) != expected and not args.force:
            raise ValueError('%s was modified after installation. '
                             'Re-run rollback with --force to discard edits: %s'
                             % (key, path))
        if not path.exists() and not args.force:
            raise ValueError('Installed file missing: %s; use --force if intentional'
                             % path)
    if args.dry_run:
        print('Rollback dry run OK — would restore:', selected)
        return
    for key in ('printer', 'cfg', 'module', 'homing'):
        entry = items[key]
        path = Path(entry['path'])
        backup = selected / (key + '.bak')
        if entry['existed']:
            if not backup.is_file():
                raise ValueError('Backup file missing: ' + str(backup))
            shutil.copy2(backup, path)
        else:
            path.unlink(missing_ok=True)
    print('Restored original files from:', selected)
    # Avoid reusing an old backup after rollback.
    latest = backup_root / 'LATEST'
    if latest.exists() and latest.read_text(encoding='utf-8').strip() == str(selected):
        latest.unlink()
    restart(args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'rollback'))
    parser.add_argument('--klipper-dir', type=Path,
                        default=Path.home() / 'klipper')
    parser.add_argument('--config-dir', type=Path,
                        default=Path.home() / 'printer_data/config')
    parser.add_argument('--backup-dir', type=Path,
                        default=Path.home() / 'malevich-generic-diag-guard-backups')
    parser.add_argument('--backup', type=Path,
                        help='Rollback: explicit backup directory')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--force', action='store_true',
                        help='Rollback: overwrite user modifications')
    parser.add_argument('--no-restart', action='store_true',
                        help='Do not restart Klipper service')
    args = parser.parse_args()
    try:
        (install if args.action == 'install' else rollback)(args)
    except (OSError, ValueError, SyntaxError) as exc:
        print('ERROR:', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
