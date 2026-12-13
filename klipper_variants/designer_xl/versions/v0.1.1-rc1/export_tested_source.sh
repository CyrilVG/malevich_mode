#!/usr/bin/env bash
# Optional export of *actual* deployed v0.1 code from the machine that passed tests.
# It does not modify the printer, and is not a ready-to-install patch.
set -euo pipefail
HOME_DIR="${HOME}"
KLIPPER_DIR="${KLIPPER_DIR:-$HOME_DIR/klipper}"
CONFIG_DIR="${CONFIG_DIR:-$HOME_DIR/printer_data/config}"
source_homing="$KLIPPER_DIR/klippy/extras/homing.py"
source_module="$KLIPPER_DIR/klippy/extras/malevich_xl_diag_guard.py"
source_cfg="$CONFIG_DIR/xl_diag_guard.cfg"
for f in "$source_homing" "$source_module" "$source_cfg"; do
  [[ -r "$f" ]] || { echo "Cannot read $f" >&2; exit 1; }
done
[[ -x "$(command -v zip)" ]] || { echo "zip command is required" >&2; exit 1; }
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/tested_sources"
cp "$source_homing" "$tmp/tested_sources/homing.py"
cp "$source_module" "$tmp/tested_sources/malevich_xl_diag_guard.py"
cp "$source_cfg" "$tmp/tested_sources/xl_diag_guard.cfg"
if [[ $# -eq 1 ]]; then
  [[ -r "$1" ]] || { echo "Original homing backup not readable: $1" >&2; exit 1; }
  cp "$1" "$tmp/tested_sources/homing.original.py"
fi
cat > "$tmp/tested_sources/ABOUT.txt" <<'TXT'
SOURCE SNAPSHOT ONLY — NOT AN INSTALLER.
Collected from the working Raspberry Pi to preserve exact validated code.
No printer.cfg, logs, Wi-Fi credentials or other user data are included.
If homing.original.py was provided, it can be used to calculate an exact diff.
TXT
(cd "$tmp/tested_sources" && sha256sum homing.py malevich_xl_diag_guard.py xl_diag_guard.cfg > SHA256SUMS)
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
output="$HOME_DIR/malevich_xl_diag_guard_tested_sources_${stamp}.zip"
(cd "$tmp" && zip -q -r "$output" tested_sources)
echo "Created source snapshot: $output"
echo "NOTE: snapshot is not an installable release."
