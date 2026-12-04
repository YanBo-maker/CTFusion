"""图片 LSB 隐写:位平面、按位提取、完整明文识别与 HexDump 预览。

pixels 为行优先的原始像素字节(RGBA8888 时 channels=4,顺序 R,G,B,A),
channel 为通道下标(0~channels-1),bit 为位序号(0=最低位)。

extract_bytes 支持:
- MSB-first / LSB-first 两种位打包顺序;
- 多通道组合;
- 起始像素和像素步长。
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass

from core.filetype import identify
from core.sensitive import FLAG_RE as _FLAG_RE

DEFAULT_PREVIEW_LIMIT = 65536
FULL_PREVIEW_SAFETY_LIMIT = 512 * 1024  # 512 KB 保护上限,防止数 MB 纯噪点卡死文本框
DEFAULT_HEXDUMP_LIMIT = 16384
FULL_HEXDUMP_SAFETY_LIMIT = 131072

_ASCII_STRINGS_RE = re.compile(rb"[\x20-\x7e]{6,}")
_BYTES_FLAG_RE = re.compile(rb"(?:flag|ctf|key)\s*\{[^\x00-\x1f\x7f\}]{1,300}\}", re.IGNORECASE)


def _normalise_channels(channels: int, channel: int,
                        channels_sel: tuple[int, ...] | list[int] | None) -> list[int]:
    if channels <= 0:
        return []
    raw = tuple(channels_sel) if channels_sel is not None else (channel,)
    result: list[int] = []
    for item in raw:
        if 0 <= item < channels and item not in result:
            result.append(item)
    return result


def extract_bytes(pixels: bytes, channels: int, channel: int,
                  bit: int = 0, max_bytes: int = 0, *,
                  bit_order: str = "msb",
                  start_pixel: int = 0,
                  pixel_step: int = 1,
                  channels_sel: tuple[int, ...] | list[int] | None = None) -> bytes:
    """按顺序取每个像素指定通道的第 bit 位,每 8 位拼成一个字节。

    bit_order="msb" 时第一个 bit 是字节最高位;"lsb" 时第一个 bit 是最低位。
    """
    if not 0 <= bit <= 7:
        return b""
    use_channels = _normalise_channels(channels, channel, channels_sel)
    if not use_channels:
        return b""
    total_pixels = len(pixels) // channels
    start = max(0, min(int(start_pixel), total_pixels))
    step = max(1, int(pixel_step))
    out = bytearray()
    acc = 0
    count = 0
    for pixel in range(start, total_pixels, step):
        base = pixel * channels
        for ch in use_channels:
            value = (pixels[base + ch] >> bit) & 1
            if bit_order == "lsb":
                acc |= value << count
            else:
                acc = (acc << 1) | value
            count += 1
            if count == 8:
                out.append(acc)
                acc = 0
                count = 0
                if max_bytes and len(out) >= max_bytes:
                    return bytes(out)
    return bytes(out)


def bit_plane(pixels: bytes, channels: int, channel: int, bit: int = 0) -> bytes:
    """生成位平面灰度数据:该位为 1 输出 255,否则 0(长度 = 像素数)。"""
    return bytes(255 if ((pixels[i] >> bit) & 1) else 0
                 for i in range(channel, len(pixels), channels))


def _decode_text(sample: bytes, encoding: str) -> tuple[str, str] | None:
    candidates: list[tuple[str, str]] = []
    if encoding and encoding != "auto":
        candidates.append((encoding, encoding))
    else:
        candidates.append(("UTF-8", "utf-8-sig"))
        if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
            candidates.append(("UTF-16", "utf-16"))
        candidates.extend([
            ("GB18030", "gb18030"),
            ("UTF-16 LE", "utf-16-le"),
            ("UTF-16 BE", "utf-16-be"),
            ("Latin-1", "latin-1"),
        ])
    for label, codec in candidates:
        try:
            text = sample.decode(codec)
        except (UnicodeDecodeError, LookupError):
            continue
        if not text or "\x00" in text:
            continue
        if any(0xD800 <= ord(ch) <= 0xDFFF for ch in text):
            continue
        if (not encoding or encoding == "auto") and codec in ("utf-16-le", "utf-16-be"):
            zero_ratio = sample.count(0) / max(1, len(sample))
            cjk_ratio = sum("\u4e00" <= ch <= "\u9fff" for ch in text) / len(text)
            if zero_ratio < 0.15 and cjk_ratio < 0.5:
                continue
        printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
        if printable / len(text) >= 0.85:
            return label, text
    return None


def _extract_leading_text(data: bytes, encoding: str) -> tuple[str, str, int] | None:
    """从开头提取被 0x00 或后续像素噪点包围的有效明文前缀。

    解决常见 CTF 痛点:图片开头藏了数十~数千字节文本,后面全是未修改的像素随机位,
    整块解码会因混入 0x00/乱码而误判为纯二进制。
    """
    if not data:
        return None
    # 1. 若存在 C 风格 \x00 终止符,先看首个非空段
    nul_pos = data.find(b"\x00")
    if 4 <= nul_pos <= 65536:
        decoded = _decode_text(data[:nul_pos], encoding)
        if decoded is not None:
            return decoded[0], decoded[1], nul_pos

    # 2. 按连续可打印 ASCII/UTF-8 扫描开头有效区
    prefix = bytearray()
    i = 0
    limit = min(len(data), 65536)
    while i < limit:
        b = data[i]
        if 32 <= b <= 126 or b in (9, 10, 13):
            prefix.append(b)
            i += 1
        elif b >= 0xC2 and i + 1 < limit:
            # 尝试 UTF-8 多字节字符
            seq_len = 2 if b < 0xE0 else (3 if b < 0xF0 else 4)
            chunk = data[i:i + seq_len]
            try:
                ch = chunk.decode("utf-8")
                if ch.isprintable():
                    prefix.extend(chunk)
                    i += seq_len
                    continue
            except UnicodeDecodeError:
                pass
            break
        else:
            break
    if len(prefix) >= 6:
        decoded = _decode_text(bytes(prefix), encoding)
        if decoded is not None:
            return decoded[0], decoded[1], len(prefix)
    return None


def format_hexdump(data: bytes, max_bytes: int = DEFAULT_HEXDUMP_LIMIT) -> str:
    """格式化为左侧十六进制 + 右侧 ASCII 对照视图,方便肉眼直接读出隐藏字符和文件头。"""
    view = data[:max_bytes] if max_bytes > 0 else data
    lines: list[str] = []
    for offset in range(0, len(view), 16):
        chunk = view[offset:offset + 16]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        ascii_part = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
        lines.append(f"{offset:08x}  {hex_part:<47}  |{ascii_part}|")
    if len(data) > len(view):
        lines.append(
            f"… (仅展示前 {len(view):,} / 共 {len(data):,} 字节；"
            "勾选「完整显示」可展开更多，或点「保存提取数据…」导出原文件)"
        )
    return "\n".join(lines)


def preview(data: bytes, limit: int = DEFAULT_PREVIEW_LIMIT,
            encoding: str = "auto", *, full: bool = False) -> str:
    """把提取结果格式化成完整可读视图:

    1. 自动在全量字节中检索 Flag 与内嵌文件头(如 ZIP/PNG),置顶提示;
    2. 若整段是纯文本,直接完整显示(默认 64KB,勾选 full 可达 512KB);
    3. 若开头是明文、后续是像素噪点,单独完整展示开头明文并附带可打印字符串与 HexDump。
    """
    if not data:
        return "(无数据)"

    text_cap = FULL_PREVIEW_SAFETY_LIMIT if full else max(limit, 4000)
    hex_cap = FULL_HEXDUMP_SAFETY_LIMIT if full else min(max(limit, DEFAULT_HEXDUMP_LIMIT), DEFAULT_HEXDUMP_LIMIT)

    banners: list[str] = [f"共提取 {len(data):,} 字节"]

    # 全量扫描二进制内嵌文件头 (如 LSB 里藏了整个 ZIP / PNG)
    ft = identify(data[:4096], "")
    if ft.matches and ft.real_name not in ("纯文本", "未知二进制", ""):
        loc = f" (偏移 0x{ft.prefix:X})" if ft.prefix > 0 else ""
        banners.append(
            f"★ 识别到内嵌文件头: {ft.real_name}{loc}（建议点击「保存提取数据…」导出后打开！）"
        )

    # 全量扫描任意偏移处的 Flag (即使藏在第几万字节也能直接揪出来)
    flag_hits: list[str] = []
    for match in _BYTES_FLAG_RE.finditer(data):
        hit_str = match.group(0).decode("utf-8", errors="replace")
        entry = f"0x{match.start():X}: {hit_str}"
        if entry not in flag_hits:
            flag_hits.append(entry)
        if len(flag_hits) >= 10:
            break
    if flag_hits:
        banners.append("★ 全量扫描命中疑似 Flag:\n  " + "\n  ".join(flag_hits))

    header_block = "\n".join(banners)

    # 情况 A: 整段本身就是干净文本
    sample = data[:text_cap]
    decoded = _decode_text(sample, encoding)
    if decoded is not None:
        label, text = decoded
        suffix = (
            f"\n…(文本已截断于 {text_cap:,} 字节，可勾选「完整显示」或导出文件)"
            if len(data) > text_cap else ""
        )
        return f"{header_block}\n\n── 文本内容 ({label}) ──\n{text}{suffix}"

    sections: list[str] = [header_block]

    # 情况 B: 开头藏有明文,后面跟着图片未修改像素的随机位噪点
    leading = _extract_leading_text(data, encoding)
    if leading is not None:
        label, lead_text, lead_len = leading
        sections.append(
            f"── 开头有效文本 ({label}, 前 {lead_len:,} 字节) ──\n{lead_text}"
        )

    # 汇总全量数据中的其他可读 ASCII 字符串片段(长度 >= 6)
    str_snippets: list[str] = []
    for m in _ASCII_STRINGS_RE.finditer(data[:text_cap]):
        if leading is not None and m.start() == 0:
            continue
        snippet = m.group(0).decode("ascii", errors="replace")
        str_snippets.append(f"[0x{m.start():X}] {snippet[:200]}")
        if len(str_snippets) >= (40 if full else 12):
            break
    if str_snippets:
        sections.append("── 可读字符串片段 ──\n" + "\n".join(str_snippets))

    # 情况 C: 对照式 Hex + ASCII 视图
    sections.append(f"── Hex + ASCII 预览 ──\n{format_hexdump(data, max_bytes=hex_cap)}")
    return "\n\n".join(sections)


@dataclass(frozen=True)
class RowScan:
    """一种通道顺序/行的 LSB 文本扫描结果。"""

    label: str
    text: str
    score: float
    has_flag: bool
    offset: int = 0


def channel_orders(channels: int, max_channels: int = 4) -> list[tuple[int, ...]]:
    """返回通道顺序排列;16-bit 的 8 个字节通道只取前 4 个避免 40320 种组合。"""
    if channels <= 0:
        return []
    use = min(channels, max_channels)
    orders: list[tuple[int, ...]] = [(i,) for i in range(use)]
    if use >= 3:
        orders.extend(itertools.permutations(range(use), 3))
    if use >= 2:
        orders.extend(itertools.permutations(range(use), use))
    seen: set[tuple[int, ...]] = set()
    result: list[tuple[int, ...]] = []
    for order in orders:
        if order not in seen:
            seen.add(order)
            result.append(order)
    return result


def _readable(raw: bytes) -> str:
    return "".join(chr(b) if 32 <= b <= 126 or b in (9, 10, 13) else "." for b in raw)


def _score_text(text: str) -> float:
    if not text:
        return 0.0
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\r\n\t")
    score = printable / len(text)
    if _FLAG_RE.search(text):
        score += 2.0
    return score


def scan_orders(pixels: bytes, channels: int, names: tuple[str, ...],
                bit: int = 0, bit_order: str = "msb",
                max_bytes: int = 2048, rows: bool = False,
                width: int = 0, max_results: int = 800) -> list[RowScan]:
    """按所有通道排列提取 LSB,返回可直接展示的文本行。

    max_bytes <= 0 时表示提取整张图全部容量(安全上限 256KB),绝不漏掉藏在中后段的 Flag!
    """
    orders = channel_orders(channels)
    if not orders:
        return []
    effective_limit = min(max_bytes, 262144) if max_bytes > 0 else 262144
    labels = tuple(names[index] if index < len(names) else str(index)
                   for index in range(min(channels, 4)))
    results: list[RowScan] = []

    def add(label: str, raw: bytes, offset: int) -> None:
        text = _readable(raw)
        score = _score_text(text)
        flag_match = _FLAG_RE.search(text)
        # 若整图提取很长且 Flag 藏在后半段,把命中位置摘到前面方便一眼看到
        display = text
        if len(display) > 4096 and max_bytes > 0:
            display = display[:4096] + "…"
        if flag_match and flag_match.start() >= 200:
            win_start = max(0, flag_match.start() - 32)
            win_end = min(len(text), flag_match.end() + 32)
            display = f"[命中偏移 {flag_match.start()}] …{text[win_start:win_end]}…  | 开头: {display[:200]}"
        results.append(RowScan(label, display, score, bool(flag_match), offset))

    if not rows:
        for order in orders:
            label = "".join(labels[i] for i in order)
            raw = extract_bytes(
                pixels, channels, order[0], bit, effective_limit,
                bit_order=bit_order, channels_sel=order,
            )
            add(label, raw, 0)
    else:
        if width <= 0:
            return []
        total_pixels = len(pixels) // channels
        height = total_pixels // width
        for order in orders:
            label = "".join(labels[i] for i in order)
            for y in range(height):
                start = y * width * channels
                end = start + width * channels
                raw = extract_bytes(
                    pixels[start:end], channels, order[0], bit, effective_limit,
                    bit_order=bit_order, channels_sel=order,
                )
                text = _readable(raw)
                score = _score_text(text)
                if _FLAG_RE.search(text) or score >= 0.85:
                    results.append(RowScan(
                        f"{label} row {y + 1}", text, score,
                        bool(_FLAG_RE.search(text)), start // channels,
                    ))
                if len(results) >= max_results:
                    return _rank(results)
    return _rank(results)


def _rank(results: list[RowScan]) -> list[RowScan]:
    """flag 行优先,其次按可打印评分和标签排序。"""
    return sorted(results, key=lambda item: (not item.has_flag, -item.score, item.label))
