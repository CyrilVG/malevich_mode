## v0.3.5 — 2026-11-13
- Added independent Klipper module `malevich_xl_force_auto` for staged ten-point scale calibration.
- Motor-driven Z− moves are stopped by native MCU `trigger_analog`/`trsync` through `homing.HomingMove` (not host-side ADC polling).
- First no-load point automatically recorded at 0 g; each next point requires one `XL_FORCE_AUTO_RECORD GRAMS=...`, which automatically starts the next stage.
- Stage movement caps 0.25 mm, 0.04 mm per MCU-protected move, 1.6 mm total, 0.15 mm/s speed; 3.1 V ADC ceiling; mass cap 500 g.
- `XL_FORCE_AUTO_ABORT`, `XL_FORCE_AUTO_RELEASE`, `XL_FORCE_AUTO_TABLE`, CSV log of each point.
- Additive installer with strict probe v0.3.3 sha256 verification, backup and rollback. Does not change `G28`, probe module, `homing.py`, MCU firmware.
- Simulated tests only; first mechanical run not yet conducted.
