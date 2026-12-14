#!/usr/bin/env python3
"""Isolated, read-only FRAM backup and conservative model diagnostics."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import socket
import subprocess
import tempfile
import time

SIZE = 32768


def inspect_dump(data):
    if len(data) != SIZE:
        raise ValueError("FRAM dump must be 32768 bytes")
    def serial(offset):
        part = data[offset:offset+16].split(b"\0", 1)[0]
        if re.fullmatch(rb"[A-Z0-9]{8,16}", part):
            return part.decode("ascii")
        return None
    a, b = serial(4), serial(0x189)
    materials = []
    material_count = data[0x3c]
    for offset in range(0x400, 0x400 + 128 * min(material_count, 40), 128):
        name = data[offset:offset+32].split(b"\0", 1)[0]
        if name and all(32 <= x < 127 for x in name):
            materials.append({"offset": hex(offset), "name": name.decode("ascii")})
    return {
        "size": len(data), "sha256": hashlib.sha256(data).hexdigest(),
        "nonzero_bytes": sum(x != 0 for x in data),
        "serial_copies_present": bool(a and b),
        "serial_copies_agree": bool(a and a == b),
        "serial_prefix": a[:2] if a else None,
        "candidate_0x0003": data[3],
        "material_count_0x003c": material_count,
        "candidate_0x0074": data[0x74],
        "materials": materials,
        "model": "UNKNOWN",
        "model_reason": "No validated mapping across X, XL, XPRO and XLPRO"
    }


def verify_copies(directory):
    directory = Path(directory)
    a = (directory / "fram_original.bin").read_bytes()
    b = (directory / "fram_verify.bin").read_bytes()
    if a != b:
        raise ValueError("FRAM copies differ; operation blocked")
    report = inspect_dump(a)
    h = report["sha256"]
    expected = h + "  fram_original.bin\n" + h + "  fram_verify.bin\n"
    if (directory / "SHA256SUMS.txt").read_text() != expected:
        raise ValueError("FRAM checksum manifest mismatch")
    return report


def rpc(path, method, params=None, timeout=5):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(str(path))
        conn.sendall(json.dumps({"id": 1, "method": method,
                                 "params": params or {}}).encode() + b"\x03")
        data = bytearray()
        while b"\x03" not in data:
            chunk = conn.recv(65536)
            if not chunk:
                raise RuntimeError("Klipper API disconnected")
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                raise RuntimeError("Klipper API reply too large")
        message = json.loads(data.split(b"\x03", 1)[0])
        if "error" in message or "result" not in message:
            raise RuntimeError("Klipper API error: " + str(message))
        return message["result"]


def check_mcu(status, native):
    constants = status.get("mcu_constants", {})
    if constants.get("MCU") != "stm32f407xx":
        raise ValueError("Unexpected MCU")
    if constants.get("SERIAL_BAUD") != 250000:
        raise ValueError("Unexpected UART speed")
    if constants.get("BUS_PINS_i2c1") != "PB6,PB7":
        raise ValueError("Unexpected I2C1 pin map")
    expected = "CONFIG_STM32_FLASH_START_" + ("10000" if native else "0000") + "=y"
    if expected not in status.get("mcu_kconfig", "").splitlines():
        raise ValueError("Live MCU does not confirm the selected flash offset: " + expected)


def backup_live(klipper, serial, directory, native, python, module_path,
                address=0x50):
    # Caller must hold installer lock, stop the normal service, disconnect
    # loads and confirm physical FRAM wiring. No motion/heater sections loaded.
    if not 0x50 <= address <= 0x57:
        raise ValueError("FRAM address outside FM24W256 range")
    directory = Path(directory).resolve()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    klipper = Path(klipper).resolve()
    python = Path(python).expanduser().absolute()  # preserve virtualenv symlink
    if not python.is_file():
        raise ValueError("Klipper virtualenv Python not found: " + str(python))
    target = klipper / "klippy/extras/malevich_fram_backup.py"
    source = Path(module_path).read_text()
    compile(source, str(target), "exec")
    if target.exists() and target.read_text() != source:
        raise ValueError("Different FRAM module exists; not overwriting")
    created = not target.exists()
    if created:
        with target.open("x") as f:
            f.write(source)
    try:
        with tempfile.TemporaryDirectory(prefix="malevich-fram-") as tmp:
            tmp = Path(tmp)
            cfg = tmp / "printer.cfg"
            sock = tmp / "api.sock"
            cfg.write_text(
                "[mcu]\nserial: " + serial + "\nbaud: 250000\nrestart_method: command\n"
                "[printer]\nkinematics: none\nmax_velocity: 1\nmax_accel: 1\n"
                "[malevich_fram_backup]\ni2c_bus: i2c1\ni2c_address: " + str(address) +
                "\ni2c_speed: 100000\ndump_directory: " + str(directory) + "\n")
            with (directory / "launcher.log").open("w") as log:
                proc = subprocess.Popen(
                    [str(python), str(klipper / "klippy/klippy.py"), str(cfg),
                     "-a", str(sock), "-I", str(tmp / "tty"),
                     "-l", str(directory / "klippy.log")],
                    stdout=log, stderr=subprocess.STDOUT)
                try:
                    deadline = time.monotonic() + 60
                    last = "No API reply"
                    while time.monotonic() < deadline:
                        if proc.poll() is not None:
                            raise RuntimeError("Isolated Klipper exited")
                        try:
                            info = rpc(sock, "info")
                            last = info.get("state_message", "")
                            if info.get("state") == "ready":
                                break
                        except (OSError, RuntimeError, ValueError) as exc:
                            last = str(exc)
                        time.sleep(1)
                    else:
                        raise RuntimeError("Isolated Klipper not ready: " + last)
                    status = rpc(sock, "objects/query",
                                 {"objects": {"mcu": None}})["status"]["mcu"]
                    check_mcu(status, native)
                    rpc(sock, "gcode/script", {"script": "MALEVICH_FRAM_BACKUP"},
                        timeout=300)
                    report = verify_copies(directory)
                    (directory / "report.json").write_text(json.dumps(report, indent=2))
                    return report
                finally:
                    if proc.poll() is None:
                        proc.terminate()
                        try:
                            proc.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait()
    finally:
        if created:
            target.unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("dump", type=Path)
    a = p.parse_args()
    print(json.dumps(inspect_dump(a.dump.read_bytes()), indent=2))
