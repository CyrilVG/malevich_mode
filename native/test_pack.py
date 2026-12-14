import struct
import unittest
from pack import BASE, MAX, MARKER, crc16, crypt, pack, unpack_header, load_reference


class FormatTests(unittest.TestCase):
    key = bytes(range(16))
    iv = bytes(range(16, 32))

    def raw(self, n=47764):
        data = bytearray(n)
        struct.pack_into("<III", data, 0, 0x20020000, BASE + 0x101, BASE + 0x105)
        return bytes(data)

    def test_crc_known(self):
        self.assertEqual(crc16(b"123456789"), 0x4b37)

    def test_packing_and_minimum(self):
        raw = self.raw()
        image, meta = pack(raw, self.key, self.iv)
        plain = crypt(image, self.key, self.iv)
        self.assertEqual(len(image), 65536)
        self.assertEqual(meta["marker"], hex(MARKER))
        self.assertEqual(plain[:0x1c], raw[:0x1c])
        self.assertEqual(plain[0x28:len(raw)], raw[0x28:])
        self.assertEqual(unpack_header(plain)["size"], len(image))
        self.assertEqual(image, pack(raw, self.key, self.iv)[0])

    def test_corruption(self):
        image, _ = pack(self.raw(), self.key, self.iv)
        plain = bytearray(crypt(image, self.key, self.iv))
        plain[-1] ^= 1
        with self.assertRaises(ValueError):
            unpack_header(plain)

    def test_wrong_address(self):
        raw = bytearray(self.raw())
        struct.pack_into("<I", raw, 4, 0x08000101)
        with self.assertRaises(ValueError):
            pack(raw, self.key, self.iv)

    def test_invalid_vector(self):
        raw = bytearray(self.raw())
        struct.pack_into("<I", raw, 0x24, BASE + 0x301)
        with self.assertRaises(ValueError):
            pack(raw, self.key, self.iv)

    def test_maximum(self):
        with self.assertRaises(ValueError):
            pack(self.raw(MAX + 1), self.key, self.iv)

    def test_wrong_reference(self):
        with self.assertRaises(ValueError):
            load_reference(bytes(512), bytes(512))

if __name__ == "__main__":
    unittest.main()
