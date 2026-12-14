#!/usr/bin/env python3
"""PICASO Native RC1 container tooling for the tested Service Mode 2.2.

Use locally obtained official 5.409 and 5.517 files. No vendor firmware or
cryptographic material is distributed by this repository.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

BASE = 0x08010000
MAX = 0x70000  # STM32F407VE: 512 KiB minus 64 KiB bootloader
MIN = 0x10000
MARKER = 0x4D4C5632  # board-tested Native 0.2.0 marker
SHA409 = "05e49b2720ed0788acef0bd40f6d16c826559df31d4a061af7c331d914dbbf92"
SHA517 = "c5cba4c46e6bada2b6ec1561f87479b45ebbce413c06b9706a84ec9deaaffb1f"
SHA_BOOT21 = "c8cd6d19ae425bd0556b7a089a7d15748bbe8290dce9351fffe84af0ea0b7312"
SHA_BOOT22 = "c6a0bed76e2706b9290795d97844e70bcbe4190309c57a6cf2d564155068f093"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def crc16(data):
    crc = 0xffff
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    return crc


def crypt(data, key, iv, encrypt=False):
    require(len(data) % 16 == 0, "Invalid AES block length")
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    ctx = cipher.encryptor() if encrypt else cipher.decryptor()
    return ctx.update(data) + ctx.finalize()


def unpack_header(data):
    require(MIN <= len(data) <= MAX and len(data) % 512 == 0,
            "Invalid application length for STM32F407VE")
    marker, size, expected = struct.unpack_from("<III", data, 0x1c)
    require(marker != 0 and size == len(data), "Invalid image header")
    temp = bytearray(data)
    temp[0x1c:0x28] = bytes(12)
    require(crc16(temp) == expected, "Invalid application CRC")
    return {"size": size, "marker": hex(marker), "crc16": f"{expected:04X}"}


def load_reference(old, current):
    require(sha(old) == SHA409, "Reference 5.409 SHA256 mismatch")
    require(sha(current) == SHA517, "Reference 5.517 SHA256 mismatch")
    block = old[0x487e8:0x487e8 + 0x894e]
    prefix = struct.pack("<II", 0x20000448, 0x080087bd)[:7]
    mask = bytes(a ^ b for a, b in zip(block, prefix))
    def decode(blob):
        return bytes(v ^ mask[i % len(mask)] for i, v in enumerate(blob))
    boot21 = decode(block)
    require(sha(boot21) == SHA_BOOT21, "Unexpected embedded loader 2.1")
    key, iv = boot21[0x7340:0x7350], boot21[0x7330:0x7340]
    plain = crypt(current, key, iv)
    unpack_header(plain)
    require(crypt(plain, key, iv, True) == current, "Reference roundtrip failed")
    boot22 = decode(plain[0x493b0:0x493b0 + 0x8672])
    require(sha(boot22) == SHA_BOOT22, "Unexpected embedded loader 2.2")
    require(struct.unpack_from("<I", boot22, 0x34)[0] == 0x202,
            "Expected Service Mode 2.2")
    require(boot22[0x6430:0x6440] == key and boot22[0x6420:0x6430] == iv,
            "Loader parameters differ")
    return key, iv


def pack(raw, key, iv):
    require(64 <= len(raw) <= MAX, "Raw application length invalid")
    sp, reset, nmi = struct.unpack_from("<III", raw)
    require(0x20000000 < sp <= 0x20020000 and sp % 4 == 0,
            "Invalid SRAM stack pointer")
    require(reset & 1 and BASE <= (reset & ~1) < BASE + len(raw),
            "Expected 64 KiB relocated Thumb application")
    reserved = struct.unpack_from("<III", raw, 0x1c)
    require(all(v in (0, nmi) for v in reserved),
            "Unexpected reserved vector entries; do not overwrite live vectors")
    size = max(MIN, (len(raw) + 511) // 512 * 512)
    require(size <= MAX, "Application exceeds 512 KiB MCU flash")
    plain = bytearray(raw.ljust(size, b"\x00"))
    plain[0x1c:0x28] = bytes(12)
    checksum = crc16(plain)
    struct.pack_into("<III", plain, 0x1c, MARKER, size, checksum)
    result = crypt(bytes(plain), key, iv, True)
    decoded = crypt(result, key, iv)
    require(decoded == plain, "Container roundtrip failed")
    meta = unpack_header(decoded)
    require(decoded[:0x1c] == raw[:0x1c] and
            decoded[0x28:len(raw)] == raw[0x28:], "Unexpected application modification")
    meta.update(raw_sha256=sha(raw), image_sha256=sha(result),
                raw_bytes=len(raw), address=hex(BASE), loader="2.2",
                hardware_status="RC; new builds require hardware testing")
    return result, meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-5409", type=Path, required=True)
    parser.add_argument("--reference-5517", type=Path, required=True)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    key, iv = load_reference(args.reference_5409.read_bytes(),
                             args.reference_5517.read_bytes())
    image, meta = pack(args.raw.read_bytes(), key, iv)
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "image.bin").write_bytes(image)
    (args.output / "flash.me").write_bytes(b"")
    (args.output / "verification.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
