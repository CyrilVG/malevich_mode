# Malevich XL MCU Probe Bridge v0.3.0 — техническая экспериментальная сборка

Основа: фактический `malevich_xl_z_probe.py` (SHA256 `5bee1e0d...`) из архива пользователя от 12.11.2026. **Не заменяет MCU-алгоритм порогового срабатывания**. Используются `trigger_analog`, MCU SOS/IIR и `trsync`, без изменения прошивки. Этот комплект **ещё не испытан на устройстве и не предназначен для печати до успешного прохождения стендовых тестов**.

## Отличие от host-side v0.2.2

Добавлены только Python-интерфейс `probe` и разделение проверок для `G28 Z` и `PROBE`: до этого ранее существовал лишь MCU-endstop с именем `malevich_xl_z_probe:virtual_endstop`. Существующие параметры, G-code `MALEVICH_XL_*`, четыре Z-мотора, `XL_FORCE_*`, модуль DIAG Guard и `homing.py` оставлены.

`G28 Z` **остаётся на старом** `endstop_pin: malevich_xl_z_probe:virtual_endstop`; на `probe:z_virtual_endstop` не переключать. Новый объект `probe` служит для `PROBE`, `QUERY_PROBE`, `PROBE_ACCURACY`, `PROBE_CALIBRATE`, `Z_OFFSET_APPLY_PROBE`, а также измерительных сеансов `[bed_mesh]` и `[z_tilt]`.

## Монтаж с контролем точной версии

```bash
cd /home/pi
unzip -o malevich_xl_mcu_probe_bridge_v030.zip
cd malevich_xl_mcu_probe_bridge_v030
python3 -m py_compile payload/malevich_xl_z_probe.py
python3 bridge_tool.py check
python3 bridge_tool.py install
```

`install` требует SHA256 точной старой версии, не перезапускает Klipper, не редактирует cfg, не прошивает STM32, создаёт резервную копию исходного .py и полный tar конфигов. Если hash иной — прекращает работу.

**До перезапуска Klipper** устранить два G28 из `macros.cfg`/`xl_global_homing.cfg` (оставить только проверенный G28 в `macros.cfg`), проверить конфликты с существующим `[probe]` и PB1. Нельзя одновременно подключать старый host-side `xl_z_probe.cfg` из toolkit 0.2.2. Параметры ниже добавить именно в активный `xl_z_probe.cfg` со СТАРЫМИ параметрами `threshold_mv`, `reference_idle_voltage` и т. п.; не заменять этот файл конфигом v0.2.2.

## Безопасное поэтапное включение

**Этап A (только регистрация команд):** добавить к существующему `[malevich_xl_z_probe]`:

```ini
# Optional standard Klipper Probe bridge
# Probe commands registered, motion BLOCKED until explicit enable below.
enable_probe_bridge: True
allow_probing: False
x_offset: 0
y_offset: 0
z_offset: 0.0
speed: 0.5
lift_speed: 3.0
samples: 1
sample_retract_dist: 2.0
max_probe_speed: 0.75
max_probe_travel_mm: 12.0
```

После `RESTART`, **без движения**, проверить `MALEVICH_XL_STATUS`, `MALEVICH_XL_ADC_DEBUG`, `MALEVICH_XL_ADC_STATS`, `XL_Z_FILTER_INFO`, `QUERY_PROBE`, `PROBE` должен быть заблокирован (`allow_probing: False`). Если `QUERY_PROBE` сообщает, что сначала требуется тарировка — выполнить `MALEVICH_XL_TARE` на свободном датчике.

**Этап B (проверки датчика без движения):** откалибровать штатный `reference_idle_voltage` по реальному PB1 без нагрузки и **уменьшить** `max_idle_deviation_mv`, но не автоматически по историческим измерениям. До разрешения пробирования конфиг должен удовлетворять `max_idle_deviation_mv < threshold_mv` и `2 * max_noise_mv < threshold_mv`. Например, при `threshold_mv: 70` и измеренном шуме, допускающем это: `max_idle_deviation_mv: 25`, `max_noise_mv: 15`. Это только пример, окончательные параметры по диагностике. `XL_Z_TRIGGER_TEST` доступен только при `allow_homing: False`; он использует действующий MCU trsync без движения. Отключение `allow_homing` для такого теста делать только после сохранения конфига и при гарантированно отсутствующей печати.

**Этап C (движение):** только после подтверждения корректного MCU-срабатывания и проверки физического безопасного положения можно установить `allow_probing: True` и перезапустить Klipper. Команда `PROBE` допустима только после корректного домашнего Z и с начальной координаты, где путь от текущей Z до `position_min` **не превышает** `max_probe_travel_mm`. Например, при `position_min=-5` и лимите 12 старт должен быть `Z <= 7` и `Z > -5`. При этом реальную безопасность определяет **фактическое расстояние до поверхности**, а не программная координата. Проверять на стенде, без стекла/сопла, с доступным аварийным выключением. **Не запускать обычный `PROBE` на неиспытанном механизме.**

**Этап D (после стабильной повторяемости):** добавить `[bed_mesh]` с достижимыми XY-точками; в существующем `[z_tilt]` исправить `points`, так как часть значений сейчас выходит за `position_max X=340 / Y=325`. `z_positions` — физические позиции моторов, они могут находиться вне рабочего поля. Сначала провести тест точки без Z_TILT_ADJUST. По завершении проверить `PROBE_ACCURACY`, затем карту, потом выравнивание.

## Ограничения

- Существующая MCU-фильтрация: 4 IIR-секции по 8 Гц, они **вносят задержку**, несмотря на отсутствие передачи через хост. Нельзя предполагать нулевой перебег, требуется измерение на оборудовании.
- Ограничение `max_probe_travel_mm` относится к командному расстоянию, а не к физическому зазору. Старый `G28 Z` использует отдельные устаревшие проверки, включая `max_test_travel_mm: 1650`; **этот параметр опасно велик и комплект его НЕ исправляет**.
- Старые калибровочные команды `XL_FORCE_APPROACH` физически перемещают Z по собственной схеме; в первом цикле тестирования их не запускать.
- При изменении `allow_probing` Klipper требуется перезапуск; после SAVE_CONFIG проверить, что параметры остались в нужной секции.
- Испытания в тестовом окружении без MCU не проверяют совместимость прошивки `trigger_analog`, остановку или реальную точность.
- Чтобы откатиться: `python3 bridge_tool.py rollback /home/pi/malevich-xl-mcu-probe-bridge-backups/<путь-из-установщика>` и вручную убрать настройки моста из CFG до `RESTART`.
