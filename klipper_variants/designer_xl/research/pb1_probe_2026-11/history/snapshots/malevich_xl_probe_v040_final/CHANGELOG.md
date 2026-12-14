# v0.4.0 — 2026-11-13

- Force threshold +1493 mV ≈1 kgf from user-supplied 10-point scales data, not universal device calibration.
- Off-bed PB1 tara compares to persisted most recent successful value (±500 mV); `XL CHECK MECHANIC FAILURE` fail-closed; explicit reset/status and durability between Klipper restarts.
- Preserve ADC headroom check: near upper rail the requested threshold is rejected rather than silently saturating.
- Enable stock `PROBE` with MCU-side trigger_analog, park-tare for each point; bed_mesh section and in-range z_tilt coordinates.
- Replace unsafe native `G28.1 Z` call by `XL_Z_HOME_LIMITED` (at most 2 mm approach; requires operator positioning near surface).
- G28.1 Z still disabled by `allow_homing:False`.
- Reduce `position_min` to -0.5 mm to bound missed PROBE once Z is already homed.
- Transactional installer; SHA allowlist, backups, idempotency, rollback, SAVE_CONFIG boundary handling.
