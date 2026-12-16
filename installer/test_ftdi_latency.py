import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import ftdi_latency as f


class FtdiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.sysfs = self.root / "sys"
        self.sysfs.mkdir()
        self.usb = self.root / "usb" / "1-1.4"
        self.node = self.usb / "1-1.4:1.0" / "ttyUSB7"
        self.node.mkdir(parents=True)
        for name, value in (("idVendor", "0403"), ("idProduct", "6001"), ("serial", "TEST123")):
            (self.usb / name).write_text(value + "\n")
        (self.node / "latency_timer").write_text("16\n")
        (self.sysfs / "ttyUSB7").symlink_to(self.node)
        self.port = self.root / "ttyUSB7"
        self.port.touch()
        self.alias = self.root / "by-id"
        self.alias.symlink_to(self.port)

    def test_selected_port_not_ttyusb0(self):
        self.assertEqual(f.locate(self.alias, self.sysfs),
                         (self.node / "latency_timer", "TEST123"))

    def test_non_ftdi_rejected(self):
        (self.usb / "idVendor").write_text("10c4\n")
        with self.assertRaises(ValueError):
            f.locate(self.alias, self.sysfs)

    def test_missing_serial_rejected(self):
        (self.usb / "serial").unlink()
        with self.assertRaises(ValueError):
            f.locate(self.alias, self.sysfs)

    def test_rule_is_scoped(self):
        rule = f.rule_text("TEST123")
        for value in ('ATTRS{idVendor}=="0403"', 'ATTRS{idProduct}=="6001"',
                      'ATTRS{serial}=="TEST123"', 'ATTR{latency_timer}="1"'):
            self.assertIn(value, rule)
        with self.assertRaises(ValueError):
            f.rule_text('bad"*')

    def test_check_does_not_write(self):
        with patch.object(f, "locate", return_value=(self.node / "latency_timer", "TEST123")), \
                patch.object(f.subprocess, "run") as run:
            self.assertFalse(f.check_ftdi(self.alias))
            run.assert_not_called()
        self.assertEqual((self.node / "latency_timer").read_text(), "16\n")

    def test_apply_and_repeat(self):
        rules = self.root / "rules"
        rules.mkdir()
        def fake_run(args, **kw):
            if args[:2] == ["sudo", "tee"]:
                Path(args[2]).write_text(kw["input"])
        with patch.object(f, "RULES", rules), \
                patch.object(f, "locate", return_value=(self.node / "latency_timer", "TEST123")), \
                patch.object(f.subprocess, "run", side_effect=fake_run) as run:
            self.assertTrue(f.configure_ftdi(self.alias))
            self.assertTrue(f.check_ftdi(self.alias))
            run.reset_mock()
            self.assertTrue(f.configure_ftdi(self.alias))
            self.assertEqual(run.call_count, 1)  # reload only, no duplicate writes
        self.assertEqual((rules / "99-malevich-ftdi-TEST123.rules").read_text(),
                         f.rule_text("TEST123"))

    def test_ambiguous_device_not_selected(self):
        with patch.object(f.glob, "glob", return_value=["a", "b"]):
            with self.assertRaises(ValueError):
                f.selected_serial()


if __name__ == "__main__":
    unittest.main()
