#!/usr/bin/env python3
"""Check or tune the selected Klipper FT232R without opening its UART."""
import argparse
import glob
from pathlib import Path
import re
import subprocess
import sys

PATTERN = "/dev/serial/by-id/usb-FTDI_FT232R_USB_UART_*-if00-port0"
SYSFS = Path("/sys/bus/usb-serial/devices")
RULES = Path("/etc/udev/rules.d")


def selected_serial(value=None):
    if value:
        return value
    candidates = sorted(glob.glob(PATTERN))
    if len(candidates) != 1:
        raise ValueError("Нужен ровно один FT232R либо --serial с путём [mcu] serial")
    return candidates[0]


def locate(serial, sysfs=SYSFS):
    """Use the actual device behind the configured port, not a ttyUSB0 guess."""
    tty = Path(serial).resolve(strict=True).name
    if not re.fullmatch(r"ttyUSB[0-9]+", tty):
        raise ValueError("Выбранный MCU не использует USB-serial: " + tty)
    node = (sysfs / tty).resolve(strict=True)
    latency = node / "latency_timer"
    if not latency.is_file():
        raise ValueError("Устройство не предоставляет latency_timer: " + tty)
    for parent in node.parents:
        vendor, product, sn = (parent / x for x in ("idVendor", "idProduct", "serial"))
        if vendor.is_file() and product.is_file():
            if vendor.read_text().strip() != "0403" or product.read_text().strip() != "6001":
                raise ValueError("Выбранный USB-serial не FT232R 0403:6001")
            if not sn.is_file():
                raise ValueError("У FTDI нет уникального USB serial; правило не создаётся")
            identity = sn.read_text().strip()
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", identity):
                raise ValueError("Небезопасный или пустой USB serial")
            return latency, identity
    raise ValueError("Не найден родительский USB-девайс выбранного MCU")


def rule_text(identity):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", identity):
        raise ValueError("Некорректный USB serial")
    return ('# Malevich: only the selected FT232R MCU transport\n'
            'ACTION=="add", SUBSYSTEM=="usb-serial", ATTRS{idVendor}=="0403", '
            'ATTRS{idProduct}=="6001", ATTRS{serial}=="' + identity +
            '", ATTR{latency_timer}="1"\n')


def check_ftdi(serial):
    try:
        latency, identity = locate(serial)
        value = latency.read_text().strip()
        rule = RULES / ("99-malevich-ftdi-" + identity + ".rules")
        print("FTDI:", identity, "| latency_timer:", value, "ms",
              "| правило Malevich:", "есть" if rule.is_file() else "не найдено")
        return value == "1"
    except (OSError, ValueError) as exc:
        print("FTDI: проверка пропущена:", exc, file=sys.stderr)
        return False


def configure_ftdi(serial):
    """Best-effort host optimization; no service restart or USB reset."""
    try:
        latency, identity = locate(serial)
        rule = RULES / ("99-malevich-ftdi-" + identity + ".rules")
        text = rule_text(identity)
        # Never overwrite unrelated rules or match all USB serial converters.
        if rule.exists() and rule.read_text() != text:
            raise ValueError("Существующее правило отличается: " + str(rule))
        if not rule.exists():
            subprocess.run(["sudo", "tee", str(rule)], input=text, text=True,
                           stdout=subprocess.DEVNULL, check=True)
        subprocess.run(["sudo", "udevadm", "control", "--reload-rules"], check=True)
        # Apply to the live selected sysfs attribute only; no udev trigger.
        current, current_id = locate(serial)
        if current != latency or current_id != identity:
            raise ValueError("FTDI изменился во время настройки; повторите проверку")
        if latency.read_text().strip() != "1":
            subprocess.run(["sudo", "tee", str(latency)], input="1\n", text=True,
                           stdout=subprocess.DEVNULL, check=True)
        if latency.read_text().strip() != "1":
            raise ValueError("latency_timer не равен 1 после записи")
        print("FTDI:", identity, "| latency_timer=1 ms |", rule)
        return True
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("Предупреждение: FTDI не оптимизирован:", exc, file=sys.stderr)
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", help="Путь serial из секции [mcu]")
    parser.add_argument("--apply", action="store_true",
                        help="Установить 1 ms и постоянное правило (только в простое)")
    parser.add_argument("--check", action="store_true", help="Только чтение (по умолчанию)")
    args = parser.parse_args()
    if args.apply and args.check:
        parser.error("--apply и --check взаимоисключающие")
    try:
        serial = selected_serial(args.serial)
    except ValueError as exc:
        parser.error(str(exc))
    return 0 if (configure_ftdi(serial) if args.apply else check_ftdi(serial)) else 1


if __name__ == "__main__":
    sys.exit(main())
