# Validation log — selected observations from this conversation

## 16-Nov-2026 — G28 after v3, before FTDI tuning
- 16:20 successful G28: PREHOME bed lowered 3mm; tare 1.57304V; coarse +200mV HIT after 1.870mm; fine +1493mV HIT; Z=0 then Z=2.
- Repeated `Z_TILT_ADJUST` generated `MCU shutdown: Timer too close` during multi-point session. Raspberry Pi vcgencmd throttled=0x0. No proof of exact root cause.
- `bytes_retransmit=5332` and `bytes_invalid=40` on one MCU shutdown dump; accumulated counters, not an isolated causal event.

## 16-Nov-2026 — shortened G28 fine stage
- G28 macro: RETRACT 2.0 -> 0.6mm; FINE_TRAVEL 4.0 -> 1.5mm; rate unchanged 0.15 mm/s.
- At 16:56 successful fast/fine G28 with short retract.
- PROBE coarse travel increased from 5 to 8mm following `No trigger on probe after full movement` at Z=0; subsequent XY point had Timer too close. This is not evidence that the 8mm limit is safe for arbitrary geometry.

## FT232R and ADC batching
- Initial /sys/bus/usb-serial/devices/ttyUSB0/latency_timer=16; manually changed to 1.
- Before: srtt ~37..66ms in late stats; immediately after ~30ms; later stats with batch_num=8 showed srtt ~1ms, no retransmits, but a regression in ADC tare.
- `batch_num=8` caused `XL Z tare rejected: insufficient ADC samples (8/25)` on G28.
- Reverted to `batch_num=1`, Klipper full service restart. Observed ADC_DEBUG: last_240ms=60, last_1s=251, estimated_rate=250Hz, last_age=0.003s; noise p05-p95 6.45mV/240ms.
- 17:35 G28 after revert succeeded: tare 1.57062 V; coarse moved 13.811mm; fine +1493mV, retract Z=2.

## Z_TILT after revert
- 17:36 four points completed, no Timer too close: Z [0.0125,0.1750,0.0475,0.1425]; range 0.1625mm.
- 17:45 repeated four points completed, no Timer too close: Z [0.00125,0.1525,0.0625,0.1675]; range 0.16625mm.
- Stable opposite-diagonal error approx 0.256mm in sum-of-diagonals; plane fitting `z_tilt` cannot eliminate non-planarity.

## NOT VERIFIED
- long-term reliability under continuous prints; final resolution of Timer too close;
- standalone PROBE and BED_MESH_CALIBRATE after final motion v3;
- general applicability to different PICASO board revisions;
- proposed MCU firmware enhancement to stream ADC readings on demand;
- independent four-corner leveling / saddle correction.
