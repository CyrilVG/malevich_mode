#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
UPSTREAM=08fb7e7564a551e4c2d3914f7db28a336c94c848
if [ ! -d upstream/.git ]; then git clone https://github.com/embedded-doom/femto-doom.git upstream; fi
git -C upstream checkout --detach "$UPSTREAM"
test "$(git -C upstream rev-parse HEAD)" = "$UPSTREAM"
mkdir -p build
arm-none-eabi-gcc -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -std=c11 -Os -g -ffunction-sections -fdata-sections -fno-short-enums \
 -DSCREEN_WIDTH=120 -DSCREEN_HEIGHT=80 -DVIEW_WINDOW_WIDTH=120 -DVIEW_WINDOW_HEIGHT=48 -DTEXTURE_SHIFT=1 -DW_FETCH \
 -Iupstream/src -I. start.S board.c platform.c screen.c upstream/src/*.c \
 -T link.ld -nostartfiles --specs=nosys.specs -Wl,--gc-sections,-Map=build/doom.map -o build/doom.elf
arm-none-eabi-objcopy -O binary build/doom.elf build/doom.raw.bin
arm-none-eabi-size build/doom.elf
python3 - <<'PY'
import pathlib,struct
p=pathlib.Path('build/doom.raw.bin').read_bytes()
sp,pc=struct.unpack_from('<II',p)
assert sp==0x20020000 and pc&1 and 0x08010000 <= pc-1 < 0x08010000+len(p)
assert 64 <= len(p) <= 0x70000
assert p[0x1c:0x28] == bytes(12)
print('Verified relocated vectors and length:',len(p),hex(sp),hex(pc))
PY
sha256sum build/doom.raw.bin > build/SHA256SUMS
