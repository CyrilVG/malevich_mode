#!/usr/bin/env python3
"""Restore only host files. Native MCU rollback is official PICASO USB update."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

p = argparse.ArgumentParser(description=__doc__)
p.add_argument("--service", default="klipper")
a = p.parse_args()
if not re.fullmatch(r"[\w@.-]+", a.service):
    p.error("Invalid service name")
b = Path(__file__).resolve().parent
manifest = json.loads((b / "files.json").read_text())
subprocess.run(["sudo", "systemctl", "stop", a.service], check=True)
for name, saved in manifest.items():
    path = Path(name)
    if saved is None:
        path.unlink(missing_ok=True)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".malevich-restore")
        shutil.copy2(b / saved, temp)
        os.replace(temp, path)
print("Host files restored; Klipper remains stopped.")
print("MCU rollback: official PICASO 5.517 image.bin + empty flash.me, USB FAT32.")
