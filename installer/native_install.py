"""Native host installer: never calls OpenOCD and never writes MCU flash."""
import datetime
import fcntl
import glob
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from fram_backup import backup_live, rpc


def select_serial(value):
    candidates = sorted(glob.glob(
        "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_*-if00-port0"))
    if value:
        serial = value
    elif len(candidates) == 1:
        serial = candidates[0]
    else:
        raise ValueError("Укажите единственный FT232R через --serial")
    if (not serial.startswith("/dev/serial/by-id/") or
            not Path(serial).exists() or any(c.isspace() for c in serial)):
        raise ValueError("Некорректный serial-порт")
    return serial


def run_native(a, h):
    """Reuse the existing profile, panel, DIAG Guard and XL probe planners."""
    payload = Path(__file__).resolve().parents[1]
    interactive = sys.stdin.isatty()
    serial = select_serial(a.serial)
    model = a.printer_model
    if not model and interactive:
        model = h.ask_choice("Подтвердите модель вручную (FRAM пока не определяет её):",
                             [("X", "Designer X / XPRO"), ("XL", "Designer XL / XLPRO")])
    if model not in ("X", "XL"):
        raise ValueError("Native требует --printer-model X|XL; FRAM не выбирает профиль")
    count = a.nozzle_count
    if not count and interactive:
        count = {"1": "single", "2": "dual"}.get(h.ask_choice(
            "Сколько сопел?", [("1", "Одно"), ("2", "Два; сохранить свой конфиг")]))
    if count not in ("single", "dual"):
        raise ValueError("Укажите --nozzle-count single|dual")
    if count == "dual" and not a.keep_config:
        raise ValueError("Для PRO готовый профиль пока отсутствует; нужен --keep-config")
    if not a.keep_config and not a.install_profile:
        if not interactive:
            raise ValueError("Укажите --install-profile или --keep-config")
        a.keep_config = not h.ask_yes_no("Установить новый профиль и макросы? "
                                        "Нет — сохранить текущий конфиг.", False)
    if not re.fullmatch(r"[\w@.-]+", a.service):
        raise ValueError("Некорректное имя сервиса")
    if not a.config.is_file() and a.keep_config:
        raise ValueError("Нельзя сохранить отсутствующий printer.cfg")
    if not (a.klipper / "klippy/extras/display/display.py").is_file():
        raise ValueError("Не найден установленный Klipper host")
    if not (a.config.parent / "fluidd.cfg").is_file() and not a.keep_config:
        raise ValueError("Для профиля необходим fluidd.cfg")
    gcodes = a.config.resolve().parent.parent / "gcodes"
    selected = (h.plan_config(a.config, serial, gcodes) if a.keep_config else
                h.install_profile(a.config, serial, gcodes, payload, model))
    guard, guard_on, reason = h.diag_guard_plan(
        a.config, a.klipper, payload, selected, a.diag_guard)
    zplan, z_on = h.xl_z_probe_plan(
        model, a.klipper, payload, not a.keep_config,
        a.skip_xl_z_probe_module)
    planned = dict(selected)
    planned.update(guard)
    planned.update(zplan)
    planned.update(h.driver_plan(a.klipper, payload))
    planned.update(h.panel_bundle_plan(payload))
    print("Native RC1: модель", model, "| сопел", count,
          "| DIAG Guard", guard_on, reason, "| XL Z-probe", z_on)
    print("Файлов в плане:", len(planned))
    if a.check:
        h.check_ftdi(serial)
        print("Проверка host-плана завершена; MCU и файлы не изменены.")
        return
    if not interactive:
        raise ValueError("Native RC1 требует интерактивного подтверждения стенда")
    if not h.ask_yes_no("Native уже установлен с USB, версия Service Mode 2.2, "
                        "двигатели/нагреватели/силовые нагрузки отключены, "
                        "FM24W256 подключена к PB6/PB7, адрес подтверждён, "
                        "внешний RFID отключён? Есть флешка с официальной 5.517?", False):
        raise ValueError("Установка отменена до любых изменений")
    if model == "XL" and not a.keep_config:
        if not h.ask_yes_no("XL-профиль содержит стендовые значения PB1/Z и "
                            "требует индивидуальной калибровки до движения и печати. "
                            "Установить профиль?", False):
            raise ValueError("Установка отменена; используйте --keep-config")
    # Ensure the service is really the intended Klipper installation.
    service = h.run(["systemctl", "show", a.service, "-p", "ExecStart", "--value"],
                    capture_output=True, text=True).stdout
    envfiles = h.run(["systemctl", "show", a.service, "-p", "EnvironmentFiles", "--value"],
                     capture_output=True, text=True).stdout
    import shlex
    for filename in re.findall(r"(\S+)\s+\(ignore_errors=", envfiles):
        for line in Path(filename).read_text().splitlines():
            if re.match(r"^\s*[A-Za-z_][A-Za-z_0-9]*=", line):
                key, value = line.split("=", 1)
                value = " ".join(shlex.split(value))
                service = service.replace("${" + key.strip() + "}", value).replace("$" + key.strip(), value)
    for required in (a.klipper.resolve() / "klippy/klippy.py", a.config.resolve(), a.socket.resolve()):
        if str(required) not in service:
            raise ValueError("Сервис использует другие пути: " + str(required))
    # Do not stop a running print; inactive/stale API is expected on first installation.
    if subprocess.run(["systemctl", "is-active", "--quiet", a.service]).returncode == 0:
        try:
            status = rpc(a.socket, "objects/query",
                         {"objects": {"print_stats": None, "idle_timeout": None}})["status"]
        except (OSError, RuntimeError, ValueError, KeyError) as exc:
            print("Не удалось проверить состояние старого host:", exc)
            if not h.ask_yes_no("Печать точно остановлена и нагрузки отключены?", False):
                raise ValueError("Состояние печати не подтверждено")
        else:
            if (status.get("print_stats", {}).get("state") in ("printing", "paused")
                    or status.get("idle_timeout", {}).get("state") == "Printing"):
                raise ValueError("Завершите печать перед установкой")
    # No OpenOCD or SWD probing; sudo controls the host service and FTDI tuning.
    lock = (Path.home() / ".malevich-install.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise ValueError("Установка уже выполняется")
    try:
        h.run(["sudo", "-v"])
        backup = Path.home() / "malevich-backups" / datetime.datetime.now().strftime(
            "%Y%m%d-%H%M%S-%f-native")
        backup.mkdir(parents=True, mode=0o700)
        print("Резервная копия:", backup, flush=True)
        h.run(["sudo", "systemctl", "stop", a.service])
        if not a.skip_ftdi_latency:
            h.configure_ftdi(serial)
        report = backup_live(a.klipper, serial, backup / "fram", True,
                             a.klippy_python,
                             payload / "installer/malevich_fram_backup.py",
                             a.fram_address)
        print("FRAM verified:", report["sha256"],
              "| model:", report["model"], flush=True)
        # A verified backup is a hard prerequisite for any active config change.
        manifest = {}
        for i, path in enumerate(planned):
            name = "file-" + str(i)
            manifest[str(path)] = name if path.exists() else None
            if path.exists():
                shutil.copy2(path, backup / name)
        (backup / "files.json").write_text(json.dumps(manifest, indent=2))
        shutil.copy2(payload / "installer/restore_native.py", backup / "restore_native.py")
        (backup / "selection.json").write_text(json.dumps({
            "method": "native", "model": model, "nozzle_count": count,
            "profile_installed": not a.keep_config, "fram_sha256": report["sha256"],
            "diag_guard_installed": guard_on, "xl_z_probe_module_installed": z_on,
        }, indent=2))
        try:
            moves = {p: h.cfg_backup_path(p)
                     for p in getattr(selected, "backup_paths", ()) if p.exists()}
            for path, dest in moves.items():
                os.replace(path, dest)
            for path, value in planned.items():
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(path.name + ".malevich-new")
                temp.write_text(value)
                if path.exists():
                    shutil.copymode(path, temp)
                elif path in moves:
                    shutil.copymode(moves[path], temp)
                os.replace(temp, path)
            gcodes.mkdir(parents=True, exist_ok=True)
            print("Host-конфиги установлены. FRAM сохранена. "
                  "Klipper оставлен остановленным до проверки подключения.")
            print("Host-откат: python3", backup / "restore_native.py",
                  "--service", a.service)
            if a.native_start:
                h.run(["sudo", "systemctl", "start", a.service])
                h.ready(a.socket)
                print("Klipper ready. Не выполняйте G28/нагрев до калибровки.")
        except BaseException:
            subprocess.run(["sudo", "systemctl", "stop", a.service], check=False)
            print("Klipper остановлен. Host-откат: python3",
                  backup / "restore_native.py", "--service", a.service,
                  file=sys.stderr)
            raise
    finally:
        lock.close()
