#!/usr/bin/env python3
"""Malevich XL: remove active bed mesh before G28, no homing-state hacks.

Edits only /home/pi/printer_data/config/macros.cfg ([gcode_macro G28]).
Does not change Klipper's core or the load-cell module. Does not restart Klipper.
Usage: python3 malevich_xl_g28_mesh_fix.py [--config path/to/macros.cfg]
"""
import argparse
from datetime import datetime
from pathlib import Path
import os
import re
import shutil
import tempfile


def transform(source):
    match = list(re.finditer(r'(?mi)^\[gcode_macro\s+G28\][ \t]*(?:#.*)?$', source))
    if len(match) != 1:
        raise ValueError(f'Expected one [gcode_macro G28], got {len(match)}')
    start = match[0].end()
    following = re.search(r'(?m)^\[[^\n]*\][ \t]*(?:#.*)?$', source[start:])
    end = start + following.start() if following else len(source)
    block = source[start:end]
    if not re.search(r'(?mi)^\s*rename_existing\s*:\s*G28\.1\s*$', block):
        raise ValueError('G28 macro does not rename the native command to G28.1')
    gcode = list(re.finditer(r'(?mi)^([ \t]*)gcode[ \t]*:[ \t]*$', block))
    if len(gcode) != 1:
        raise ValueError('Expected exactly one gcode: in G28 macro')
    remaining = block[gcode[0].end():]
    if re.search(r'(?mi)^[ \t]*BED_MESH_CLEAR[ \t]*(?:#.*)?$', remaining):
        first = re.search(r'(?m)^[ \t]*([A-Z][A-Z0-9_ ]+)[ \t]*$', remaining)
        if first and first.group(1).strip().upper() == 'BED_MESH_CLEAR':
            return source, False
        raise ValueError('BED_MESH_CLEAR already exists in G28; inspect order manually')
    newline = '\r\n' if '\r\n' in source else '\n'
    insertion = newline + gcode[0].group(1) + '    BED_MESH_CLEAR'
    at = start + gcode[0].end()
    # Insert directly after 'gcode:', before all other G28 commands and Jinja lines.
    return source[:at] + insertion + source[at:], True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path,
                        default=Path.home() / 'printer_data/config/macros.cfg')
    args = parser.parse_args()
    path = args.config.expanduser()
    if not path.is_file() or path.is_symlink():
        raise SystemExit(f'Invalid macros.cfg: {path}')
    original = path.read_bytes().decode('utf-8')
    new, changed = transform(original)
    if not changed:
        print('Already patched: BED_MESH_CLEAR is the first G28 command')
        return
    backup = path.with_name(path.name + '.bak-mesh-' + datetime.now().strftime('%Y%m%d-%H%M%S'))
    shutil.copy2(path, backup)
    fd, tmpname = tempfile.mkstemp(prefix='.macros-g28-', dir=str(path.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(new.encode('utf-8'))
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(path, tmpname)
        os.replace(tmpname, path)
    finally:
        if os.path.exists(tmpname):
            os.unlink(tmpname)
    print(f'Updated G28 macro: {path}')
    print(f'Backup: {backup}')
    print('Klipper console: RESTART, then G28 (no manual BED_MESH_CLEAR needed)')


if __name__ == '__main__':
    main()
