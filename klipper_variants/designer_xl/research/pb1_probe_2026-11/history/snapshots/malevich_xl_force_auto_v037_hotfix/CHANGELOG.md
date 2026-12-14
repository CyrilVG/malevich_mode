# 0.3.7 (2026-11-13)

- Исправлен Python импорт: `from .. import homing` заменён на `from . import homing`; загрузка при startup, а не при первом движении.
- Добавлен `XL_FORCE_AUTO_SELFTEST`: чтение наличия `extras.homing.HomingMove`, состава четырёх Z-драйверов и homed_axes без изменения состояния/движений.
- `hotfix.py` принимает только известные SHA256 версий 0.3.5 и 0.3.6, сохраняет бэкап и поддерживает rollback.
- Исправление положения `[include xl_force_auto.cfg]` относительно `SAVE_CONFIG` сохранено.
- Исправлены тесты: теперь повторяют настоящий импорт Klipper `extras.*`. В предыдущем hotfix v0.3.6 тесты ошибочно использовали `klippy.extras.*`.
- Никаких изменений MCU, основного Z-probe, homing.py, DIAG Guard и физического алгоритма калибровки.
