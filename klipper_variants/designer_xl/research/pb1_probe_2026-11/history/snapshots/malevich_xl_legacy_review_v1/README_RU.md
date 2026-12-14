# PICASO Designer XL — проверка старого MCU Z-probe

## Ключевое открытие

Установленный `malevich_xl_z_probe.py` использует `trigger_analog.MCU_trigger_analog` и фильтр на STM32. Это **не** старый хостовый прототип. `malevich_xl_force_cal.py` обращается к `self.probe._trigger`, а при замене файла на v0.2.2 возникнет несовместимость. Кроме того, старый модуль содержит ограничения скорости, хода и проверку четырёх двигателей Z; их нет в новой хостовой реализации. **Не запускать прежние `install.sh`, `enable.sh`, `switch-z` для замены действующего Z.**

## Команды без изменения активного Klipper

Поместить архив в `/home/pi/`, затем:

```bash
cd /home/pi
unzip -o malevich_xl_legacy_review_v1.zip
cd malevich_xl_legacy_review_v1
python3 review.py audit | tee ~/xl_probe_review.txt
python3 review.py backup
python3 review.py stage
```

`stage` делает дополнительный бэкап и складывает v0.2.2 в `~/malevich-xl-probe-stage/` **вне** дерева Klipper и CFG. Никаких изменений активной системы и перезапусков.

Для устранения единственного подтверждённого конфликта G28 (после осмотра `audit`):

```bash
python3 fix_duplicate_g28.py              # сухой прогон
python3 fix_duplicate_g28.py --apply      # только комментирует include
```

Скрипт напечатает путь к индивидуальной копии и команду `--rollback`. Если исправление уже применено, повторно не делать.

## Доступные неподвижные команды в старом MCU-модуле

```gcode
MALEVICH_XL_ADC_STATS
MALEVICH_XL_ADC_DEBUG
XL_Z_FILTER_INFO
XL_Z_TEST_BOUNDS
MALEVICH_XL_STATUS
```

Они предназначены для диагностики без перемещений, но запускать их можно только после разрешения конфликтов конфигурации и перехода Klipper в Ready. Прежде чем включать движение, отдельно проверить, что текущая прошивка действительно поддерживает `trigger_analog`, и подтвердить правильность `reference_idle_voltage`, `max_idle_deviation_mv`, преднатяжения датчика. **Не запускать `G28 Z`, `PROBE`, `XL_FORCE_APPROACH`, `Z_TILT_ADJUST` по этому документу.**

Важно: наличие файла `trigger_analog.py` не доказывает наличия соответствующей команды в прошивке STM32. Проверку MCU следует делать по логам `klippy.log` или протоколу, не перепрошивая плату.

## Что не затрагивается

Текущие профили X/Y, `macros.cfg`, `xl_force_cal.cfg`, `xl_diag_guard.cfg`, изменённый `homing.py`, `mcu.py`, все прошивки, сервисы, температура, настройки паузы/печати, любые резервные копии.

Пришлите `~/xl_probe_review.txt`, а затем вывод неподвижных команд. По нему можно принять решение, усиливать **MCU-side** реализацию или ставить хостовый probe только как экспериментальный запасной вариант.
