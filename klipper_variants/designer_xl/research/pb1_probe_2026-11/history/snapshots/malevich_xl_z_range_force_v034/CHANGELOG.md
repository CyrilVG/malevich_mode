# v0.3.4 diagnostic companion

- `XL_Z_RANGE_CHECK`: previews both nominal Z directions and full 1.5x G28 search, no movements.
- `XL_Z_BIDIR_PULSE`: gated short Z+/- pulse with synthetic home cleared on exit; no Z endstop discovery.
- `XL_FORCE_GRID_START/STATUS/RECORD/TABLE/RESET`: 10 manual scale readings with ADC range clipping, p05-p95 stability, live target feedback and CSV export.
- Additive install only: one new Klipper extras module, one new cfg include, printer.cfg include line; previous MCU probe v0.3.3 and DIAG Guard untouched.
- Default 1.6–3.3V request maps to practical unloaded level..max 3.10V; cannot sample positive compressive load below unloaded zero or clipped ADC 3.3V.
- 16 offline tests: no hardware validation yet.
