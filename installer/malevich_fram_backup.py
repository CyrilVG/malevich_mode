"""Read-only FM24W256 backup for an isolated Klipper configuration."""
import hashlib
import os
from . import bus

SIZE = 32768
CHUNK = 32


class FramBackup:
    def __init__(self, config):
        self.i2c = bus.MCU_I2C_from_config(config, default_addr=0x50,
                                            default_speed=100000)
        self.directory = config.get("dump_directory")
        gcode = config.get_printer().lookup_object("gcode")
        gcode.register_command("MALEVICH_FRAM_BACKUP", self.cmd_backup)

    def read(self):
        result = bytearray()
        for address in range(0, SIZE, CHUNK):
            # Two address bytes set the memory pointer; no data write follows.
            response = self.i2c.i2c_read(
                [address >> 8, address & 255], CHUNK)
            if response is None or len(response.get("response", [])) != CHUNK:
                raise RuntimeError("FRAM short read or I2C error")
            result.extend(response["response"])
        return bytes(result)

    def save(self, name, data):
        path = os.path.join(self.directory, name)
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())

    def cmd_backup(self, gcmd):
        first = self.read()
        self.save("fram_original.bin", first)
        second = self.read()
        self.save("fram_verify.bin", second)
        if first != second:
            raise gcmd.error("FRAM copies differ; both preserved")
        digest = hashlib.sha256(first).hexdigest()
        self.save("SHA256SUMS.txt", (
            digest + "  fram_original.bin\n" +
            digest + "  fram_verify.bin\n").encode())
        gcmd.respond_info("FRAM verified: 32768 bytes, SHA256 " + digest)


def load_config(config):
    return FramBackup(config)
