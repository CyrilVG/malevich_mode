
# Malevich DOOM Edition 0.1 — experimental

Real femto-doom engine (08fb7e7564a551e4c2d3914f7db28a336c94c848, GPL-2.0-or-later), not a video stream or raycaster imitation.
STM32F407 runs gameplay and rendering. The first prototype uses a PC as a **read-only WAD store** over the existing FT232R at 250000 baud. No USB-host MSC implementation yet. No audio in 0.1. UART read latency can limit FPS substantially; hardware not tested.

**Bench board only. Disconnect heater, mains bed, motors and other power outputs physically before power on.** No printer GPIO other than the panel and UART is intentionally configured; inherited bootloader output states are not verified. Do not install on a working assembled printer for this test. Never erase flash, remove RDP, or write option bytes. This is a separate application at 0x08010000. Prepare known-good Native recovery USB first (separate stick). Factory loader 2.2 remains in 0x08000000–0x0800ffff. No FRAM access. If there is a boot issue, use the existing Service Mode recovery mechanism.

## Build and package

`bash doom/build.sh` (GNU ARM embedded GCC, newlib, git).
Or download raw artifact from Actions. **Do not flash the raw binary directly.** The artifact intentionally does not distribute official reference files or keys.
Use known original 5.409 and 5.517 with the existing packer:
```bash
python3 -m pip install cryptography
python3 native/pack.py --reference-5409 /path/to/5409.bin --reference-5517 /path/to/5517.bin --raw doom/build/doom.raw.bin --output doom-usb
```
Only copy image.bin and flash.me from doom-usb to FAT32 USB. Use the existing tested Native installation procedure.

## Prepare WAD (your own legally obtained Doom shareware doom1.wad)
```bash
git clone https://github.com/embedded-doom/femto-doom.git
git -C femto-doom checkout 08fb7e7564a551e4c2d3914f7db28a336c94c848
python -m pip install ./femto-doom/tools/femtowad pyserial
femtowad wad doom1.wad femto.wad --screen 120x80 --texture-shift 1
```
Python >=3.12 for converter. No game data is distributed here.
Stop Klipper if using the printer's Pi as the server. On a PC connect FTDI and select its COM port.
```bash
python doom/wad_server.py --port COM8 --wad femto.wad
```
Linux: replace COM8 with the selected /dev/serial/by-id path. For a terminal-only server use --headless.
Board displays DOOM and one bottom bar while waiting, two bars during initialization, five bars on fatal error. Engine logs appear in server console. Focus keyboard window: arrows move/turn, Ctrl fire, Space use, Esc menu, Tab automap. Local encoder left/right, click use, long press menu are experimental. Expect slow initial asset loading, no FPS guarantee.
Return by the known-good Native or factory USB image. Verify loader access before attempting on other boards.
