# Воспроизведение на другом PICASO Designer XL из GitHub

## Перед началом

Версия [v0.5.0-rc1](../../../versions/v0.5.0-rc1/) — **только host-module PB1**, не полная прошивка принтера. В каждом новом XL проверить исходный pin-map STM32F407, питание усилителя, показания PB1, полярность и геометрию четырёх Z, направление Z+ (на испытанной машине **опускает стол**), физическую область стекла, свободное место X−10/Y100, наличие штатных TMC2209/DIAG Guard и совместимого Klipper с `trigger_analog`/`trsync`. Достаточно проверить наличие `trigger_analog.py` на хосте **недостаточно**, необходима совместимая поддержка MCU. BIN в этот пакет не входит.

Параметры `threshold_mv:1493`, `TRAVEL=618` и все абсолютные XY **не универсальны**. Стол перед началом Z должен быть свободен, не находится у противоположного механического предела, сопло не должно давить на стекло. Предусмотреть физическое отключение приводов при неверном ходе.

## Получить исходники с GitHub

```bash
cd ~
git clone https://github.com/CyrilVG/malevich_mode.git
cd malevich_mode/klipper_variants/designer_xl/versions/v0.5.0-rc1
python3 -m unittest discover -s tests -v
python3 install.py check
```

Если каталог `~/klipper` или `~/printer_data/config` отличается от `/home/pi`, передайте `--home`, `--klipper-dir`, `--config-dir`. Сохраните собственные `printer.cfg`, `macros.cfg`, `xl_z_probe.cfg` и доступ к аппаратному аварийному отключению. Результат `check` — это **только проверка файлов и дубликатов, не допуск на включение моторов**.

Примеры `examples/xl_z_probe.cfg.example`, `examples/xl_g28_macro.cfg.example` и `examples/xl_bed_mesh.cfg.example` нельзя слепо копировать в другой профиль. Обновляйте существующие секции; один `[gcode_macro G28]`, без конфликтующего `[homing_override]`; до XY-хоуминга при запросе Z безопасный +Z-отвод. На другом XL порог силы должен быть независимо установлен, а пределы поиска минимальны и механически допустимы.

После контрольной проверки конкретной машины:
```bash
python3 install.py install --ack-hardware
sudo systemctl restart klipper
```

Установщик копирует **только** `payload/malevich_xl_z_probe.py` в `klippy/extras`, сохраняет резервную копию и манифест для `rollback`. Не перезаписывает пользовательские конфиги, MCU BIN, `homing.py`, DIAG Guard. Если установлен отличный локальный probe, по умолчанию откажет; `--replace-unknown` допустим только после сравнения и резервной копии. Для отката используйте точный путь к `manifest.json`, показанный установщиком, затем вручную верните совместимый старый конфиг.

**Первоначальная диагностика только без движений:**
```gcode
HELP
MALEVICH_XL_STATUS
MALEVICH_XL_ADC_DEBUG
MALEVICH_XL_ADC_STATS
```

Далее только физически наблюдаемый `G28`, и лишь после нескольких успешных тестов `Z_TILT_ADJUST PROBE_SPEED=0.15 HORIZONTAL_MOVE_Z=2 RETRIES=0`. Не начинайте с длинного Z_TILT или BED_MESH. Любые `Timer too close`, `No trigger on probe after full movement`, `insufficient ADC samples` требуют остановить испытания, а не увеличивать слепо ход или отключать защиты.

## Доработка непосредственно на GitHub

История экспериментов неизменяема: `research/pb1_probe_2026-11/history/` — архив, не модифицируйте его при разработке. Отправная точка новой версии — `versions/v0.5.0-rc1/`. Делайте новую папку `versions/v0.5.1-rc1/` или ветку Git и PR; не подменяйте побайтно зафиксированный `v0.5.0-rc1`.

```bash
cd ~/malevich_mode
git switch -c feature/xl-probe-next
# создать новую версию из v0.5.0-rc1, изменить, дополнить тесты
git add klipper_variants/designer_xl
git commit -m "xl: improve PB1 probe with tests"
git push -u origin feature/xl-probe-next
```

Тестируйте функцию на одной машине и фиксируйте её точный лог, checksum исходника и MCU BIN. Для нескольких принтеров храните отдельные проверенные аппаратные профили; **не меняйте общие настройки другой модели** ради одной XL. За отдельный XYE DIAG Guard отвечает `klipper_variants/designer_xl/CURRENT.md`, а за probe — `CURRENT_PROBE.md`.
