#!/usr/bin/env python3
"""Malevich XL probe v0.2.2 deployment/audit/quarantine tool.

Deliberately does not touch MCU firmware, homing.py, X/Y macros, or services.
All mutations have an immutable per-operation rollback manifest.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import tarfile
from pathlib import Path

VERSION = '0.2.2'
INCLUDE_RX = re.compile(r'^\s*\[\s*include\s+([^\]]+)\s*\]\s*(?:#.*)?$', re.I)
SECTION_RX = re.compile(r'^\s*\[\s*([^\]]+?)\s*\]\s*(?:#.*)?$', re.I)
SAVE_CONFIG_MARKER = '#*# <---------------------- SAVE_CONFIG'
ORPHAN_NAMES = {
    'xl_inputs.cfg', 'xl_adc_test.cfg', 'xl_force_cal.cfg',
    'xl_z_target.cfg', 'xl_z_safe.cfg', 'xl_global_homing.cfg',
    'xl_inputs.py', 'xl_adc_test.py', 'xl_force_cal.py', 'xl_z_target.py',
}
PROTECTED_NAMES = {
    'printer.cfg', 'board_pins.cfg', 'macros.cfg', 'fluidd.cfg',
    'client.cfg', 'xl_z_probe.cfg', 'malevich_xl_z_probe.py',
    'xl_diag_guard.cfg', 'malevich_xl_diag_guard.py', 'homing.py',
}


def fail(message):
    raise RuntimeError(message)


def digest(p):
    h = hashlib.sha256()
    with open(p, 'rb') as f:
        for b in iter(lambda: f.read(1024 * 1024), b''):
            h.update(b)
    return h.hexdigest()


def inspect_file(path):
    if path.is_symlink():
        fail('Refusing to change symlink: %s' % path)
    if path.exists() and not path.is_file():
        fail('Not a regular file: %s' % path)


def inside(path, root):
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def read_lines(path):
    try:
        return path.read_text(encoding='utf-8', errors='replace').splitlines()
    except (PermissionError, FileNotFoundError, IsADirectoryError):
        return []


def section_index(path):
    items = []
    for lineno, line in enumerate(read_lines(path), 1):
        m = SECTION_RX.match(line)
        if m:
            items.append((m.group(1).strip().lower(), lineno))
    return items


def includes(path):
    return [(n, m.group(1).strip())
            for n, line in enumerate(read_lines(path), 1)
            if (m := INCLUDE_RX.match(line))]


def active_graph(root):
    """Trace includes, but never edit external included files."""
    start = root / 'printer.cfg'
    visited = set()
    unresolved = []
    edges = []

    def walk(path):
        path = path.resolve()
        if path in visited:
            return
        visited.add(path)
        if not path.is_file():
            unresolved.append((str(path), 'missing file'))
            return
        for line, inc in includes(path):
            pat = str(path.parent / inc)
            matches = [Path(x).resolve() for x in glob.glob(pat)]
            if not matches:
                unresolved.append((str(path), 'line %d: %s' % (line, inc)))
            for p in matches:
                edges.append((path, p, inc))
                if p.is_file():
                    walk(p)
    walk(start)
    return visited, edges, unresolved


def all_config_files(root):
    if not root.exists():
        return []
    return sorted(p for p in root.rglob('*.cfg') if p.is_file() and not p.is_symlink())


def all_include_targets(root):
    targets = {}
    for path in all_config_files(root):
        for line, inc in includes(path):
            for m in glob.glob(str(path.parent / inc)):
                target = Path(m).resolve()
                targets.setdefault(target, []).append('%s:%d' % (path, line))
    return targets


def describe(root, extras):
    active, edges, unresolved = active_graph(root)
    texts = []
    def add(s):
        texts.append(str(s))
    add('Malevich XL probe %s  |  READ-ONLY AUDIT' % VERSION)
    add('Config: %s' % root)
    add('Extras: %s' % extras)
    add('Active .cfg: %d; unresolved includes: %d' % (len(active), len(unresolved)))
    add('=== ACTIVE INCLUDE GRAPH ===')
    for f in sorted(active):
        add('  %s' % f)
    for f, msg in unresolved:
        add('  WARNING unresolved: %s: %s' % (f, msg))
    add('=== PB1 / PROBE / G28 / Z among active configs ===')
    for f in sorted(active):
        for lineno, line in enumerate(read_lines(f), 1):
            x = line.strip()
            if x.startswith('#'):
                continue
            lower = x.lower()
            if (re.search(r'(?<![a-z0-9_])pb1(?![a-z0-9_])', x, re.I)
                    or (SECTION_RX.match(x) and
                        (any(v in lower for v in ('probe', 'gcode_macro g28', 'homing_override', 'stepper_z', 'z_tilt', 'safe_z_home'))))
                    or (('endstop_pin:' in lower or 'position_endstop:' in lower)
                        and any(v in str(f).lower() for v in ('printer.cfg', 'stepper')))):
                add('  %s:%d: %s' % (f, lineno, x[:220]))
    add('=== LEGACY/XL CONFIG CANDIDATES (not automatically deleted) ===')
    all_targets = all_include_targets(root)
    candidates = find_orphans(root, extras)
    if not candidates:
        add('  none from conservative candidate list')
    for p in candidates:
        reasons = []
        if p in active:
            reasons.append('ACTIVE')
        if p.resolve() in all_targets:
            reasons.append('referenced: ' + ', '.join(all_targets[p.resolve()][:4]))
        if not reasons:
            reasons = ['orphan candidate / eligible for quarantine']
        add('  %s -> %s' % (p, '; '.join(reasons)))
    add('=== ADDITIONAL XL-LIKE FILES (review manually) ===')
    xl_like = sorted(set(p for p in all_config_files(root)
                         if re.search(r'xl|probe|adc|homing|force|diag', p.name, re.I)))
    for p in xl_like:
        add('  %s%s' % (p, ' [ACTIVE]' if p.resolve() in active else ''))
    for p in sorted(extras.glob('*xl*.py')) if extras.exists() else []:
        add('  %s' % p)
    add('=== OPTIONAL PATCH / DIAG GUARD ===')
    for p in [extras / 'malevich_xl_diag_guard.py', extras / 'homing.py', root / 'xl_diag_guard.cfg']:
        if p.exists():
            add('  EXISTS (preserved): %s' % p)
            if p.name == 'homing.py':
                patch_hits = [(n, line.strip()[:200]) for n, line in enumerate(read_lines(p), 1)
                              if any(m in line.lower() for m in ('xl diag guard', 'malevich', 'diag guard'))]
                for n, line in patch_hits[:20]:
                    add('    PATCH-MARKER %s:%d %s' % (p, n, line))
    home = root.parent.parent
    for name in ('malevich-backups', 'malevich_xl_diag_guard_v0.1', 'malevich-autodetect-v0.6'):
        p = home / name
        if p.exists():
            add('  OLD INSTALL/RECOVERY DIRECTORY (preserved): %s' % p)
    add('=== BACKUP FILES PRESERVED ===')
    backups = [p for p in root.rglob('*') if p.is_file() and
               (p.name.endswith('.backup') or p.name.endswith('.bak'))]
    add('  %d backup files (never removed automatically)' % len(backups))
    return '\n'.join(texts) + '\n'


def find_orphans(root, extras):
    found = []
    for r in (root, extras):
        if not r.exists():
            continue
        for p in r.rglob('*'):
            if p.is_file() and not p.is_symlink() and p.name in ORPHAN_NAMES:
                found.append(p.resolve())
    return sorted(set(found))


def make_session(state, action):
    state.mkdir(parents=True, exist_ok=True)
    base = datetime.datetime.now().strftime('%Y%m%d-%H%M%S') + '-%s-%d' % (action, os.getpid())
    d = state / base
    d.mkdir(mode=0o700)
    (d / 'before').mkdir()
    (d / 'quarantine').mkdir()
    return d


def save_manifest(session, data):
    p = session / 'manifest.json'
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def atomic_copy(payload, target, session, entries):
    inspect_file(target)
    if target.exists() and digest(payload) == digest(target):
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    old_hash = None
    if target.exists():
        backup = 'before/%03d' % len(entries)
        shutil.copy2(target, session / backup)
        old_hash = digest(target)
    data = payload.read_bytes()
    mode = (target.stat().st_mode & 0o777) if target.exists() else 0o644
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.malevich.', delete=False) as f:
            tmp = Path(f.name)
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    finally:
        if tmp is not None and tmp.exists():
            tmp.unlink()
    entries.append(dict(type='write', path=str(target), before=backup,
                        old_sha256=old_hash, new_sha256=digest(target)))
    return True


def atomic_text(text, target, session, entries):
    inspect_file(target)
    temp_payload = session / ('new_%03d' % len(entries))
    temp_payload.write_text(text, encoding='utf-8')
    return atomic_copy(temp_payload, target, session, entries)


def common_context(args):
    home = Path(args.home).expanduser().resolve()
    config = Path(args.config_dir).expanduser().resolve() if args.config_dir else home / 'printer_data/config'
    extras = Path(args.extras_dir).expanduser().resolve() if args.extras_dir else home / 'klipper/klippy/extras'
    state = Path(args.state_dir).expanduser().resolve() if args.state_dir else home / 'malevich-xl-probe-backups'
    return home, config, extras, state


def assert_layout(config, extras, need_extras=False):
    if not (config / 'printer.cfg').is_file():
        fail('printer.cfg not found: %s' % (config / 'printer.cfg'))
    if need_extras and not (extras / 'probe.py').is_file():
        fail('Klipper extras/probe.py not found: %s' % extras)


def do_snapshot(args):
    home, root, extras, state = common_context(args)
    assert_layout(root, extras)
    session = make_session(state, 'snapshot')
    archive = session / 'full_config_snapshot.tar.gz'
    inventory = []
    paths = [(root, 'printer_data/config'),
             (home / 'fluidd-config', 'fluidd-config'),
             (extras / 'homing.py', 'klipper/klippy/extras/homing.py'),
             (extras / 'probe.py', 'klipper/klippy/extras/probe.py'),
             (extras / 'malevich_xl_z_probe.py', 'klipper/klippy/extras/malevich_xl_z_probe.py'),
             (extras / 'malevich_xl_diag_guard.py', 'klipper/klippy/extras/malevich_xl_diag_guard.py')]
    with tarfile.open(archive, 'w:gz') as tf:
        for source, name in paths:
            if source.exists() or source.is_symlink():
                tf.add(source, arcname=name, recursive=True)
                inventory.append({'source': str(source), 'archive_path': name})
    save_manifest(session, dict(action='snapshot', entries=[], files=inventory,
                                archive=str(archive), sha256=digest(archive)))
    print('FULL CONFIG SNAPSHOT (never automatically restored): %s' % archive)
    print('SHA256: %s' % digest(archive))


def do_install(args):
    _, root, extras, state = common_context(args)
    assert_layout(root, extras, need_extras=True)
    active, _, unresolved = active_graph(root)
    if unresolved:
        fail('Unresolved config includes. Fix before install: %s' % unresolved)
    if any(any(s == 'malevich_xl_z_probe' for s, _ in section_index(f)) for f in active):
        fail('Probe section already ACTIVE. To avoid modifying a running probe, install aborted.')
    payload = Path(__file__).resolve().parent / 'payload'
    py = payload / 'malevich_xl_z_probe.py'
    cfg = payload / 'xl_z_probe.cfg'
    import py_compile
    py_compile.compile(str(py), doraise=True)
    if '[malevich_xl_z_probe]' not in cfg.read_text(encoding='utf-8'):
        fail('Probe payload CFG incomplete')
    if (root / cfg.name).is_symlink() or (extras / py.name).is_symlink():
        fail('Existing target is symlink; manual inspection required')
    session = make_session(state, 'install')
    entries = []
    try:
        atomic_copy(py, extras / py.name, session, entries)
        atomic_copy(cfg, root / cfg.name, session, entries)
    finally:
        save_manifest(session, dict(action='install', entries=entries))
    print('INSTALL staged; NO printer.cfg changes; NO service restart. Session: %s' % session)
    print('Before enabling, inspect and adjust idle_voltage in %s' % (root / cfg.name))


def active_conflicts(root):
    active, _, unresolved = active_graph(root)
    issues = []
    for f in active:
        for sect, ln in section_index(f):
            if sect in ('probe', 'bltouch', 'smart_effector', 'load_cell', 'malevich_xl_z_probe',
                        'gcode_macro xl_probe_tare', 'gcode_macro xl_probe_read',
                        'gcode_macro xl_probe_diag', 'gcode_macro xl_probe_calibrate'):
                issues.append('%s:%d active [%s]' % (f, ln, sect))
        for ln, line in enumerate(read_lines(f), 1):
            line = line.split('#', 1)[0]
            if re.search(r'(?<![a-z0-9_])pb1(?![a-z0-9_])', line, re.I):
                issues.append('%s:%d PB1: %s' % (f, ln, line.strip()))
    if unresolved:
        issues.extend('unresolved include %s %s' % x for x in unresolved)
    return issues


def do_enable(args):
    _, root, extras, state = common_context(args)
    assert_layout(root, extras, need_extras=True)
    if not (extras / 'malevich_xl_z_probe.py').is_file() or not (root / 'xl_z_probe.cfg').is_file():
        fail('Run install first')
    active, _, _ = active_graph(root)
    if (root / 'xl_z_probe.cfg').resolve() in active:
        print('Already enabled. No change.'); return
    issues = active_conflicts(root)
    if issues:
        fail('PB1/probe conflicts. No change.\n  ' + '\n  '.join(issues))
    p = root / 'printer.cfg'
    old = p.read_text(encoding='utf-8')
    if re.search(r'^\s*\[\s*include\s+xl_z_probe\.cfg\s*\]', old, re.I | re.M):
        fail('printer.cfg mentions xl_z_probe.cfg but graph is inactive: inspect manually')
    insert = '[include xl_z_probe.cfg]\n'
    idx = old.find(SAVE_CONFIG_MARKER)
    if idx >= 0:
        new = old[:idx].rstrip() + '\n\n' + insert + '\n' + old[idx:]
    else:
        new = old.rstrip() + '\n\n' + insert
    session = make_session(state, 'enable')
    entries = []
    try:
        atomic_text(new, p, session, entries)
    finally:
        save_manifest(session, dict(action='enable', entries=entries))
    print('ENABLED include only. Z endstop untouched. Service NOT restarted. Session: %s' % session)
    print('Run FIRMWARE_RESTART or RESTART manually when ready, then test XL_PROBE_DIAG.')


def do_cleanup(args):
    _, root, extras, state = common_context(args)
    assert_layout(root, extras)
    active, _, unresolved = active_graph(root)
    allrefs = all_include_targets(root)
    candidates = find_orphans(root, extras)
    eligible, held = [], []
    for p in candidates:
        reasons = []
        if p in active:
            reasons.append('ACTIVE')
        if p in allrefs:
            reasons.append('REFERENCED')
        if p.name in PROTECTED_NAMES:
            reasons.append('PROTECTED')
        if p.is_symlink():
            reasons.append('SYMLINK')
        if reasons:
            held.append((p, ', '.join(reasons)))
        else:
            eligible.append(p)
    print('=== QUARANTINE PLAN (never permanent deletion) ===')
    for p in eligible:
        print('  ELIGIBLE: %s' % p)
    for p, reason in held:
        print('  PRESERVE: %s (%s)' % (p, reason))
    print('Eligible: %d; preserved candidates: %d' % (len(eligible), len(held)))
    if unresolved:
        print('WARNING: unresolved includes: %s' % unresolved)
    if not args.apply:
        print('DRY-RUN ONLY. Re-run with cleanup --apply --confirm QUARANTINE_ORPHANS after review.')
        return
    if args.confirm != 'QUARANTINE_ORPHANS':
        fail('Explicit confirmation required: --confirm QUARANTINE_ORPHANS')
    if unresolved:
        fail('Unresolved includes; refusing to quarantine')
    if not eligible:
        print('No eligible files to quarantine.'); return
    session = make_session(state, 'cleanup')
    entries = []
    try:
        # Recompute references immediately before each move, fail closed.
        for p in eligible:
            fresh_active, _, fresh_unresolved = active_graph(root)
            fresh_refs = all_include_targets(root)
            if fresh_unresolved or p in fresh_active or p in fresh_refs or not p.is_file() or p.is_symlink():
                fail('Changed references; refusing to move %s' % p)
            quarantine = session / 'quarantine' / ('%03d_%s' % (len(entries), p.name))
            sha = digest(p)
            os.replace(p, quarantine)
            entries.append(dict(type='move', path=str(p), quarantine=str(quarantine), sha256=sha))
            print('QUARANTINED: %s -> %s' % (p, quarantine))
    finally:
        save_manifest(session, dict(action='cleanup', entries=entries))
    print('Files moved into quarantine. Session: %s' % session)


def do_switch_z(args):
    _, root, extras, state = common_context(args)
    assert_layout(root, extras, need_extras=True)
    if args.confirm != 'I_TESTED_TRSYNC_STOP':
        fail('First prove trsync stop on a safe stand. Required: --confirm I_TESTED_TRSYNC_STOP')
    active, _, unresolved = active_graph(root)
    if unresolved or (root / 'xl_z_probe.cfg').resolve() not in active:
        fail('Probe include is missing or unresolved')
    dangerous = []
    for p in active:
        for s, n in section_index(p):
            if s in ('gcode_macro g28', 'homing_override'):
                dangerous.append('%s:%d [%s]' % (p, n, s))
    if dangerous:
        fail('Custom G28 or homing_override found; manual review needed:\n' + '\n'.join(dangerous))
    if active_conflicts_except_probe(root):
        fail('Other PB1 users detected; refusing to switch Z')
    p = root / 'printer.cfg'
    lines = p.read_text(encoding='utf-8').splitlines(keepends=True)
    sections = []
    for i, line in enumerate(lines):
        m = SECTION_RX.match(line)
        if m and m.group(1).lower() == 'stepper_z':
            sections.append(i)
    if len(sections) != 1:
        fail('Exactly one [stepper_z] in printer.cfg required, found %s' % len(sections))
    start = sections[0] + 1
    end = next((i for i in range(start, len(lines)) if SECTION_RX.match(lines[i])), len(lines))
    body = lines[start:end]
    if any(re.match(r'^\s*endstop_pin\s*:\s*probe:z_virtual_endstop', ln, re.I) for ln in body):
        print('Z already configured to virtual endstop'); return
    if sum(bool(re.match(r'^\s*endstop_pin\s*:', ln, re.I)) for ln in body) != 1:
        fail('Expected one endstop_pin in [stepper_z], no modification performed')
    new_body = []
    retract_seen = False
    for ln in body:
        if re.match(r'^\s*endstop_pin\s*:', ln, re.I):
            new_body.append('endstop_pin: probe:z_virtual_endstop\n')
        elif re.match(r'^\s*position_endstop\s*:', ln, re.I):
            new_body.append('# saved by Malevich probe switch: ' + ln)
        elif re.match(r'^\s*homing_retract_dist\s*:', ln, re.I):
            new_body.append('homing_retract_dist: 0\n')
            retract_seen = True
        else:
            new_body.append(ln)
    if not retract_seen:
        new_body.append('homing_retract_dist: 0\n')
    new = ''.join(lines[:start] + new_body + lines[end:])
    session = make_session(state, 'switch_z')
    entries = []
    try:
        atomic_text(new, p, session, entries)
    finally:
        save_manifest(session, dict(action='switch_z', entries=entries))
    print('Z endstop switched ONLY; positions/speeds/steps untouched. NO restart. Session: %s' % session)
    print('IMPORTANT: review homing_speed, limits and macros before RESTART or any movement.')


def active_conflicts_except_probe(root):
    active, _, _ = active_graph(root)
    return [(str(p), n, line) for p in active
            if p.name != 'xl_z_probe.cfg'
            for n, line in enumerate(read_lines(p), 1)
            if (not line.lstrip().startswith('#') and
                re.search(r'(?<![a-z0-9_])pb1(?![a-z0-9_])', line, re.I))]


def do_rollback(args):
    session = Path(args.session).expanduser().resolve()
    manifest = session / 'manifest.json'
    if not manifest.is_file():
        fail('Session manifest missing: %s' % manifest)
    data = json.loads(manifest.read_text(encoding='utf-8'))
    if (session / 'ROLLED_BACK').exists():
        fail('Session already rolled back')
    entries = data['entries']
    # Prevent uninstalling code/config still actively included. Roll back enable first.
    if data.get('action') == 'install':
        for e in entries:
            if e['type'] == 'write' and Path(e['path']).name in ('xl_z_probe.cfg', 'malevich_xl_z_probe.py'):
                parent_cfg = Path(e['path']).parent if Path(e['path']).name == 'xl_z_probe.cfg' else None
                if parent_cfg and (parent_cfg / 'printer.cfg').exists():
                    active, _, _ = active_graph(parent_cfg)
                    if (parent_cfg / 'xl_z_probe.cfg').resolve() in active:
                        fail('Probe still active; roll back the enable session before install session')
    # Preflight: never partial rollback when a newer edit has modified the targets.
    errors = []
    for e in reversed(entries):
        p = Path(e['path'])
        if e['type'] == 'write':
            if not p.is_file() or p.is_symlink():
                errors.append('%s missing/symlink' % p)
            elif digest(p) != e['new_sha256']:
                errors.append('%s changed since install; refusing overwrite' % p)
        elif e['type'] == 'move':
            q = Path(e['quarantine'])
            if p.exists() or not q.is_file() or digest(q) != e['sha256']:
                errors.append('%s changed/missing since quarantine' % p)
    if errors:
        fail('Rollback aborted (no files changed):\n  ' + '\n  '.join(errors))
    for e in reversed(entries):
        p = Path(e['path'])
        if e['type'] == 'write':
            if e['before'] is None:
                p.unlink()
            else:
                source = session / e['before']
                if not source.is_file() or digest(source) != e['old_sha256']:
                    fail('Saved backup missing/corrupt: %s' % source)
                temp = p.with_name('.malevich-rollback-%d.tmp' % os.getpid())
                shutil.copy2(source, temp)
                os.replace(temp, p)
            print('RESTORED: %s' % p)
        elif e['type'] == 'move':
            p.parent.mkdir(parents=True, exist_ok=True)
            os.replace(e['quarantine'], p)
            print('RETURNED: %s' % p)
    (session / 'ROLLED_BACK').write_text('restored at %s\n' % datetime.datetime.now().isoformat())
    print('Rollback complete. Restart Klipper manually if you changed active configuration.')


def cli():
    ap = argparse.ArgumentParser(description='Malevich XL v0.2.2 safe install/audit/quarantine/rollback')
    ap.add_argument('--home', default=str(Path.home()), help='Printer user home (default: current user)')
    ap.add_argument('--config-dir', help='Override Klipper config path')
    ap.add_argument('--extras-dir', help='Override klippy/extras path')
    ap.add_argument('--state-dir', help='Override backup/quarantine directory')
    sub = ap.add_subparsers(dest='cmd', required=True)
    audit = sub.add_parser('audit', help='Read-only audit, prints active includes and candidates')
    audit.add_argument('--output', help='Optional text report file path')
    sub.add_parser('snapshot', help='Save full config/fluidd config and relevant Klipper module files')
    sub.add_parser('install', help='Stage module and CFG; never enable/restart')
    sub.add_parser('enable', help='Add probe include only, refusing active PB1 conflicts')
    cleanup = sub.add_parser('cleanup', help='Dry-run orphan scan by default')
    cleanup.add_argument('--apply', action='store_true', help='Move eligible files to quarantine')
    cleanup.add_argument('--confirm', default='')
    sz = sub.add_parser('switch-z', help='Opt-in switch Z endstop AFTER hardware stop tests')
    sz.add_argument('--confirm', default='')
    rb = sub.add_parser('rollback', help='Restore exactly one manifest session')
    rb.add_argument('--session', required=True)
    args = ap.parse_args()
    try:
        _, root, extras, _ = common_context(args)
        if args.cmd == 'audit':
            assert_layout(root, extras)
            report = describe(root, extras)
            print(report)
            if args.output:
                dest = Path(args.output).expanduser()
                dest.write_text(report, encoding='utf-8')
                print('Report saved: %s' % dest)
        elif args.cmd == 'snapshot':
            do_snapshot(args)
        elif args.cmd == 'install':
            do_install(args)
        elif args.cmd == 'enable':
            do_enable(args)
        elif args.cmd == 'cleanup':
            do_cleanup(args)
        elif args.cmd == 'switch-z':
            do_switch_z(args)
        elif args.cmd == 'rollback':
            do_rollback(args)
    except (RuntimeError, OSError, ValueError) as e:
        print('ERROR: %s' % e, file=sys.stderr)
        sys.exit(2)


if __name__ == '__main__':
    cli()
