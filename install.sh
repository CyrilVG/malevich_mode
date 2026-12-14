#!/usr/bin/env bash
# Experimental branch launcher; main retains its stable SWD installer.
set -euo pipefail
if [[ $EUID == 0 ]]; then
    echo 'Запустите от пользователя Klipper (pi), без sudo.' >&2
    exit 1
fi
command -v python3 >/dev/null
command -v git >/dev/null
work=$(mktemp -d "${TMPDIR:-/tmp}/malevich-rc.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
echo 'Загружаю экспериментальную ветку Malevich Native RC1…'
git clone --depth 1 --filter=blob:none --sparse --branch native-bootloader \
    https://github.com/CyrilVG/malevich_mode.git "$work/repo"
git -C "$work/repo" sparse-checkout set installer firmware/autodetect firmware/designer_x firmware/designer_xl panel profiles
echo "Ревизия комплекта: $(git -C "$work/repo" rev-parse HEAD)"
python3 "$work/repo/installer/setup.py" "$@"
