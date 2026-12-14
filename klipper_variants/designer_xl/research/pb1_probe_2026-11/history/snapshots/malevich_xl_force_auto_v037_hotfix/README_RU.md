# Malevich XL Force Auto v0.3.7 — исправление загрузки homing

## Причина

В Klipper дополнительные модули импортируются как `extras.<module>` (см. `klippy/klippy.py`: `importlib.import_module('extras.' + module_name)`). Сам код HomingMove расположен в `klippy/extras/homing.py`.

- v0.3.5: `import homing` в момент первого движения — ошибка `No module named 'homing'`.
- v0.3.6: `from .. import homing` в момент первого движения — неверный относительный импорт за пределы корневого пакета `extras`.
- **v0.3.7:** модуль импортируется при запуске Klipper с помощью `from . import homing`. Это даёт раннюю проверку загрузки до любого движения.

## Установка поверх v0.3.5 / v0.3.6

Перенеси `malevich_xl_force_auto_v037_hotfix.zip` в `/home/pi/`:

```bash
cd /home/pi
unzip -o malevich_xl_force_auto_v037_hotfix.zip
cd malevich_xl_force_auto_v037
python3 -m unittest discover -s tests -v
python3 hotfix.py check
python3 hotfix.py install
sudo systemctl restart klipper.service
```

Скрипт допускает только известные SHA256 v0.3.5/v0.3.6 и v0.3.7. Проверяет существование `klippy/extras/homing.py`. Создаёт резервные копии с manifest+SHA256 в `/home/pi/malevich-force-auto-backups/`. Если `[include xl_force_auto.cfg]` после `SAVE_CONFIG`, переносит выше (с бэкапом); если уже правильно, не меняет `printer.cfg`.

**Не изменяются** прошивка STM32, `malevich_xl_z_probe.py`, `homing.py`, разрешения `G28 Z`/`PROBE`, DIAG Guard, config Z, установленный порог 1 В, пороги дрейфа 300 мВ.

## Проверка без движения

Когда Klipper перейдёт в `Ready`, из Fluidd:

```gcode
XL_FORCE_AUTO_SELFTEST
```

Пример результата:

```text
XL FORCE AUTO SELFTEST: import=extras.homing, HomingMove=OK, Z steppers=4, homed_axes=xy; NO MOVEMENT, NOT ARMED
```

Эта команда не движет стол, не выставляет временный Z и не активирует триггер.

## Реальный тест

Только если `SELFTEST` успешен, сам принтер и весы подготовлены: XY откалиброваны, Z НЕ homed, сопло холодное, весы обнулены, сопло над площадкой с зазором <=0.2 мм, есть возможность немедленно выполнить M112/снять питание. Запуск под наблюдением:

```gcode
XL_FORCE_AUTO_START CONFIRM=1
```

Первое движение ограничено 0.25 мм суммарно на целевую точку, с короткими участками 0.04 мм при скорости 0.15 мм/с. **Это ограничение хода, а не усилия.** Если произошёл `Shutdown`, не повторять команду без разбора нового traceback.

При удачном аппаратном HIT считать массу на весах и ввести:

```gcode
XL_FORCE_AUTO_RECORD GRAMS=125
```

Здесь 125 — **пример**, вводи фактическую массу. Следующая точка начинается автоматически. Если показания идут вне нормальной нагрузки, остановить цикл и проверить механику.

## Полный traceback при новом Internal Error

```bash
python3 - <<'PY'
from pathlib import Path
p=Path('/home/pi/printer_data/logs/klippy.log')
s=p.read_text(errors='replace')
needle='Internal Error on WebRequest: gcode/script'
pos=s.rfind(needle)
if pos < 0:
    pos=s.rfind('Internal error on command:')
print(s[pos:pos+3500] if pos >= 0 else 'No Internal Error trace found')
PY
```

## Откат

```bash
cd /home/pi/malevich_xl_force_auto_v037
python3 hotfix.py rollback /home/pi/malevich-force-auto-backups/<папка BACKUP>
sudo systemctl restart klipper.service
```

## Проверено

20 программных тестов, в том числе **импорт реального исходника Klipper `homing.py` через верхнеуровневый пакет `extras`**, воспроизведение ошибки v0.3.6, десять синтетических измерений, отсутствие HIT, selftest без движения, инсталляция/откат, перенос include. **Физическая остановка движущегося Z ещё не подтверждена.**
