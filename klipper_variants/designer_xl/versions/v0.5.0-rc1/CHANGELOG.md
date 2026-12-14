# Changes in v0.5.0-rc1 (16-Nov-2026)

- Consolidated v0.4 probe, park-tare session v2, two-stage G28, two-stage standard PROBE, motion correction v3 into one installable host module.
- G28: bed lowered +Z3 before XY; short fine-phase retract 0.6mm and maximum 1.5mm travel; calibrated thresholds +200/+1493mV.
- PROBE: preserve on-glass XY after lone PROBE, guard glass bounds and restrict per-stage Z descent; PROBE coarse limit 8mm, fine 4mm (example configuration).
- Reverted ADC grouping to `batch_num=1`; batch_num=8 failed tare on live hardware.
- Added strict installer with backups/rollback and dedicated examples; no automatic machine-specific config replacement.
- Documented FT232R 16->1ms tweak, unresolved Timer too close and z_tilt plane-only limitation.
