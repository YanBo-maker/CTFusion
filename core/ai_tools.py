"""CTFusion AI 工具注册表与首批试点工具包（编解码 + 乱码修复）。

严格遵循 docs/AI_DEV_SPEC.md 第 4 节规范：
- 统一 ToolSpec 注册与 JSON Schema 导出；
- 统一 ToolResult 返回信封，捕获全部业务异常转化为结构化错误提示；
- 强制拦截 JSFuck 等高危代码执行类组件，限制输出长度在 4096 字符以内。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

from core import mojibake
from core.chain import smart_decode
from core.codecs import get_all
from core.codecs.base import CodecBase, CodecError, has_flag, readability

MAX_TOOL_OUTPUT_CHARS = 4096

# 安全红线：严禁暴露给 AI 自动执行的编解码器（JSFuck 会调用本机 Node.js 执行代码）
BLOCKED_CODECS: frozenset[str] = frozenset({"JSFuck"})

# 常见中英文别名映射，降低 7B~9B 小模型拼写偏差导致的调用失败率
_CODEC_ALIASES: dict[str, str] = {
    "hex": "Base16",
    "base16": "Base16",
    "base32": "Base32",
    "base45": "Base45",
    "base58": "Base58",
    "base62": "Base62",
    "base64": "Base64",
    "base85": "Base85",
    "ascii85": "Ascii85",
    "base91": "Base91",
    "base92": "Base92",
    "aes": "AES",
    "rc4": "RC4",
    "arc4": "RC4",
    "caesar": "凯撒密码",
    "凯撒": "凯撒密码",
    "vigenere": "维吉尼亚",
    "维吉尼亚密码": "维吉尼亚",
    "affine": "仿射密码",
    "railfence": "栅栏密码",
    "rail_fence": "栅栏密码",
    "栅栏": "栅栏密码",
    "morse": "摩斯电码",
    "摩斯": "摩斯电码",
    "bacon": "培根密码",
    "rot13": "ROT13",
    "atbash": "Atbash",
    "url": "URL 编码",
    "urlencode": "URL 编码",
    "zerowidth": "零宽字符",
}

PILOT_SYSTEM_PROMPT = (
    "你是 CTFusion 内置的 CTF 智能研判助手。你拥有确定性的本地编解码与乱码修复工具。\n"
    "请严格遵守以下准则：\n"
    "1. 绝不心算任何 Base/Hex/古典密码/对称加密/乱码转换，必须调用工具获取精确结果；\n"
    "2. 遇到未知套娃编码先调用 `codec_smart_chain` 剥离无密钥层；\n"
    "3. 若题目包含提示词、密码、偏移量、IV 或自定义字母表，结合线索调用 `codec_transform`；\n"
    "4. 遇到中文或拉丁字符乱码（如 æµ‹è¯•、娴嬭瘯）调用 `mojibake_repair`；\n"
    "5. 一旦工具返回 `flag_found: true` 或清晰可读的目标答案，立即停止调用工具并总结破译路径。"
)


@dataclass
class ToolResult:
    ok: bool
    tool: str
    summary: str
    output: str = ""
    flag_found: bool = False
    truncated: bool = False
    meta: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tool": self.tool,
            "summary": self.summary,
            "output": self.output,
            "flag_found": self.flag_found,
            "truncated": self.truncated,
            "meta": self.meta,
            "error": self.error,
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit] + f"\n…[已截断，原始长度 {len(text)} 字符]", True


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any]], ToolResult]
    category: str = "general"

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """统一管理暴露给 AI 模型的本地只读工具集。"""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def names(self) -> list[str]:
        return list(self._tools.keys())

    def openai_schemas(self) -> list[dict[str, Any]]:
        return [spec.to_openai_schema() for spec in self._tools.values()]

    def execute(self, name: str, arguments: dict[str, Any] | None = None) -> ToolResult:
        spec = self._tools.get(name)
        if spec is None:
            return ToolResult(
                ok=False,
                tool=name,
                summary=f"未知工具: {name}",
                error=f"未注册的工具 `{name}`，可用工具：{', '.join(self.names())}",
            )
        safe_args = arguments if isinstance(arguments, dict) else {}
        try:
            return spec.handler(safe_args)
        except Exception as exc:  # 兜底保证任何内部异常都不中断 Agent 循环
            return ToolResult(
                ok=False,
                tool=name,
                summary=f"{name} 执行异常",
                error=str(exc),
            )


def _resolve_codec(query: str) -> CodecBase | None:
    raw = (query or "").strip()
    if not raw:
        return None
    mapped = _CODEC_ALIASES.get(raw.lower(), raw)
    codecs = get_all()
    for c in codecs:
        if c.name == mapped or c.name.lower() == mapped.lower():
            return c
    for c in codecs:
        if raw.lower() in c.name.lower():
            return c
    return None


def _tool_codec_list(args: dict[str, Any]) -> ToolResult:
    keyword = str(args.get("keyword") or "").strip().lower()
    items: list[dict[str, Any]] = []
    for c in get_all():
        if c.name in BLOCKED_CODECS:
            continue
        if keyword and keyword not in c.name.lower() and keyword not in c.category.lower():
            continue
        entry: dict[str, Any] = {
            "name": c.name,
            "category": c.category,
            "one_way": c.one_way,
            "need_key": c.need_key,
            "need_iv": c.need_iv,
            "need_alphabet": c.need_alphabet,
        }
        if c.params:
            entry["params"] = [
                {"name": p_name, "default": p_def} for p_name, _label, p_def in c.params
            ]
        items.append(entry)

    out_text, truncated = _truncate(json.dumps(items, ensure_ascii=False, indent=2))
    return ToolResult(
        ok=True,
        tool="codec_list",
        summary=f"共查询到 {len(items)} 种可用安全算法",
        output=out_text,
        truncated=truncated,
        meta={"count": len(items)},
    )


def _tool_codec_smart_chain(args: dict[str, Any]) -> ToolResult:
    text = str(args.get("text") or "")
    if not text.strip():
        return ToolResult(
            ok=False,
            tool="codec_smart_chain",
            summary="输入为空",
            error="参数 `text` 不能为空",
        )
    max_depth = max(1, min(int(args.get("max_depth") or 3), 4))
    hits = smart_decode(text, max_depth=max_depth)
    if not hits:
        # 补充：若单层 Base64/Hex 解出的是非标准可见流（例如内层加密的二进制字节），转成 Hex 提示给模型！
        extra_hint = _probe_binary_envelope(text)
        if extra_hint is not None:
            kind, hex_payload = extra_hint
            preview, trunc = _truncate(hex_payload)
            return ToolResult(
                ok=True,
                tool="codec_smart_chain",
                summary=f"外层 `{kind}` 解码为非文本字节流（可能内层仍有对称密码加密），已转为 Hex",
                output=preview,
                flag_found=False,
                truncated=trunc,
                meta={
                    "hits": [
                        {
                            "path": [kind, "Hex(bytes)"],
                            "output": preview,
                            "category": "二进制密文流",
                            "score": 0.5,
                        }
                    ]
                },
            )
        return ToolResult(
            ok=True,
            tool="codec_smart_chain",
            summary="无密钥链式解码未命中可读文本（可能需要密钥、自定义码表或属于乱码）",
            output="",
            meta={"hits": []},
        )

    serialized_hits = [
        {
            "path": h.path,
            "output": h.output[:800],
            "score": h.score,
            "category": h.category,
        }
        for h in hits[:8]
    ]
    top = hits[0]
    lines = [
        f"[{' -> '.join(h.path)}] ({h.category}, score={h.score}): {h.output}"
        for h in hits[:6]
    ]
    out_text, truncated = _truncate("\n".join(lines))
    flag_hit = any(has_flag(h.output) for h in hits)
    return ToolResult(
        ok=True,
        tool="codec_smart_chain",
        summary=(
            f"命中 {len(hits)} 条候选路径，最优路径：{' -> '.join(top.path)}"
            + ("（已发现 Flag！）" if flag_hit else "")
        ),
        output=out_text,
        flag_found=flag_hit,
        truncated=truncated,
        meta={"hits": serialized_hits},
    )


def _probe_binary_envelope(text: str) -> tuple[str, str] | None:
    """当外层 Base64 解出来是不可打印的加密字节流（如 RC4/AES 密文）时，返回其 Hex 供下一轮解密。"""
    import base64
    import binascii
    import re as _re

    cleaned = _re.sub(r"\s+", "", text)
    if len(cleaned) < 8:
        return None
    if _re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", cleaned) and len(cleaned) % 4 == 0:
        try:
            raw = base64.b64decode(cleaned, validate=True)
            if raw:
                return ("Base64", raw.hex())
        except (binascii.Error, ValueError):
            return None
    return None


def _tool_codec_transform(args: dict[str, Any]) -> ToolResult:
    codec_name = str(args.get("codec") or "").strip()
    action = str(args.get("action") or "decode").strip().lower()
    text = str(args.get("text") or "")
    key = str(args.get("key") or "")
    iv = str(args.get("iv") or "")
    alphabet = str(args.get("alphabet") or "")

    if not codec_name:
        return ToolResult(
            ok=False,
            tool="codec_transform",
            summary="缺少算法名",
            error="请提供 `codec` 参数（可先调用 `codec_list` 查看算法名称）",
        )
    if not text:
        return ToolResult(
            ok=False,
            tool="codec_transform",
            summary="输入为空",
            error="参数 `text` 不能为空",
        )

    codec = _resolve_codec(codec_name)
    if codec is None:
        return ToolResult(
            ok=False,
            tool="codec_transform",
            summary=f"找不到算法 `{codec_name}`",
            error=f"未找到算法 `{codec_name}`，请调用 `codec_list` 查看精确名称",
        )
    if codec.name in BLOCKED_CODECS:
        return ToolResult(
            ok=False,
            tool="codec_transform",
            summary=f"安全策略拦截: {codec.name}",
            error=f"`{codec.name}` 涉及外部代码执行，按安全规范禁止 AI 自动调用",
        )

    # 合并默认参数与传入参数（支持扁平顶层参数如 format/mode/shift，也支持嵌套 params 字典）
    merged_params: dict[str, str] = {
        p_name: p_default for p_name, _label, p_default in codec.params
    }
    nested = args.get("params")
    if isinstance(nested, dict):
        for k, v in nested.items():
            if v is not None:
                merged_params[str(k)] = str(v)
    for k in (
        "format",
        "mode",
        "padding",
        "key_format",
        "iv_format",
        "plaintext_format",
        "shift",
        "rails",
        "fence_type",
        "a",
        "b",
    ):
        if k in args and args[k] is not None and str(args[k]) != "":
            merged_params[k] = str(args[k])

    try:
        if action == "encode":
            raw_out = codec.encode(
                text, key=key, iv=iv, alphabet=alphabet, **merged_params
            )
        elif action == "decode":
            if codec.one_way:
                return ToolResult(
                    ok=False,
                    tool="codec_transform",
                    summary=f"{codec.name} 为单向哈希",
                    error=f"`{codec.name}` 是单向哈希算法，不支持直接解码",
                )
            raw_out = codec.decode(
                text, key=key, iv=iv, alphabet=alphabet, **merged_params
            )
        else:
            return ToolResult(
                ok=False,
                tool="codec_transform",
                summary="无效的 action",
                error="`action` 仅支持 `decode` 或 `encode`",
            )
    except CodecError as exc:
        return ToolResult(
            ok=False,
            tool="codec_transform",
            summary=f"{codec.name} {action} 失败",
            error=str(exc),
            meta={"codec": codec.name, "action": action},
        )

    # 处理二进制不可见输出（surrogateescape）转可读展示 + hex 备份
    raw_bytes = CodecBase.to_bytes(raw_out)
    display_text = raw_bytes.decode("utf-8", errors="replace")
    out_text, truncated = _truncate(display_text)
    flag_hit = has_flag(display_text)
    score = readability(display_text)

    meta: dict[str, Any] = {
        "codec": codec.name,
        "action": action,
        "readability": score,
    }
    if "\ufffd" in display_text:
        meta["output_hex"] = raw_bytes[:256].hex()

    return ToolResult(
        ok=True,
        tool="codec_transform",
        summary=(
            f"{codec.name} {'解码' if action == 'decode' else '编码'}成功"
            + ("（检测到 Flag！）" if flag_hit else "")
        ),
        output=out_text,
        flag_found=flag_hit,
        truncated=truncated,
        meta=meta,
    )


def _tool_mojibake_repair(args: dict[str, Any]) -> ToolResult:
    text = str(args.get("text") or "")
    if not text.strip():
        return ToolResult(
            ok=False,
            tool="mojibake_repair",
            summary="输入为空",
            error="参数 `text` 不能为空",
        )
    source_enc = str(args.get("source_encoding") or "").strip()
    target_enc = str(args.get("target_encoding") or "").strip()
    input_is_hex = bool(args.get("input_is_hex", False))

    if source_enc and target_enc:
        try:
            conv = mojibake.convert_text(
                text, source=source_enc, target=target_enc, input_is_hex=input_is_hex
            )
        except mojibake.MojibakeError as exc:
            return ToolResult(
                ok=False,
                tool="mojibake_repair",
                summary="指定编码转换失败",
                error=str(exc),
            )
        out_text, truncated = _truncate(conv.text)
        flag_hit = has_flag(conv.text)
        return ToolResult(
            ok=True,
            tool="mojibake_repair",
            summary=f"编码转换成功 ({conv.method})",
            output=out_text,
            flag_found=flag_hit,
            truncated=truncated,
            meta={"method": conv.method},
        )

    if input_is_hex:
        try:
            raw = mojibake.parse_hex_bytes(text)
        except mojibake.MojibakeError as exc:
            return ToolResult(
                ok=False, tool="mojibake_repair", summary="Hex 解析失败", error=str(exc)
            )
        candidates = mojibake.repair_bytes_candidates(raw, max_results=5)
    else:
        candidates = mojibake.repair_candidates(text, max_results=5)

    if not candidates:
        return ToolResult(
            ok=True,
            tool="mojibake_repair",
            summary="未找到更优的乱码修复候选",
            output="",
            meta={"candidates": []},
        )

    lines = [
        f"[{c.method}] (score={c.score}): {c.text}" for c in candidates[:5]
    ]
    out_text, truncated = _truncate("\n".join(lines))
    flag_hit = any(has_flag(c.text) for c in candidates)
    return ToolResult(
        ok=True,
        tool="mojibake_repair",
        summary=f"找到 {len(candidates)} 个修复候选，最佳方案：{candidates[0].method}",
        output=out_text,
        flag_found=flag_hit,
        truncated=truncated,
        meta={
            "candidates": [
                {"method": c.method, "text": c.text[:500], "score": c.score}
                for c in candidates[:5]
            ]
        },
    )


def build_pilot_registry() -> ToolRegistry:
    """构建首个落地试点的标准工具注册表（编解码 + 乱码修复）。"""
    reg = ToolRegistry()

    reg.register(
        ToolSpec(
            name="codec_list",
            category="codec",
            description="列出 CTFusion 支持的编解码与古典/对称密码算法及其所需参数（如是否需要密钥、IV、自定义码表）。",
            parameters={
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "可选过滤关键词，如 'Base'、'AES'、'古典密码'；留空返回全部安全算法。",
                    }
                },
            },
            handler=_tool_codec_list,
        )
    )

    reg.register(
        ToolSpec(
            name="codec_smart_chain",
            category="codec",
            description=(
                "对未知密文执行多层链式自动解码（支持 Base 家族、Hex、URL、摩斯、凯撒、ROT13 等无密钥套娃剥离）。"
                "若外层 Base64 内包裹二进制加密流，会自动返回其十六进制串供下一步对称解密。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "待解码的密文字符串"},
                    "max_depth": {
                        "type": "integer",
                        "description": "最大链式嵌套层数（1~4，默认 3）",
                    },
                },
                "required": ["text"],
            },
            handler=_tool_codec_smart_chain,
        )
    )

    reg.register(
        ToolSpec(
            name="codec_transform",
            category="codec",
            description=(
                "调用指定编解码/密码算法执行解码或编码。适用于已知或推断出密钥/偏移量/自定义字母表的场景，"
                "如 RC4、AES、维吉尼亚、仿射密码、栅栏密码、凯撒密码、自定义字母表 Base64 等。"
            ),
            parameters={
                "type": "object",
                "properties": {
                    "codec": {
                        "type": "string",
                        "description": "算法名称，如 'RC4'、'AES'、'维吉尼亚'、'Base64'、'凯撒密码'、'栅栏密码'",
                    },
                    "action": {
                        "type": "string",
                        "enum": ["decode", "encode"],
                        "description": "执行解码 ('decode') 或编码 ('encode')",
                    },
                    "text": {"type": "string", "description": "输入密文或明文"},
                    "key": {
                        "type": "string",
                        "description": "可选密钥（用于 AES / RC4 / 维吉尼亚 / Hill 等）",
                    },
                    "iv": {"type": "string", "description": "可选初始向量（用于 AES-CBC）"},
                    "alphabet": {
                        "type": "string",
                        "description": "可选自定义码表（用于换表 Base64/Base32 等）",
                    },
                    "format": {
                        "type": "string",
                        "description": "对称密码密文格式：'base64' 或 'hex'",
                    },
                    "mode": {
                        "type": "string",
                        "description": "AES 模式：'ECB' 或 'CBC'",
                    },
                    "shift": {
                        "type": "string",
                        "description": "凯撒密码偏移量整数（留空则爆破全部 25 种）",
                    },
                    "rails": {
                        "type": "string",
                        "description": "栅栏密码栏数整数",
                    },
                },
                "required": ["codec", "action", "text"],
            },
            handler=_tool_codec_transform,
        )
    )

    reg.register(
        ToolSpec(
            name="mojibake_repair",
            category="mojibake",
            description="自动检测并修复 CTF 常见字符集乱码（UTF-8/GBK/GB18030/Big5/Latin-1/CP1252 单双层错位），或按指定编码互转。",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "乱码文本或十六进制字节串"},
                    "input_is_hex": {
                        "type": "boolean",
                        "description": "输入是否为十六进制字节串（默认 false）",
                    },
                    "source_encoding": {
                        "type": "string",
                        "description": "可选手动源编码（如 'Latin-1'、'GBK'）；留空则自动枚举排序",
                    },
                    "target_encoding": {
                        "type": "string",
                        "description": "可选手动目标编码（如 'UTF-8'、'GB18030'）",
                    },
                },
                "required": ["text"],
            },
            handler=_tool_mojibake_repair,
        )
    )

    return reg


def build_demo_challenge() -> tuple[str, str, str]:
    """动态用 CTFusion 自身编码器生成一道『Base64 套 RC4(hex)』实战演练题。

    返回 (题目完整输入提示, 内层RC4十六进制密文, 密钥)。
    """
    import base64

    rc4 = _resolve_codec("RC4")
    assert rc4 is not None
    key = "fusion2026"
    flag = "flag{ctfusion_ai_pilot_ready}"
    inner_hex = rc4.encode(flag, key=key, format="hex", plaintext_format="string")
    outer_b64 = base64.b64encode(bytes.fromhex(inner_hex)).decode("ascii")
    prompt = (
        f"在一道 CTF Misc 题目的图片备注里发现了提示词：key={key}\n"
        f"同时提取出如下密文：{outer_b64}\n"
        "常规一键无密钥解码解不出 Flag，请调用工具帮我完成多层破译。"
    )
    return prompt, inner_hex, key
