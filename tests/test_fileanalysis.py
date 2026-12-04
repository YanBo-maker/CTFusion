"""文件分析模块的单元测试 + 页签离屏冒烟测试。"""

from __future__ import annotations

import base64
import io
import os
import random
import struct
import sys
import tempfile
import time
import unittest
import wave
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import (  # noqa: E402
    audio,
    bkcrack,
    codefmt,
    fileparse,
    jwt_tool,
    lsb,
    stegsolve,
    zipcrack,
)
from core.analysis import digests, entropy, interpret_at, strings  # noqa: E402
from core.detect import detect_encodings  # noqa: E402
from core.filetype import identify  # noqa: E402


def png_bytes(trailing: bytes = b"", bad_crc: bool = False) -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, body: bytes, corrupt: bool = False) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        if corrupt:
            crc ^= 0xFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (sig + chunk(b"IHDR", ihdr, bad_crc)
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
            + chunk(b"IEND", b"") + trailing)


def png_text_bytes() -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    text = b"Comment\x00flag{png_text}"
    return (sig + chunk(b"IHDR", ihdr) + chunk(b"tEXt", text)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


def wav_lsb_bytes() -> bytes:
    message = b"flag{wav_lsb}"
    bits = [(byte >> shift) & 1 for byte in message for shift in range(7, -1, -1)]
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(8000)
        wav.writeframes(bytes(bits))
    return buf.getvalue()


def png_exif_bytes() -> bytes:
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    tiff = b"II\x2a\x00" + struct.pack("<I", 8)
    entry = struct.pack("<HHI", 0x010F, 2, 6) + struct.pack("<I", 26)
    ifd = struct.pack("<H", 1) + entry + struct.pack("<I", 0)
    payload = tiff + ifd + b"Canon\x00"
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (sig + chunk(b"IHDR", ihdr) + chunk(b"eXIf", payload)
            + chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00"))
            + chunk(b"IEND", b""))


def png_sized(width: int, height: int) -> bytes:
    """构造一个 RGB PNG,用于测试 IHDR 宽高被篡改后的推断。"""
    sig = b"\x89PNG\r\n\x1a\n"

    def chunk(ctype: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

    raw = b"".join(
        b"\x00" + b"".join(bytes([x % 256, y % 256, 0]) for x in range(width))
        for y in range(height)
    )
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (sig + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw))
            + chunk(b"IEND", b""))


# 8x8 progressive JPEG(由 Pillow 生成后固化,避免测试依赖 Pillow)
PROGRESSIVE_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAYEBQYFBAYGBQYHBwYIChAKCgkJChQODwwQFxQYGBcU"
    "FhYaHSUfGhsjHBYWICwgIyYnKSopGR8tMC0oMCUoKSj/2wBDAQcHBwoIChMKChMoGhYaKCgoKCgo"
    "KCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCgoKCj/wgARCAAIAAgDASIA"
    "AhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAAAAb/xAAUAQEAAAAAAAAAAAAAAAAAAAAB/9oADAMBAAIQ"
    "AxAAAAGaA//EABYQAAMAAAAAAAAAAAAAAAAAAAADBP/aAAgBAQABBQJMp//EABcRAAMBAAAAAAAA"
    "AAAAAAAAAAACBBP/2gAIAQMBAT8BjofM/8QAFxEAAwEAAAAAAAAAAAAAAAAAAAIDEf/aAAgBAgEB"
    "PwGl30//xAAVEAEBAAAAAAAAAAAAAAAAAAAAMf/aAAgBAQAGPwKP/8QAFRABAQAAAAAAAAAAAAAA"
    "AAAAADH/2gAIAQEAAT8hmf/aAAwDAQACAAMAAAAQ/wD/xAAWEQADAAAAAAAAAAAAAAAAAAAAESH/"
    "2gAIAQMBAT8QT0//xAAVEQEBAAAAAAAAAAAAAAAAAAAAQf/aAAgBAgEBPxCi/8QAFRABAQAAAAAA"
    "AAAAAAAAAAAAAPH/2gAIAQEAAT8QmP/Z"
)

# 3 帧 2x2 GIF(由 Pillow 生成后固化)
THREE_FRAME_GIF = base64.b64decode(
    "R0lGODlhAgACAIAAAAAAAAAAACH/C05FVFNDQVBFMi4wAwEAAAAh+QQABQAAACwAAAAAAgACAAAI"
    "BwABBBAwICAAIfkEAAUAAAAsAAAAAAIAAgAACAcAAwgYACAgACH5BAAFAAAALAAAAAACAAIAAAgH"
    "AAUMABAgIAA7"
)


def jpg_bytes(trailing: bytes = b"") -> bytes:
    app0 = struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sos = struct.pack(">H", 12) + bytes([3, 1, 0, 2, 0x11, 3, 0x11, 0, 0x3F, 0])
    return b"\xff\xd8" + b"\xff\xe0" + app0 + b"\xff\xda" + sos + b"\x12\x34" + b"\xff\xd9" + trailing


def gif_bytes(trailing: bytes = b"") -> bytes:
    header = b"GIF89a"
    lsd = struct.pack("<HHBBB", 2, 2, 0x00, 0, 0)
    return header + lsd + b"\x3b" + trailing


def bmp_bytes() -> bytes:
    width, height = 2, 2
    pixel = b"\x00\x00\xff\xff" * 4
    size = 54 + len(pixel)
    header = (b"BM" + struct.pack("<IHHI", size, 0, 0, 54)
              + struct.pack("<iiiHHIIiiII", 40, width, height, 1, 24, 0,
                            len(pixel), 2835, 2835, 0, 0))
    return header + pixel


def zip_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("flag.txt", "hello misc")
    return buf.getvalue()


def zipcrypto_bytes(password: str, content: bytes = b"hello misc",
                    name: str = "flag.txt",
                    data_descriptor: bool = False) -> bytes:
    """构造一个最小 ZipCrypto 加密 ZIP,用于验证密码恢复。

    ``data_descriptor=True`` 模拟 WinRAR 常见的 bit 3 流式写入:本地头
    CRC/大小置零,真实值放在数据描述符和中央目录中,校验字节改用 DOS
    时间高字节。
    """
    name_raw = name.encode("utf-8")
    crc = zlib.crc32(content) & 0xFFFFFFFF
    flags = 1 | (0x08 if data_descriptor else 0)
    mod_time = 0x8218 if data_descriptor else 0
    mod_date = 0x5D75 if data_descriptor else 0
    keys = [0x12345678, 0x23456789, 0x34567890]
    crc_table = []
    for value in range(256):
        table_crc = value
        for _ in range(8):
            table_crc = (table_crc >> 1) ^ 0xEDB88320 if table_crc & 1 else table_crc >> 1
        crc_table.append(table_crc)

    def crc32_byte(byte: int, crc: int) -> int:
        return (crc >> 8) ^ crc_table[(crc ^ byte) & 0xFF]

    def update(byte: int) -> None:
        keys[0] = crc32_byte(byte, keys[0])
        keys[1] = ((keys[1] + (keys[0] & 0xFF)) * 134775813 + 1) & 0xFFFFFFFF
        keys[2] = crc32_byte((keys[1] >> 24) & 0xFF, keys[2])

    def encrypt(byte: int) -> int:
        temp = (keys[2] | 2) & 0xFFFF
        result = byte ^ (((temp * (temp ^ 1)) >> 8) & 0xFF)
        update(byte)
        return result

    for char in password.encode("utf-8"):
        update(char)
    check_byte = ((mod_time >> 8) & 0xFF) if data_descriptor else ((crc >> 24) & 0xFF)
    header = bytes([0] * 11 + [check_byte])
    encrypted = bytes(encrypt(byte) for byte in header + content)
    csize = len(encrypted)
    usize = len(content)
    local_crc = 0 if data_descriptor else crc
    local_csize = 0 if data_descriptor else csize
    local_usize = 0 if data_descriptor else usize
    descriptor = (struct.pack("<IIII", 0x08074B50, crc, csize, usize)
                  if data_descriptor else b"")

    local = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, flags, 0,
                        mod_time, mod_date, local_crc, local_csize,
                        local_usize, len(name_raw), 0) + name_raw + encrypted + descriptor
    central = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, flags, 0,
                          mod_time, mod_date, crc, csize, usize,
                          len(name_raw), 0, 0, 0, 0, 0, 0) + name_raw
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    return local + central + eocd


def exif_jpg_bytes() -> bytes:
    """构造带一个 EXIF 制造商标签的最小 JPEG。"""
    tiff = b"II\x2a\x00" + struct.pack("<I", 8)
    entry = struct.pack("<HHI", 0x010F, 2, 6) + struct.pack("<I", 26)
    ifd = struct.pack("<H", 1) + entry + struct.pack("<I", 0)
    payload = b"Exif\x00\x00" + tiff + ifd + b"Canon\x00"
    return (b"\xff\xd8" + b"\xff\xe1" + struct.pack(">H", len(payload) + 2)
            + payload + b"\xff\xd9")


class FileTypeTests(unittest.TestCase):
    def test_png_identify_ok(self):
        result = identify(png_bytes(), "a.png")
        self.assertEqual(result.real_name, "PNG")
        self.assertTrue(result.ext_ok)

    def test_fake_extension_detected(self):
        result = identify(png_bytes(), "a.jpg")
        self.assertEqual(result.real_name, "PNG")
        self.assertFalse(result.ext_ok)
        self.assertTrue(any("伪造" in n for n in result.notes))

    def test_png_trailing_zip(self):
        data = png_bytes(trailing=b"PK\x03\x04rest")
        result = identify(data, "a.png")
        self.assertIsNotNone(result.trailing)
        self.assertEqual(result.trailing.offset, len(png_bytes()))
        self.assertIn("ZIP", result.trailing.hint)

    def test_text_and_unknown(self):
        self.assertEqual(identify(b"hello world\n" * 10, "a.txt").real_name, "纯文本")
        self.assertEqual(identify(b"\x01\x02\x03\x04\x05", "a.bin").real_name, "未知二进制")

    def test_other_formats(self):
        self.assertEqual(identify(jpg_bytes(), "a.jpg").real_name, "JPEG")
        self.assertEqual(identify(gif_bytes(), "a.gif").real_name, "GIF")
        self.assertEqual(identify(bmp_bytes(), "a.bmp").real_name, "BMP")
        self.assertEqual(identify(zip_bytes(), "a.zip").real_name, "ZIP")
        self.assertEqual(identify(b"%PDF-1.7\n", "a.pdf").real_name, "PDF")
        self.assertEqual(identify(b"\x7fELF\x02\x01", "a.elf").real_name, "ELF")
        self.assertEqual(identify(b"7z\xbc\xaf\x27\x1cxx", "a.7z").real_name, "7Z")
        self.assertEqual(identify(b"RAR!\x1a\x07\x00xx", "a.rar").real_name, "RAR")

    def test_header_check(self):
        result = identify(png_bytes(), "a.png")
        self.assertIsNotNone(result.header)
        self.assertTrue(result.header.matched)
        self.assertEqual(result.header.offset, 0)
        self.assertEqual(result.header.name, "PNG")
        self.assertEqual(result.header.expected_hex, "89 50 4E 47 0D 0A 1A 0A")
        unknown = identify(b"\x01\x02\x03\x04", "a.bin")
        self.assertFalse(unknown.header.matched)
        self.assertEqual(unknown.header.expected, b"")

    def test_weak_magic_is_not_bmp_or_pe(self):
        self.assertEqual(identify(b"BMW is a car\r\n" * 10, "note.txt").real_name, "纯文本")
        self.assertEqual(identify(b"MZ is just text\r\n" * 10, "note.txt").real_name, "纯文本")

    def test_unicode_text_detection(self):
        cn = "你好,世界!这是一段中文提示。".encode("utf-8")
        self.assertEqual(identify(cn, "note.txt").real_name, "纯文本")
        self.assertEqual(identify(cn, "note.txt").text_encoding, "UTF-8")
        utf16 = "hello world".encode("utf-16")
        self.assertEqual(identify(utf16, "note.txt").real_name, "纯文本")
        self.assertEqual(identify(utf16, "note.txt").text_encoding, "UTF-16")

    def test_prepended_png_is_detected(self):
        data = b"GARBAGE" + png_bytes()
        result = identify(data, "note.txt")
        self.assertEqual(result.real_name, "PNG")
        self.assertEqual(result.prefix, 7)
        self.assertTrue(result.header.matched)
        self.assertEqual(result.header.offset, 7)


class FileParseTests(unittest.TestCase):
    def test_png_chunks_and_crc(self):
        nodes, end = fileparse.parse_png(png_bytes())
        titles = [n.title for n in nodes]
        self.assertIn("IHDR", titles)
        self.assertIn("IEND", titles)
        self.assertTrue(any("CRC 正确" in n.detail for n in nodes if n.title == "IHDR"))
        self.assertEqual(end, len(png_bytes()))

    def test_png_bad_crc(self):
        nodes, _ = fileparse.parse_png(png_bytes(bad_crc=True))
        ihdr = next(n for n in nodes if n.title == "IHDR")
        self.assertIn("CRC 错误", ihdr.detail)
        self.assertIn("1x1", ihdr.detail)

    def test_jpg_segments(self):
        nodes, end = fileparse.parse_jpg(jpg_bytes())
        titles = [n.title for n in nodes]
        self.assertTrue(any("APP0" in t for t in titles))
        self.assertTrue(any("SOS" in t for t in titles))
        self.assertIn("EOI 文件尾", titles)
        self.assertEqual(end, len(jpg_bytes()))

    def test_gif_and_bmp(self):
        gif_nodes, gif_end = fileparse.parse_gif(gif_bytes())
        self.assertTrue(any("逻辑屏幕" in n.title for n in gif_nodes))
        self.assertEqual(gif_end, len(gif_bytes()))
        bmp_nodes, bmp_end = fileparse.parse_bmp(bmp_bytes())
        self.assertTrue(any("BITMAPFILEHEADER" in n.title for n in bmp_nodes))
        self.assertEqual(bmp_end, len(bmp_bytes()))

    def test_zip_entries(self):
        nodes, end = fileparse.parse_zip(zip_bytes())
        titles = [n.title for n in nodes]
        self.assertTrue(any("flag.txt" in t for t in titles))
        self.assertTrue(any("EOCD" in t for t in titles))
        self.assertEqual(end, len(zip_bytes()))

    def test_progressive_jpeg_has_no_false_trailing(self):
        nodes, end = fileparse.parse_jpg(PROGRESSIVE_JPEG)
        self.assertEqual(end, len(PROGRESSIVE_JPEG))
        self.assertEqual(nodes[-1].title, "EOI 文件尾")
        self.assertIsNone(identify(PROGRESSIVE_JPEG, "a.jpg").trailing)

    def test_gif_multiframe_parse(self):
        nodes, end = fileparse.parse_gif(THREE_FRAME_GIF)
        frames = [n for n in nodes if n.title.startswith("图像帧")]
        self.assertEqual(len(frames), 3)
        self.assertEqual(end, len(THREE_FRAME_GIF))
        self.assertEqual(len(fileparse.gif_frame_offsets(THREE_FRAME_GIF)), 3)

    def test_zip_comment_with_fake_eocd(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("a.txt", "hello")
            zf.comment = b"PK\x05\x06 fake eocd in comment"
        data = buf.getvalue()
        nodes, end = fileparse.parse_zip(data)
        self.assertEqual(end, len(data))
        self.assertTrue(any(n.title == "压缩包注释" for n in nodes))

    def test_zip_pseudo_encryption_detection_and_repair(self):
        data = bytearray(zip_bytes())
        data[6] |= 1  # 只改本地头的加密位
        info = zipcrack.inspect(bytes(data))
        self.assertTrue(info.entries[0].pseudo)
        fixed, count = zipcrack.repair_pseudo_encryption(bytes(data))
        self.assertEqual(count, 1)
        self.assertFalse(fixed[6] & 1)
        with zipfile.ZipFile(io.BytesIO(fixed)) as zf:
            self.assertEqual(zf.read("flag.txt"), b"hello misc")

    def test_prefixed_zip_inspection_and_structure(self):
        prefixed = b"JUNK" * 123 + zip_bytes()
        info = zipcrack.inspect(prefixed)
        self.assertFalse(info.error)
        self.assertEqual(len(info.entries), 1)
        self.assertEqual(info.entries[0].name, "flag.txt")
        nodes, end = fileparse.parse_zip(prefixed)
        self.assertTrue(any("flag.txt" in node.title for node in nodes))
        self.assertEqual(end, len(prefixed))


class ImageAnalysisTests(unittest.TestCase):
    def test_png_info_and_crc_repair(self):
        data = png_bytes(bad_crc=True)
        info = fileparse.png_info(data)
        self.assertIsNotNone(info)
        self.assertEqual((info.width, info.height), (1, 1))
        self.assertEqual(info.color_type, 2)
        self.assertEqual(len(info.crc_errors), 1)
        fixed = fileparse.repair_png_crc(data)
        self.assertEqual(fileparse.png_info(fixed).crc_errors, [])
        self.assertTrue(fixed.endswith(png_bytes()[-12:]))

    def test_png_dimension_repair(self):
        fixed = fileparse.repair_png_dimensions(png_bytes(), 5, 7)
        info = fileparse.png_info(fixed)
        self.assertEqual((info.width, info.height), (5, 7))
        self.assertEqual(info.crc_errors, [])

    def test_png_actual_size(self):
        self.assertEqual(fileparse.png_actual_size(png_bytes()), (1, 1))

    def test_png_actual_size_when_width_tampered(self):
        data = bytearray(png_sized(100, 10))
        data[16:20] = struct.pack(">I", 10)
        crc = zlib.crc32(bytes(data[12:29])) & 0xFFFFFFFF
        data[29:33] = struct.pack(">I", crc)
        self.assertEqual(fileparse.png_actual_size(bytes(data)), (100, 10))
        data = bytearray(png_sized(100, 10))
        data[20:24] = struct.pack(">I", 20)
        crc = zlib.crc32(bytes(data[12:29])) & 0xFFFFFFFF
        data[29:33] = struct.pack(">I", crc)
        self.assertEqual(fileparse.png_actual_size(bytes(data)), (100, 10))

    def test_png_text_chunks(self):
        rows = fileparse.png_text_chunks(png_text_bytes())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].keyword, "Comment")
        self.assertIn("flag{png_text}", rows[0].text)

    def test_png_exif(self):
        rows = dict(fileparse.parse_exif(png_exif_bytes()))
        self.assertEqual(rows.get("制造商"), "Canon")

    def test_image_info(self):
        rows = dict(fileparse.image_info("PNG", png_bytes()))
        self.assertEqual(rows["尺寸"], "1 x 1")
        self.assertEqual(rows["CRC 校验"], "全部通过")
        gif_rows = dict(fileparse.image_info("GIF", gif_bytes()))
        self.assertEqual(gif_rows["帧数"], "0")

    def test_exif(self):
        rows = dict(fileparse.parse_exif(exif_jpg_bytes()))
        self.assertEqual(rows.get("制造商"), "Canon")
        self.assertEqual(fileparse.parse_exif(png_bytes()), [])

    def test_gif_frame_offsets(self):
        self.assertEqual(fileparse.gif_frame_offsets(gif_bytes()), [])

    def test_lsb_bit_plane_and_extract(self):
        on = bytes([1, 0, 0, 255])
        off = bytes([0, 0, 0, 255])
        pixels = on * 4 + off * 4
        self.assertEqual(list(lsb.bit_plane(pixels, 4, 0, 0)), [255, 255, 255, 255, 0, 0, 0, 0])
        self.assertEqual(lsb.extract_bytes(pixels, 4, 0, 0), b"\xF0")

    def test_lsb_bit_order_and_multichannel(self):
        bits = bytes([0, 1, 0, 0, 0, 0, 0, 1])
        self.assertEqual(lsb.extract_bytes(bits, 1, 0, 0, bit_order="msb"), b"\x41")
        self.assertEqual(lsb.extract_bytes(bits, 1, 0, 0, bit_order="lsb"), b"\x82")
        # 2 像素 x 2 通道 = 4 bit; 再补 4 bit 才成字节
        pixels = bytes([1, 0, 0, 1, 1, 1, 0, 0])
        self.assertEqual(
            lsb.extract_bytes(pixels, 2, 0, 0, channels_sel=(0, 1)), b"\x9C")

    def test_stegsolve_multibit_extract(self):
        bits = [(byte >> shift) & 1 for byte in b"A" for shift in range(7, -1, -1)]
        pixels = b"".join(bytes([bit, 0, 0, 255]) for bit in bits)
        self.assertEqual(
            stegsolve.extract_selected(pixels, 4, {0: {0}}, (0,)), b"A")
        self.assertEqual(
            stegsolve.extract_selected(pixels, 4, {0: {0}}, (0,),
                                       bit_order="lsb"), b"\x82")

    def test_lsb_row_scan_finds_flag_in_single_channel(self):
        message = b"flag{row_scan}"
        bits = [(byte >> shift) & 1 for byte in message for shift in range(7, -1, -1)]
        pixels = b"".join(bytes([bit, 0, 0, 255]) for bit in bits)
        results = lsb.scan_orders(pixels, 4, ("R", "G", "B", "A"),
                                  max_bytes=len(message))
        single = next(item for item in results if item.label == "R")
        self.assertEqual(single.text, message.decode())
        self.assertTrue(single.has_flag)

    def test_lsb_uppercase_flag_is_highlighted(self):
        message = b"FLAG{UPPER_OK} CTF{upper_ctf}"
        bits = [(byte >> shift) & 1
                for byte in message for shift in range(7, -1, -1)]
        pixels = b"".join(bytes([bit, 0, 0, 255]) for bit in bits)
        results = lsb.scan_orders(
            pixels, 4, ("R", "G", "B", "A"), max_bytes=len(message))
        single = next(item for item in results if item.label == "R")
        self.assertTrue(single.has_flag)
        self.assertIn("FLAG{UPPER_OK}", single.text)


class ZipCrackTests(unittest.TestCase):
    def test_zipcrypto_fixture(self):
        data = zipcrypto_bytes("a1")
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            self.assertEqual(zf.read("flag.txt", pwd=b"a1"), b"hello misc")

    def test_zipcrypto_data_descriptor_recovery(self):
        # WinRAR 默认流式写入 ZIP 时会设置 bit 3,本地头 CRC 为 0;
        # 校验字节必须使用 DOS 时间高字节,不能再用 CRC 高字节。
        data = zipcrypto_bytes("dd12", content=b"descriptor payload",
                               name="dd.txt", data_descriptor=True)
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            self.assertEqual(zf.read("dd.txt", pwd=b"dd12"), b"descriptor payload")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "descriptor.zip")
            with open(path, "wb") as f:
                f.write(data)
            wordlist = os.path.join(tmp, "words.txt")
            with open(wordlist, "w", encoding="utf-8") as f:
                f.write("wrong\ndd12\n")
            result = zipcrack.recover_zip(zipcrack.CrackConfig(
                path=path, mode="dictionary", wordlist=wordlist))
            self.assertEqual(result.password, "dd12")
            self.assertEqual(result.error, "")

    def test_wordlist_auto_encoding_keeps_gbk_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "gbk.txt")
            with open(path, "wb") as f:
                f.write("密码\n1234\n".encode("gbk"))
            self.assertEqual(
                list(zipcrack._iter_wordlist(path, "auto")), ["密码", "1234"])
            self.assertEqual(zipcrack._count_wordlist(path, "auto"), 2)

    def test_zipcrypto_empty_entry_is_rejected(self):
        data = zipcrypto_bytes("1234", content=b"", name="empty.txt",
                               data_descriptor=True)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.zip")
            with open(path, "wb") as f:
                f.write(data)
            result = zipcrack.recover_zip(zipcrack.CrackConfig(
                path=path, mode="brute", charset="0123456789",
                min_length=4, max_length=4))
            self.assertIsNone(result.password)
            self.assertIn("非空", result.error)

    def test_bare_question_mask_is_alphanumeric(self):
        sets = zipcrack.parse_mask("qctf2026????")
        self.assertEqual(len(sets), 12)
        self.assertEqual(len(sets[-1]), 62)
        self.assertEqual(sets[-1], zipcrack.DEFAULT_WILDCARD)

    def test_selected_wildcard_sets_and_all_printable(self):
        lower = zipcrack.wildcard_charset(["l"])
        self.assertEqual(len(lower), 26)
        mixed = zipcrack.wildcard_charset(["u", "d"])
        self.assertEqual(len(mixed), 36)
        self.assertEqual(zipcrack.parse_mask("???", lower), [lower] * 3)
        printable = zipcrack.wildcard_charset(["a", "l"])
        self.assertEqual(len(printable), 95)
        self.assertEqual(zipcrack._count_mask("??", printable), 95 ** 2)

    def test_fixed_mask_codes_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "已移除"):
            zipcrack.parse_mask("?l?d")
        self.assertEqual(zipcrack.parse_mask(r"\?l"), ["?", "l"])

    def test_crc32_reverse_lookup(self):
        for content in (b"flag", b"a1", b"hello"):
            solved = zipcrack.crc32_preimages(
                zlib.crc32(content) & 0xFFFFFFFF, len(content))
            self.assertIn(content, solved.candidates)
        self.assertTrue(zipcrack.crc32_preimages(123, 0).candidates == [])

    def test_crc32_bruteforce_tiny_encrypted_entry(self):
        data = zipcrypto_bytes("pass123", content=b"flag", name="flag.bin")
        result = zipcrack.crc32_bruteforce(data, 0)
        self.assertFalse(result.error)
        self.assertEqual(result.candidates, [b"flag"])

    def test_crc32_bruteforce_rejects_large_archive(self):
        result = zipcrack.crc32_bruteforce(
            b"\x00" * (zipcrack.MAX_CRC_ARCHIVE_BYTES + 1), 0)
        self.assertIn("安全上限", result.error)

    @unittest.skipUnless(
        bkcrack.bkcrack_info().available, "需要 bin/bkcrack.exe")
    def test_bkcrack_known_plaintext_and_decrypt(self):
        content = b"A" * 200
        data = zipcrypto_bytes("pass123", content=content, name="known.bin")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "kpa.zip")
            with open(path, "wb") as f:
                f.write(data)
            result = bkcrack.attack(bkcrack.KpaConfig(
                path=path, entry_index=0, plaintext=content, data=data))
            self.assertTrue(result.success, result.error)
            self.assertIsNotNone(result.keys)
            output = os.path.join(tmp, "known.out")
            plain = bkcrack.decrypt_entry(
                path, data, 0, result.keys, output)
            self.assertEqual(plain, content)
            with open(output, "rb") as f:
                self.assertEqual(f.read(), content)

    @unittest.skipUnless(
        bkcrack.bkcrack_info().available, "需要 bin/bkcrack.exe")
    def test_bkcrack_known_plaintext_data_descriptor(self):
        # WinRAR 常见 bit 3 ZIP:合成 ZIP 必须保留 bit 3 和 DOS 时间,
        # 否则 bkcrack 会拿 CRC 高字节当校验字节,攻击必然失败。
        rng = random.Random(1234)
        content = bytes(rng.randrange(256) for _ in range(400))
        data = zipcrypto_bytes("pass123", content=content, name="dd.bin",
                               data_descriptor=True)
        info = zipcrack.inspect(data)
        entry = info.entries[0]
        self.assertTrue(entry.flags & 0x08)
        self.assertTrue(entry.dos_time)
        synthetic = bkcrack.build_synthetic_zip(
            entry, bkcrack._extract_ciphertext(data, entry))
        self.assertTrue(int.from_bytes(synthetic[6:8], "little") & 0x08)
        self.assertEqual(int.from_bytes(synthetic[10:12], "little"),
                         entry.dos_time)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dd.zip")
            with open(path, "wb") as f:
                f.write(data)
            result = bkcrack.attack(bkcrack.KpaConfig(
                path=path, entry_index=0, plaintext=content, data=data))
            self.assertTrue(result.success, result.error)
            self.assertIsNotNone(result.keys)

    def test_bkcrack_parse_keys_and_synthetic_zip(self):
        self.assertEqual(
            bkcrack.parse_keys("Keys: 12345678 23456789 34567890"),
            (0x12345678, 0x23456789, 0x34567890))
        self.assertIsNone(bkcrack.parse_keys("no keys here"))
        data = zipcrypto_bytes("x", content=b"tiny")
        info = zipcrack.inspect(data)
        entry = info.entries[0]
        ciphertext = bkcrack._extract_ciphertext(data, entry)
        synthetic = bkcrack.build_synthetic_zip(entry, ciphertext)
        with zipfile.ZipFile(io.BytesIO(synthetic)) as zf:
            self.assertEqual(len(zf.infolist()), 1)

    def test_zip_extraction_risk_checks(self):
        info = zipfile.ZipInfo("huge.bin")
        info.file_size = zipcrack.MAX_EXTRACT_SINGLE + 1
        info.compress_size = 1
        risks = zipcrack.extraction_risks([info])
        self.assertTrue(any("单文件上限" in item for item in risks))
        self.assertTrue(any("压缩比" in item for item in risks))
        self.assertIsNone(zipcrack.safe_extract_path("C:/tmp/out", "../evil"))

    def test_dictionary_bruteforce_and_mask(self):
        data = zipcrypto_bytes("a1")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "secret.zip")
            with open(path, "wb") as f:
                f.write(data)
            wordlist = os.path.join(tmp, "words.txt")
            with open(wordlist, "w", encoding="utf-8") as f:
                f.write("wrong\na1\n")

            dictionary = zipcrack.recover_zip(zipcrack.CrackConfig(
                path=path, mode="dictionary", wordlist=wordlist))
            self.assertEqual(dictionary.password, "a1")

            brute = zipcrack.recover_zip(zipcrack.CrackConfig(
                path=path, mode="brute", charset="a1", min_length=2, max_length=2))
            self.assertEqual(brute.password, "a1")

            mask = zipcrack.recover_zip(zipcrack.CrackConfig(
                path=path, mode="mask", mask="a?",
                wildcard_chars="0123456789"))
            self.assertEqual(mask.password, "a1")


class JwtAndFormatTests(unittest.TestCase):
    def test_jwt_hs256_and_none(self):
        token = jwt_tool.encode({"sub": "admin"}, "secret", "HS256")
        decoded = jwt_tool.decode(token)
        self.assertEqual(decoded.payload["sub"], "admin")
        self.assertTrue(jwt_tool.verify(token, "secret"))
        self.assertFalse(jwt_tool.verify(token, "wrong"))
        none_token = jwt_tool.encode({"x": 1}, "", "none")
        self.assertTrue(none_token.endswith("."))
        self.assertTrue(jwt_tool.verify(none_token, ""))

    def test_jwt_rejects_non_object_json(self):
        part = base64.urlsafe_b64encode(b"[]").rstrip(b"=").decode()
        with self.assertRaisesRegex(jwt_tool.JwtError, "JSON 对象"):
            jwt_tool.decode(f"{part}.{part}.")
        self.assertFalse(jwt_tool.verify(f"{part}.{part}.", ""))

    def test_code_format_json_and_c(self):
        formatted = codefmt.format_code('{"b":2,"a":[1,2]}', "JSON")
        self.assertIn('"a"', formatted)
        self.assertIn("\n  ", formatted)
        c_code = "int main(){int x=1;if(x){x++;}else{x--;}return x;}"
        result = codefmt.format_code(c_code, "C")
        self.assertIn("int main() {", result)
        self.assertIn("    int x=1;", result)
        self.assertIn("} else {", result)


class AudioTests(unittest.TestCase):
    def test_wav_info_and_lsb(self):
        data = wav_lsb_bytes()
        info = audio.read_info(data)
        self.assertIsNotNone(info)
        self.assertEqual(info.channels, 1)
        self.assertEqual(info.sample_width, 1)
        extracted = audio.extract_lsb(data, bit=0)
        self.assertEqual(extracted, b"flag{wav_lsb}")


class AnalysisTests(unittest.TestCase):
    def test_entropy_bounds(self):
        self.assertAlmostEqual(entropy(b"\x00" * 100), 0.0, places=6)
        self.assertGreater(entropy(bytes(range(256)) * 4), 7.9)

    def test_digests(self):
        self.assertEqual(digests(b"abc")["MD5"], "900150983cd24fb0d6963f7d28e17f72")

    def test_strings(self):
        found = strings(b"\x00\x00flag{abc}\x00\x00hello", min_len=4)
        texts = [t for _, t in found]
        self.assertIn("flag{abc}", texts)
        self.assertIn("hello", texts)
        filtered = strings(b"\x00flag{abc}\x00hello", pattern="flag")
        self.assertEqual([t for _, t in filtered], ["flag{abc}"])
        limited = strings(b"\x00aaaa\x00bbbb\x00cccc", min_len=4, limit=1)
        self.assertEqual([t for _, t in limited], ["aaaa"])

    def test_detect_encodings(self):
        payload = (
            b"http://example.com/a "
            + base64.b64encode(b"flag{base64_hit}")
            + b" "
            + b"flag{hex_hit}".hex().encode()
        )
        found = detect_encodings(payload)
        kinds = {item.kind for item in found}
        self.assertIn("URL", kinds)
        self.assertIn("Base64", kinds)
        self.assertIn("Hex", kinds)
        decoded = " ".join(item.decoded for item in found)
        self.assertIn("flag{base64_hit}", decoded)
        self.assertIn("flag{hex_hit}", decoded)

    def test_interpret_at(self):
        rows = dict(interpret_at(b"\x01\x00\x00\x00", 0))
        self.assertEqual(rows["字节"], "0x01 (1)")
        self.assertEqual(rows["uint32 LE"], "1")


try:
    from PySide6.QtCore import QBuffer, QEvent, QIODevice, QPoint, Qt
    from PySide6.QtGui import QColor, QFontMetrics, QImage, QMouseEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]
    MainWindow = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "需要安装 PySide6")
class FilePanelSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_load_png_shows_structure_and_trailing(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            data = png_bytes(trailing=b"PK\x03\x04hidden")
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "test.png")
                with open(path, "wb") as f:
                    f.write(data)
                panel.load_file(path)

            self.assertEqual(len(panel.hex_viewer.model.data_bytes), len(data))
            self.assertIn("尾随数据", panel.overview.toPlainText())
            self.assertIn("CRC", panel.overview.toPlainText())
            self.assertIn("图像信息", panel.overview.toPlainText())
            self.assertGreaterEqual(panel.structure.topLevelItemCount(), 3)
            self.assertGreater(panel.string_table.rowCount(), 0)

            header = dict(
                (panel.header_table.item(r, 0).text(), panel.header_table.item(r, 1).text())
                for r in range(panel.header_table.rowCount())
            )
            self.assertEqual(header["期望 magic"], "89 50 4E 47 0D 0A 1A 0A")
            self.assertIn("ZIP", header["尾随数据"])

            panel.hex_viewer.goto_offset(len(data) - 1)
            self.assertTrue(panel.hex_viewer.inspector.rowCount() > 0)
        finally:
            window.close()

    def test_load_unknown_format(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "x.dat")
                with open(path, "wb") as f:
                    f.write(b"\x00\x01\x02\x03" * 10)
                panel.load_file(path)
            self.assertIn("暂未支持结构解析", panel.structure.topLevelItem(0).text(0))
        finally:
            window.close()

    def test_large_file_analysis_runs_in_background(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "large.bin")
                with open(path, "wb") as f:
                    f.write(b"A" * 200_000)
                with patch.object(panel, "SYNC_ANALYSIS_BYTES", 0):
                    self.assertTrue(panel.load_file(path))
                    self.assertIn("后台", panel.overview.toPlainText())
                    deadline = time.monotonic() + 5
                    while (time.monotonic() < deadline
                           and "SHA256" not in panel.overview.toPlainText()):
                        self.app.processEvents()
                        time.sleep(0.01)
                    self.assertIn("SHA256", panel.overview.toPlainText())
        finally:
            window.close()

    def test_read_only_file_marks_viewer(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "ro.bin")
                with open(path, "wb") as f:
                    f.write(b"read only")
                os.chmod(path, 0o444)
                panel.load_file(path)
                self.assertTrue(panel._read_only)
                self.assertTrue(panel.hex_viewer._read_only)
                self.assertIn("只读", panel.file_label.text())
                os.chmod(path, 0o666)
        finally:
            window.close()

    def test_hex_search_ascii_case_insensitive_and_highlight(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"Hello hello HELLO\x00FF")
            viewer.search_mode.setCurrentIndex(viewer.search_mode.findData("ascii"))
            viewer.search_edit.setText("hello")
            viewer._on_search()
            self.assertEqual(len(viewer._matches), 3)
            self.assertIn(0, viewer.model._highlight_bytes)

            # 不点“查找全部”,直接点下一个也应自动搜索。
            viewer.search_edit.setText("HELLO")
            viewer._step(1)
            self.assertEqual(len(viewer._matches), 3)
            self.assertEqual(viewer._match_pos, 0)
            viewer._step(1)
            self.assertEqual(viewer._match_pos, 1)

            # 第二行的命中必须是行内位置,否则 delegate 会跳过整行。
            viewer.set_data(b"hello" + b"X" * 27 + b"hello")
            viewer.search_edit.setText("hello")
            viewer.search_mode.setCurrentIndex(viewer.search_mode.findData("ascii"))
            viewer._on_search()
            self.assertEqual(viewer.model.match_bytes_for_row(2), {0, 1, 2, 3, 4})

            viewer.set_data(b"Hello hello HELLO\x00FF")
            viewer.search_mode.setCurrentIndex(viewer.search_mode.findData("hex"))
            viewer.search_edit.setText("48 65")
            viewer._step(1)
            self.assertEqual(len(viewer._matches), 1)
            self.assertEqual(viewer._matches[0], 0)
        finally:
            window.close()

    def test_hex_search_survives_edit(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"hello" + b"X" * 27 + b"hello")
            viewer.search_mode.setCurrentIndex(viewer.search_mode.findData("ascii"))
            viewer.search_edit.setText("hello")
            viewer._on_search()
            self.assertEqual(len(viewer._matches), 2)
            self.assertTrue(viewer.apply_edit(10, b"Y"))
            self.assertEqual(viewer.search_edit.text(), "hello")
            self.assertEqual(len(viewer._matches), 2)
            self.assertTrue(viewer.model._highlight_bytes)
            self.assertIn("命中", viewer.match_label.text())
            viewer.set_data(b"")
        finally:
            window.close()

    def test_hex_search_survives_save_as(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                source = os.path.join(tmp, "source.bin")
                saved = os.path.join(tmp, "saved.bin")
                with open(source, "wb") as f:
                    f.write(b"hello" + b"X" * 27 + b"hello")
                self.assertTrue(panel.load_file(source))
                viewer = panel.hex_viewer
                viewer.search_mode.setCurrentIndex(
                    viewer.search_mode.findData("ascii"))
                viewer.search_edit.setText("hello")
                viewer._on_search()
                self.assertTrue(viewer.apply_edit(10, b"Y"))
                with patch("ui.file_panel.QFileDialog.getSaveFileName",
                           return_value=(saved, "")):
                    panel._save_as()
                self.assertEqual(viewer.search_edit.text(), "hello")
                self.assertEqual(viewer._matches, [0, 32])
                self.assertEqual(
                    viewer.model._highlight_ranges, [(0, 5), (32, 37)])
                self.assertIn("命中", viewer.match_label.text())
        finally:
            window.close()

    def test_hex_edit_byte_keeps_search_status(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"hello" + b"X" * 27 + b"hello")
            viewer.search_mode.setCurrentIndex(
                viewer.search_mode.findData("ascii"))
            viewer.search_edit.setText("hello")
            viewer._on_search()
            with patch("ui.hex_viewer.QInputDialog.getText",
                       return_value=("59", True)):
                viewer._edit_byte(10)
            self.assertEqual(viewer.data_bytes[10:11], b"Y")
            self.assertEqual(viewer._matches, [0, 32])
            self.assertIn("搜索", viewer.match_label.text())
            self.assertIn("命中", viewer.match_label.text())
            viewer.set_data(b"")
        finally:
            window.close()

    def test_string_filter_no_match_shows_hint(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "strings.txt")
                with open(path, "wb") as f:
                    f.write(b"hello world\nflag{abc}\n")
                panel.load_file(path)
            panel.string_filter.setText("zzz-no-match")
            panel._refresh_strings()
            self.assertEqual(panel.string_table.rowCount(), 1)
            self.assertIn("没有找到", panel.string_table.item(0, 1).text())
        finally:
            window.close()

    def test_string_filter_empty_result_shows_hint(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "binary.bin")
                with open(path, "wb") as f:
                    f.write(b"\x00\x01\x02" * 100)
                panel.load_file(path)
            panel.string_filter.setText("")
            panel._refresh_strings()
            self.assertEqual(panel.string_table.rowCount(), 1)
            self.assertIn("未提取到", panel.string_table.item(0, 1).text())
            panel._on_string_click(0, 0)  # 提示行不应因缺少偏移而崩溃
        finally:
            window.close()

    def test_hex_search_no_result_shows_friendly_hint(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"hello world")
            viewer.search_mode.setCurrentIndex(
                viewer.search_mode.findData("ascii"))
            viewer.search_edit.setText("not-found")
            viewer._on_search()
            self.assertEqual(viewer.match_label.text(), "未找到")
            self.assertFalse(viewer.search_hint.isHidden())
            self.assertIn("没有找到", viewer.search_hint.text())
            viewer.search_edit.setText("hello")
            viewer._on_search()
            self.assertTrue(viewer.search_hint.isHidden())
        finally:
            window.close()

    def test_hex_search_invalid_hex_shows_friendly_hint(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"hello world hello")
            viewer.search_mode.setCurrentIndex(
                viewer.search_mode.findData("hex"))
            viewer.search_edit.setText("68 65 6c 6c 6f")
            viewer._on_search()
            self.assertTrue(viewer.model._highlight_ranges)
            viewer.search_edit.setText("GG")
            viewer._on_search()
            self.assertFalse(viewer.search_hint.isHidden())
            self.assertIn("Hex 格式", viewer.search_hint.text())
            self.assertEqual(viewer._matches, [])
            self.assertEqual(viewer.model._highlight_ranges, [])
        finally:
            window.close()

    def test_hex_search_caps_high_frequency_results(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"A" * (viewer.MAX_SEARCH_MATCHES + 100))
            viewer.search_mode.setCurrentIndex(
                viewer.search_mode.findData("ascii"))
            viewer.search_edit.setText("A")
            viewer._on_search()
            self.assertEqual(len(viewer._matches), viewer.MAX_SEARCH_MATCHES)
            self.assertIn("上限", viewer.match_label.text())
            self.assertLessEqual(
                len(viewer.model._highlight_ranges),
                viewer.MAX_SEARCH_MATCHES,
            )
        finally:
            window.close()

    def test_hex_mouse_select_and_copy(self):
        from ui.hex_viewer import HexViewer

        viewer = HexViewer()
        try:
            viewer.resize(1000, 300)
            viewer.set_data(b"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")
            viewer.show()
            self.app.processEvents()
            table = viewer.table
            font_width = QFontMetrics(table.font()).horizontalAdvance("0")
            self.assertEqual(font_width, viewer._char_width)
            self.assertIsNone(
                viewer.model.data(viewer.model.index(0, 2), Qt.FontRole))

            hex_rect = table.visualRect(viewer.model.index(0, 1))
            QTest.mouseClick(
                table.viewport(), Qt.LeftButton,
                pos=QPoint(hex_rect.x() + 2, hex_rect.center().y()))
            self.app.processEvents()
            self.assertEqual((viewer._copy_anchor, viewer._copy_focus), (0, 0))
            viewer._copy_selection()
            self.assertEqual(QApplication.clipboard().text(), "41")

            table.setFocus()
            QApplication.clipboard().clear()
            QTest.keyClick(viewer, Qt.Key_C, Qt.ControlModifier)
            self.app.processEvents()
            self.assertEqual(QApplication.clipboard().text(), "41")

            start = QPoint(hex_rect.x() + 1, hex_rect.center().y())
            end = QPoint(start.x() + int(font_width * 3 * 3.5), start.y())
            QTest.mousePress(table.viewport(), Qt.LeftButton, pos=start)
            QApplication.sendEvent(
                table.viewport(),
                QMouseEvent(QEvent.MouseMove, end,
                            table.viewport().mapToGlobal(end),
                            Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
            QTest.mouseRelease(table.viewport(), Qt.LeftButton, pos=end)
            self.app.processEvents()
            self.assertEqual(viewer.model._byte_selection, (0, 4))
            viewer._copy_selection()
            self.assertEqual(QApplication.clipboard().text(),
                             "41 42 43 44")

            ascii_rect = table.visualRect(viewer.model.index(0, 2))
            QTest.mouseClick(
                table.viewport(), Qt.LeftButton,
                pos=QPoint(ascii_rect.x() + int(font_width * 2.5),
                           ascii_rect.center().y()))
            self.app.processEvents()
            self.assertEqual(viewer._copy_anchor, 2)
            viewer.btn_copy.click()
            self.app.processEvents()
            self.assertEqual(QApplication.clipboard().text(), "C")
            viewer._copy_selection(as_text=False)
            self.assertEqual(QApplication.clipboard().text(), "43")

            # ASCII 文本有 4px 左边距;点在第二个字符内部应映射到 1。
            # 重新取 rect:点击靠近右边缘时 QTableView 可能横向滚动。
            ascii_rect = table.visualRect(viewer.model.index(0, 2))
            QTest.mouseClick(
                table.viewport(), Qt.LeftButton,
                pos=QPoint(ascii_rect.x() + 4 + int(font_width * 1.2),
                           ascii_rect.center().y()))
            self.app.processEvents()
            self.assertEqual(viewer._copy_anchor, 1)
            viewer._copy_selection()
            self.assertEqual(QApplication.clipboard().text(), "B")

            # Hex 文本不是等步长:空格与数字 advance 不同,必须按真实
            # 前缀宽度命中;抽查行尾几个字节,防止累计漂移。
            hex_index = viewer.model.index(0, 1)
            hex_text = hex_index.data(Qt.DisplayRole)
            metrics = QFontMetrics(table.font())
            for pos in (0, 5, 10, 15):
                left = (hex_rect.x() + 4
                        + metrics.horizontalAdvance(hex_text[:pos * 3]))
                right = (hex_rect.x() + 4
                         + metrics.horizontalAdvance(hex_text[:pos * 3 + 2]))
                QTest.mouseClick(
                    table.viewport(), Qt.LeftButton,
                    pos=QPoint((left + right) // 2, hex_rect.center().y()))
                self.app.processEvents()
                self.assertEqual(viewer._copy_anchor, pos)
        finally:
            viewer.close()

    def test_hex_copy_uses_exact_byte_range(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"ABCDE")
            viewer._copy_anchor = 1
            viewer._copy_focus = 3
            viewer._copy_selection()
            self.assertEqual(QApplication.clipboard().text(), "42 43 44")
        finally:
            window.close()

    def test_hex_edit_byte_via_table_path(self):
        window = MainWindow()
        try:
            viewer = window.file_panel.hex_viewer
            viewer.set_data(b"\x11\x22\x33")
            cell = viewer.table.visualRect(viewer.model.index(0, 1)).center()
            with patch.object(viewer, "_edit_byte") as edit:
                QTest.mouseDClick(viewer.table.viewport(), Qt.LeftButton, pos=cell)
                edit.assert_called_once()
            with patch("ui.hex_viewer.QInputDialog.getText",
                       return_value=("AA", True)):
                viewer._edit_byte(1)
            self.assertEqual(viewer.data_bytes, b"\x11\xAA\x33")
            self.assertTrue(viewer.is_modified)
            viewer.set_data(b"")  # 清除 dirty,避免关闭窗口时弹保存提示
        finally:
            window.close()

    def test_hex_read_only_blocks_edit(self):
        from ui.hex_viewer import HexViewer

        viewer = HexViewer()
        try:
            viewer.set_data(b"readonly", read_only=True)
            self.assertFalse(viewer.apply_edit(0, b"R"))
            self.assertFalse(viewer.is_modified)
        finally:
            viewer.deleteLater()

    def test_embedded_file_scan(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            data = png_bytes(trailing=zip_bytes())
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "nested.png")
                with open(path, "wb") as f:
                    f.write(data)
                panel.load_file(path)
            panel._scan_embedded()
            self.assertEqual(panel.embedded_table.rowCount(), 1)
            self.assertEqual(panel.embedded_table.item(0, 1).text(), "ZIP")
            self.assertEqual(int(panel.embedded_table.item(0, 2).text()), len(zip_bytes()))
        finally:
            window.close()

    def test_jwt_and_code_panels(self):
        window = MainWindow()
        try:
            jwt = window.jwt_panel
            jwt.secret_edit.setPlainText("secret")
            jwt.payload_edit.setPlainText('{"role":"admin"}')
            jwt._on_generate()
            token = jwt.generated_edit.toPlainText()
            self.assertEqual(token.count("."), 2)
            jwt.token_edit.setPlainText(token)
            jwt._on_decode()
            self.assertIn("admin", jwt.payload_view.toPlainText())

            code = window.code_panel
            code.lang_combo.setCurrentIndex(code.lang_combo.findData("C"))
            code.input_edit.setPlainText("int main(){return 0;}")
            code._on_format()
            self.assertIn("int main() {", code.output_edit.toPlainText())
        finally:
            window.close()

    def test_jwt_ui_verify_signature(self):
        window = MainWindow()
        try:
            jwt = window.jwt_panel
            jwt.secret_edit.setPlainText("secret")
            jwt.payload_edit.setPlainText('{"role":"admin"}')
            jwt._on_generate()
            token = jwt.generated_edit.toPlainText()
            jwt.token_edit.setPlainText(token)
            jwt._on_verify()
            self.assertIn("验证通过", jwt.status.text())

            parts = token.split(".")
            bad_sig = ("A" if parts[2][:1] != "A" else "B") + parts[2][1:]
            jwt.token_edit.setPlainText(
                f"{parts[0]}.{parts[1]}.{bad_sig}")
            jwt._on_verify()
            self.assertIn("验证失败", jwt.status.text())

            jwt.alg_combo.setCurrentIndex(jwt.alg_combo.findData("none"))
            jwt._on_generate()
            jwt.token_edit.setPlainText(jwt.generated_edit.toPlainText())
            jwt._on_verify()
            self.assertIn("验证通过", jwt.status.text())
        finally:
            window.close()

    def test_multiple_file_bar_tabs(self):
        window = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                for name in ("a.txt", "b.txt"):
                    path = os.path.join(tmp, name)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(name)
                    paths.append(path)
                self.assertTrue(window.open_file(paths[0]))
                self.assertTrue(window.open_file(paths[1]))
                self.assertEqual(window.file_bar.count(), 2)
                self.assertEqual(window._active_path, os.path.abspath(paths[1]))
                window._close_file_tab(window.file_bar.currentIndex())
                self.assertEqual(window.file_bar.count(), 1)
                self.assertEqual(window._active_path, os.path.abspath(paths[0]))
                window._close_file_tab(window.file_bar.currentIndex())
                self.assertEqual(window.file_bar.count(), 0)
                self.assertEqual(window.file_panel._path, "")
                self.assertEqual(window.image_panel._path, "")
                self.assertEqual(window.audio_panel._path, "")
                self.assertEqual(window.zip_panel._path, "")
        finally:
            window.close()

    def test_save_as_updates_file_bar_path(self):
        window = MainWindow()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                source = os.path.join(tmp, "source.bin")
                saved = os.path.join(tmp, "renamed.bin")
                with open(source, "wb") as f:
                    f.write(b"source")
                self.assertTrue(window.open_file(source))
                with patch("ui.file_panel.QFileDialog.getSaveFileName",
                           return_value=(saved, "")):
                    window.file_panel._save_as()
                self.assertEqual(window.file_bar.tabData(0), saved)
                self.assertEqual(window.file_bar.tabText(0), "renamed.bin")
                self.assertEqual(window._active_path, saved)
        finally:
            window.close()

    def test_zip_recovery_ui_speed_and_stop_restart(self):
        window = MainWindow()
        try:
            panel = window.zip_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "secret.zip")
                with open(path, "wb") as f:
                    f.write(zipcrypto_bytes("7639"))
                panel.load_file(path)
                panel.mode_combo.setCurrentIndex(
                    panel.mode_combo.findData("brute"))
                panel.charset_edit.setText("0123456789")
                panel.min_length.setValue(4)
                panel.max_length.setValue(4)
                started = time.monotonic()
                panel._on_start()
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and not panel._found_password:
                    self.app.processEvents()
                    time.sleep(0.005)
                self.assertEqual(panel._found_password, "7639")
                self.assertLess(time.monotonic() - started, 5.0)

                # 等线程完全退出,再启动一个会跑很久的任务并停止。
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and panel._worker is not None:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertTrue(panel.btn_start.isEnabled())
                panel.charset_edit.setText("0123456789abcdef")
                panel.min_length.setValue(1)
                panel.max_length.setValue(9)
                panel._on_start()
                time.sleep(0.1)
                self.app.processEvents()
                panel._on_stop()
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and panel._worker is not None:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertTrue(panel.btn_start.isEnabled())
                self.assertFalse(panel.btn_stop.isEnabled())

                # 停止后还能再次开始/停止。
                panel._on_start()
                time.sleep(0.05)
                self.app.processEvents()
                panel._on_stop()
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and panel._worker is not None:
                    self.app.processEvents()
                    time.sleep(0.01)
                self.assertTrue(panel.btn_start.isEnabled())
        finally:
            window.close()

    def test_zip_panel_lists_entries(self):
        window = MainWindow()
        try:
            panel = window.zip_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "a.zip")
                with open(path, "wb") as f:
                    f.write(zip_bytes())
                panel.load_file(path)
            self.assertEqual(panel.table.rowCount(), 1)
            self.assertEqual(panel.table.item(0, 0).text(), "flag.txt")
            self.assertIn("未发现伪加密", panel.log.toPlainText())
        finally:
            window.close()

    def test_zip_panel_handles_prefixed_archive(self):
        window = MainWindow()
        try:
            panel = window.zip_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "prefixed.bin")
                with open(path, "wb") as f:
                    f.write(b"JUNK" * 123 + zip_bytes())
                self.assertTrue(panel.load_file(path))
            self.assertEqual(panel.table.rowCount(), 1)
            self.assertEqual(panel.table.item(0, 0).text(), "flag.txt")
        finally:
            window.close()

    def test_zip_crc_panel_finds_tiny_plaintext(self):
        window = MainWindow()
        try:
            panel = window.zip_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "tiny.zip")
                with open(path, "wb") as f:
                    f.write(zipcrypto_bytes("pass123", content=b"flag",
                                            name="flag.bin"))
                panel.load_file(path)
            self.assertEqual(panel.tabs.count(), 4)
            self.assertEqual(panel.crc_panel.entry_combo.count(), 1)
            panel.crc_panel._on_start()
            deadline = time.monotonic() + 10
            while (time.monotonic() < deadline
                   and panel.crc_panel._worker is not None):
                self.app.processEvents()
                time.sleep(0.01)
            self.assertEqual(panel.crc_panel._candidates, [b"flag"])
        finally:
            window.close()

    def test_zip_wildcard_menu_is_multi_select_and_printable_is_exclusive(self):
        window = MainWindow()
        try:
            panel = window.zip_panel
            self.assertEqual(len(panel.wildcard_actions), 7)
            panel._on_wildcard_action(panel.wildcard_actions["a"], True)
            self.assertTrue(panel.wildcard_actions["a"].isChecked())
            self.assertFalse(panel.wildcard_actions["l"].isChecked())
            panel._on_wildcard_action(panel.wildcard_actions["l"], True)
            self.assertFalse(panel.wildcard_actions["a"].isChecked())
            self.assertTrue(panel.wildcard_actions["l"].isChecked())
            panel._on_wildcard_action(panel.wildcard_actions["d"], True)
            self.assertEqual(
                set(panel._selected_wildcard_codes()), {"l", "d"})
        finally:
            window.close()

    def test_hex_edit_undo_redo_save(self):
        window = MainWindow()
        try:
            panel = window.file_panel
            data = png_bytes()
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "edit.png")
                with open(path, "wb") as f:
                    f.write(data)
                panel.load_file(path)
                viewer = panel.hex_viewer
                self.assertFalse(viewer.is_modified)
                self.assertTrue(viewer.apply_edit(0, b"\x90"))
                self.assertEqual(viewer.model.data_bytes[:1], b"\x90")
                self.assertTrue(viewer.is_modified)
                self.assertIn("已修改", panel.file_label.text())
                viewer.undo()
                self.assertEqual(viewer.model.data_bytes, data)
                self.assertFalse(viewer.is_modified)
                viewer.redo()
                self.assertEqual(viewer.model.data_bytes[:1], b"\x90")
                saved = os.path.join(tmp, "saved.png")
                self.assertTrue(viewer.save_to(saved))
                with open(saved, "rb") as f:
                    self.assertEqual(f.read()[:1], b"\x90")
                self.assertFalse(viewer.is_modified)
        finally:
            window.close()


@unittest.skipUnless(QApplication is not None, "需要安装 PySide6")
class ImagePanelSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _png_bytes(self) -> bytes:
        image = QImage(4, 4, QImage.Format_RGB32)
        image.fill(Qt.black)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        return bytes(buffer.data())

    def test_load_png_and_lsb(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "img.png")
                with open(path, "wb") as f:
                    f.write(self._png_bytes())
                panel.load_file(path)
            self.assertEqual(panel._kind, "PNG")
            self.assertGreaterEqual(panel.info_table.rowCount(), 5)
            self.assertEqual(panel.crc_table.rowCount(), 0)
            self.assertIn("2 字节", panel.lsb_capacity.text())
            panel._on_bitplane()
            self.assertFalse(panel.lsb_preview.pixmap().isNull())
            panel._on_extract()
            self.assertIn("通道 R", panel.lsb_output.toPlainText())
        finally:
            window.close()

    def test_png_crc_error_listed(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "bad.png")
                with open(path, "wb") as f:
                    f.write(png_bytes(bad_crc=True))
                panel.load_file(path)
            self.assertEqual(panel.crc_table.rowCount(), 1)
            self.assertIn("CRC 错误", panel.repair_log.toPlainText())
        finally:
            window.close()

    def test_gif_frame_browser_and_lsb_frame(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "anim.gif")
                with open(path, "wb") as f:
                    f.write(THREE_FRAME_GIF)
                panel.load_file(path)
            self.assertEqual(len(panel._gif_frames), 3)
            self.assertEqual(panel.frame_combo.count(), 3)
            panel.frame_combo.setCurrentIndex(2)
            self.assertEqual(panel.lsb_frame.currentIndex(), 2)
            self.assertFalse(panel.frame_preview.pixmap().isNull())
            panel.lsb_frame.setCurrentIndex(1)
            self.assertEqual(panel.frame_combo.currentIndex(), 1)
            self.assertFalse(panel.frame_preview.pixmap().isNull())
        finally:
            window.close()

    def test_lsb_multichannel_options(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "img.png")
                with open(path, "wb") as f:
                    f.write(self._png_bytes())
                panel.load_file(path)
            # R/G/B/A 后面是 RGB,索引 4
            panel.lsb_channel.setCurrentIndex(4)
            panel.lsb_order.setCurrentIndex(panel.lsb_order.findData("lsb"))
            panel._on_extract()
            self.assertEqual(len(panel._extracted), 6)
            self.assertIn("RGB", panel.lsb_output.toPlainText())
        finally:
            window.close()

    def test_stegsolve_data_extract_ui(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            # 确认「扩展分析」不再保留重复的「数据提取」子页签
            sub_tabs = [
                panel.image_analysis.tabs.tabText(i)
                for i in range(panel.image_analysis.tabs.count())
            ]
            self.assertNotIn("数据提取", sub_tabs)

            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "img.png")
                with open(path, "wb") as f:
                    f.write(self._png_bytes())
                panel.load_file(path)

            # 在合并后的主 LSB 面板勾选 bit 0 + bit 1 并选择 BGR 通道顺序
            panel.lsb_bit_checks[0].setChecked(True)
            panel.lsb_bit_checks[1].setChecked(True)
            bgr_idx = panel.lsb_channel.findText("BGR")
            self.assertGreaterEqual(bgr_idx, 0)
            panel.lsb_channel.setCurrentIndex(bgr_idx)
            panel._on_extract()
            self.assertEqual(len(panel._extracted), 12)
            self.assertIn("BGR", panel.lsb_output.toPlainText())
            self.assertIn("位 0,1", panel.lsb_output.toPlainText())
        finally:
            window.close()

    def test_lsb_preview_handles_trailing_noise_and_deep_flag(self):
        # 场景 1: 开头是明文 + \x00 + 大量随机不可见像素噪点,不应再退化丢失开头明文
        noisy = b"Secret Hint: check png tail!\x00" + bytes(range(128, 256)) * 40
        out1 = lsb.preview(noisy)
        self.assertIn("开头有效文本", out1)
        self.assertIn("Secret Hint: check png tail!", out1)

        # 场景 2: Flag 藏在超过旧版 4000 字节截断线之后(例如偏移 6000 处),全量扫描应置顶揪出
        deep = b"\x91\xfe\x00\xab" * 1500 + b"flag{deep_lsb_never_truncated}" + b"\x00\xff" * 200
        out2 = lsb.preview(deep)
        self.assertIn("flag{deep_lsb_never_truncated}", out2)

        # 场景 3: 超过 4000 字节的长纯文本默认完整展示,不被截断在 4000 字节
        long_txt = ("A" * 5200 + " flag{long_text_intact}").encode("utf-8")
        out3 = lsb.preview(long_txt)
        self.assertIn("flag{long_text_intact}", out3)
        self.assertNotIn("已截断", out3)

    def test_audio_panel_lsb(self):
        window = MainWindow()
        try:
            panel = window.audio_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "a.wav")
                with open(path, "wb") as f:
                    f.write(wav_lsb_bytes())
                panel.load_file(path)
            panel._on_extract()
            self.assertEqual(panel._extracted, b"flag{wav_lsb}")
            self.assertIn("flag{wav_lsb}", panel.output.toPlainText())
        finally:
            window.close()

    def test_image_tools_channel_and_xor(self):
        from core import imagetools

        image = QImage(2, 2, QImage.Format_RGB32)
        image.fill(QColor(10, 20, 30))
        channel = imagetools.channel_image(image, 0)
        self.assertEqual(channel.size(), image.size())
        xor = imagetools.xor_images(image, image)
        self.assertIsNotNone(xor)
        self.assertEqual(QColor(xor.pixel(0, 0)).red(), 0)
        self.assertEqual(len(imagetools.histogram(image)), 256)

    def test_png_chunk_table(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "text.png")
                with open(path, "wb") as f:
                    f.write(png_text_bytes())
                panel.load_file(path)
            self.assertGreaterEqual(panel.chunk_table.rowCount(), 4)
            texts = [
                panel.chunk_table.item(row, 4).text()
                for row in range(panel.chunk_table.rowCount())
            ]
            self.assertTrue(any("flag{png_text}" in text for text in texts))
        finally:
            window.close()

    def test_lsb_row_scan_ui(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "img.png")
                with open(path, "wb") as f:
                    f.write(self._png_bytes())
                panel.load_file(path)
            panel._on_row_scan()
            self.assertGreater(len(panel.row_scan_output.toPlainText().splitlines()), 0)
            self.assertIn("通道顺序", panel.row_scan_status.text())
        finally:
            window.close()

    def test_prepended_image_is_loaded(self):
        window = MainWindow()
        try:
            panel = window.image_panel
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "img.bin")
                with open(path, "wb") as f:
                    f.write(b"GARBAGE" + self._png_bytes())
                panel.load_file(path)
            self.assertEqual(panel._kind, "PNG")
            self.assertEqual(panel._prefix, 7)
            self.assertTrue(panel._pixels)
            self.assertIn("前置数据", panel.file_label.text())
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
