# Changelog

## v0.1.1 — reconstructed release candidate, 2026-11-16
- Rebuilt as a standalone archive with install, dry-run, automatic backups and guarded rollback.
- DIAG checks integrated into Klipper homing path (no macros.cfg G28 workaround).
- X/Y/E pre-enable, UART CHOPCONF.TOFF checks, pre-move DIAG idle sampling, X/Y-only 100 µs × 8 debounce, 0.5 mm minimum travel check.
- Status command `XL_DIAG_GUARD_STATUS` with `passes`, `blocks`, `transients`, `short_moves`.
- Fixed v0.1 Python `self.stats` dictionary conflict by using `self.diag_stats`.
- Optional `export_tested_source.sh` to preserve exact deployed v0.1 code before its rollback.
- No STM32 binary, PB1/Z probe or current/speed settings included.
- Important: original v0.1 ZIP was not available; this is a new reconstruction, not the exact tested source.

## v0.1 — previous discussion (historical notes)
- User reported 12 passing DIAG Guard homing checks and physical contact with endstops.
- A Python callback crash was found and resolved by renaming `self.stats`.
