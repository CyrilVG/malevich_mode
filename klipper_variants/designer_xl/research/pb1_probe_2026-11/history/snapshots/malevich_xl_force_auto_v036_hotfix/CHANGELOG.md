## v0.3.6 hotfix — 2026-11-13
- Fix traceback `ModuleNotFoundError: No module named 'homing'` in `XL_FORCE_AUTO_START` line 132: use package-relative import from `klippy.homing`.
- Hotfix preserves user-adjusted printer.cfg when include already precedes SAVE_CONFIG; relocates it when misplaced.
- SHA-guarded targeted installation and rollback.
- Adds package-accurate import smoke test and SAVE_CONFIG placement tests.
- No new functionality and no changes to existing MCU probe or force grid configuration.
