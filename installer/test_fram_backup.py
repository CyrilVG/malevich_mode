import hashlib
from pathlib import Path
import tempfile
import unittest
from fram_backup import inspect_dump, verify_copies, check_mcu, SIZE

class FramTests(unittest.TestCase):
    def test_analysis_is_conservative(self):
        b = bytearray(SIZE)
        b[4:18] = b"XX123456789012"
        b[0x189:0x197] = b"XX123456789012"
        b[0x3c] = 8
        b[0x400:0x403] = b"ABS"
        r = inspect_dump(b)
        self.assertEqual(r["model"], "UNKNOWN")
        self.assertTrue(r["serial_copies_agree"])
        self.assertEqual(r["material_count_0x003c"], 8)
        self.assertEqual(r["materials"][0]["name"], "ABS")

    def test_two_copies_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            b = bytes(SIZE)
            (p / "fram_original.bin").write_bytes(b)
            (p / "fram_verify.bin").write_bytes(b)
            h = hashlib.sha256(b).hexdigest()
            (p / "SHA256SUMS.txt").write_text(
                h + "  fram_original.bin\n" + h + "  fram_verify.bin\n")
            self.assertEqual(verify_copies(p)["size"], SIZE)
            (p / "fram_verify.bin").write_bytes(b[:-1]+b"X")
            with self.assertRaises(ValueError):
                verify_copies(p)

    def test_wrong_size(self):
        with self.assertRaises(ValueError):
            inspect_dump(bytes(1024))

    def test_native_mcu_gate(self):
        s = {"mcu_constants": {"MCU": "stm32f407xx", "SERIAL_BAUD": 250000,
                               "BUS_PINS_i2c1": "PB6,PB7"},
             "mcu_kconfig": "CONFIG_STM32_FLASH_START_10000=y\n"}
        check_mcu(s, True)
        with self.assertRaises(ValueError):
            check_mcu(s, False)

if __name__ == "__main__":
    unittest.main()
