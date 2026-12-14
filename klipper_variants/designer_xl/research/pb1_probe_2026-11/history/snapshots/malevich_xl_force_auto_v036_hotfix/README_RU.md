# Malevich XL Force Auto v0.3.6 — hotfix

## Что исправлено

- `ModuleNotFoundError: No module named 'homing'` при `XL_FORCE_AUTO_START` в v0.3.5: `from .. import homing` загружает штатный, уже пропатченный `klippy.homing` из пакета Klipper.
- Строка `[include xl_force_auto.cfg]`, если была добавлена под `#*# <---- SAVE_CONFIG ---->`, автоматически переносится выше автогенерируемой секции. **Если строка уже перенесена вручную, конфигурация не меняется.**
- Тестовая загрузка теперь имитирует настоящую структуру Python-пакетов `klippy.extras`, чтобы ошибка импорта не могла проскочить через мок `sys.modules['homing']`.

Не затрагиваются MCU-прошивка, `malevich_xl_z_probe.py`, `homing.py`, конфигурация Z, `allow_homing`, `allow_probing`, `xl_force_auto.cfg` и порог рабочего probe 1 В. Это **исправление ошибки импорта**, а не доказательство безопасного управления движением Z.

## Установка поверх v0.3.5

Скопировать ZIP в `/home/pi` и выполнить:

```bash
cd /home/pi
unzip -o malevich_xl_force_auto_v036_hotfix.zip
cd malevich_xl_force_auto_v036
python3 -m unittest discover -s tests -v
python3 hotfix.py check
python3 hotfix.py install
sudo systemctl restart klipper.service
```

Установщик допускает **только точный SHA256 штатной v0.3.5** или уже установленной v0.3.6. Если установленный файл изменён другим патчем, установка откажет. Резервная копия создаётся в `/home/pi/malevich-force-auto-backups/`; путь выводится после установки.

## Первые проверки

После `Ready`:

```gcode
XL_FORCE_AUTO_STATUS
```

Проверить, что Z не homed, весы обнулены, сопло холодное, есть расстояние до весов **не более 0,2 мм без контакта** и в случае ошибки можно немедленно остановить двигатели. Запустить только под наблюдением:

```gcode
XL_FORCE_AUTO_START CONFIRM=1
```

Если произойдёт следующая ошибка, **не повторять движение**: сохранить traceback из `klippy.log`. Нажатие `M112` или отключение питания доступно на протяжении всего испытания. До этого исправления движение Z не успело начаться — traceback завершался на импорте.

При успешной остановке аппаратным `HIT` вводить реальное показание весов:

```gcode
XL_FORCE_AUTO_RECORD GRAMS=125
```

`125` — пример: использовать число с весов. При чрезмерном усилии, подозрительной механике или отсутствии остановки немедленно прервать испытание. Ограничение хода в v0.3.5 не является датчиком силы.

## Откат

```bash
cd /home/pi/malevich_xl_force_auto_v036
python3 hotfix.py rollback /home/pi/malevich-force-auto-backups/<папка BACKUP>
sudo systemctl restart klipper.service
```

Проверено программно на имитации Klipper и тестовых конфигах; реальную механику Z патч не испытывал.
