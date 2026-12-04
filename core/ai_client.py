"""AI 模型通信协议、双通道工具调用解析器与有界 Agent 循环引擎。

严格遵循 docs/AI_DEV_SPEC.md 规范：
1. 仅使用 Python 标准库（urllib / json），零重型第三方依赖，保护打包体积；
2. 同时兼容标准 OpenAI `tool_calls` 与本地微调模型 `<tool_call>` 标签输出；
3. 自动剥离 `<think>...</think>` 或 `reasoning_content` 思维链；
4. 对话轨迹原生对齐 LLaMA-Factory / Unsloth OpenAI Tool-Calling JSONL 格式。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_API_KEY = "ollama"
DEFAULT_MODEL = "qwen3:8b"
HARD_MAX_STEPS = 12

_THINK_RE = re.compile(r"<think>\s*(.*?)\s*</think>", re.DOTALL | re.IGNORECASE)
_TOOL_CALL_TAG_RE = re.compile(
    r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL | re.IGNORECASE
)


class AIClientError(RuntimeError):
    """模型连接或协议解析错误（面向界面直接展示）。"""


@dataclass
class AIConfig:
    base_url: str = DEFAULT_BASE_URL
    api_key: str = DEFAULT_API_KEY
    model: str = DEFAULT_MODEL
    temperature: float = 0.2
    max_steps: int = 6
    timeout_sec: int = 60
    enable_thinking: bool = True

    def normalized_base_url(self) -> str:
        url = (self.base_url or DEFAULT_BASE_URL).strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            url = "http://" + url
        return url

    def clamped_max_steps(self) -> int:
        return max(1, min(int(self.max_steps or 6), HARD_MAX_STEPS))

    def clamped_timeout(self) -> int:
        return max(5, min(int(self.timeout_sec or 60), 300))

    def clamped_temperature(self) -> float:
        return max(0.0, min(float(self.temperature), 1.5))


@dataclass(frozen=True)
class ToolCallRequest:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class AssistantTurn:
    content: str
    thinking: str = ""
    tool_calls: list[ToolCallRequest] = field(default_factory=list)

    def to_openai_message(self, include_thinking: bool = True) -> dict[str, Any]:
        """转为标准 OpenAI / SFT 微调训练所需的 assistant 消息字典。"""
        body = self.content or ""
        if include_thinking and self.thinking:
            body = f"<think>\n{self.thinking}\n</think>\n{body}".strip()
        msg: dict[str, Any] = {"role": "assistant", "content": body}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": call.id,
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": json.dumps(call.arguments, ensure_ascii=False),
                    },
                }
                for call in self.tool_calls
            ]
        return msg


def _parse_json_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"_raw": text}
    return {}


def parse_assistant_message(message: dict[str, Any]) -> AssistantTurn:
    """归一化解析模型返回的 message，兼容原生 tool_calls 与 <tool_call> 文本标签。"""
    raw_content = str(message.get("content") or "")
    reasoning = str(message.get("reasoning_content") or "").strip()

    think_parts: list[str] = []
    if reasoning:
        think_parts.append(reasoning)

    for match in _THINK_RE.finditer(raw_content):
        chunk = match.group(1).strip()
        if chunk:
            think_parts.append(chunk)
    cleaned = _THINK_RE.sub("", raw_content)

    # 处理未闭合的 <think> 标签兜底
    if "<think>" in cleaned.lower():
        idx = cleaned.lower().find("<think>")
        dangling = cleaned[idx + len("<think>"):].strip()
        if dangling:
            think_parts.append(dangling)
        cleaned = cleaned[:idx]

    calls: list[ToolCallRequest] = []
    native_calls = message.get("tool_calls")
    if isinstance(native_calls, list):
        for idx, item in enumerate(native_calls, start=1):
            if not isinstance(item, dict):
                continue
            fn = item.get("function") or {}
            name = str(fn.get("name") or item.get("name") or "").strip()
            if not name:
                continue
            call_id = str(item.get("id") or f"call_{idx}")
            args = _parse_json_arguments(fn.get("arguments", {}))
            calls.append(ToolCallRequest(id=call_id, name=name, arguments=args))

    # 通道 B：回退解析 <tool_call>{...}</tool_call> 标签（常见于本地 GGUF / Qwen 微调权重）
    if not calls and "<tool_call>" in cleaned.lower():
        for idx, match in enumerate(_TOOL_CALL_TAG_RE.finditer(cleaned), start=1):
            payload_text = match.group(1).strip()
            try:
                payload = json.loads(payload_text)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            name = str(payload.get("name") or "").strip()
            if not name:
                continue
            args = _parse_json_arguments(payload.get("arguments", {}))
            calls.append(ToolCallRequest(id=f"call_{idx}", name=name, arguments=args))
        cleaned = _TOOL_CALL_TAG_RE.sub("", cleaned)

    return AssistantTurn(
        content=cleaned.strip(),
        thinking="\n\n".join(think_parts).strip(),
        tool_calls=calls,
    )


class ChatClientProtocol(Protocol):
    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AssistantTurn: ...


class OpenAICompatClient:
    """基于标准库 urllib 的 OpenAI 兼容客户端（支持 Ollama / vLLM / llama.cpp / 云端 API）。"""

    def __init__(self, config: AIConfig) -> None:
        self.config = config

    def _headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "CTFusion-Agent/1.0",
        }
        token = (self.config.api_key or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def list_models(self) -> list[str]:
        """查询 {base_url}/models 验证连接并返回可用模型 ID 列表。"""
        url = f"{self.config.normalized_base_url()}/models"
        req = urllib.request.Request(url, headers=self._headers(), method="GET")
        try:
            with urllib.request.urlopen(
                req, timeout=min(10, self.config.clamped_timeout())
            ) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise AIClientError(f"HTTP {exc.code}: {detail or exc.reason}") from exc
        except urllib.error.URLError as exc:
            raise AIClientError(
                f"无法连接到模型服务 ({url})：{exc.reason}\n"
                "请确认本地 Ollama / 推理服务已启动，或在设置中检查接口地址。"
            ) from exc
        except json.JSONDecodeError as exc:
            raise AIClientError(f"模型列表返回了非 JSON 响应：{exc}") from exc

        items = data.get("data") if isinstance(data, dict) else None
        if not isinstance(items, list):
            return []
        models = [
            str(item.get("id")).strip()
            for item in items
            if isinstance(item, dict) and item.get("id")
        ]
        return models

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AssistantTurn:
        url = f"{self.config.normalized_base_url()}/chat/completions"
        payload: dict[str, Any] = {
            "model": (self.config.model or DEFAULT_MODEL).strip(),
            "messages": messages,
            "temperature": self.config.clamped_temperature(),
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        raw_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url, data=raw_body, headers=self._headers(), method="POST"
        )
        try:
            with urllib.request.urlopen(
                req, timeout=self.config.clamped_timeout()
            ) as resp:
                resp_text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:400]
            raise AIClientError(
                f"模型请求失败 (HTTP {exc.code})：{detail or exc.reason}"
            ) from exc
        except urllib.error.URLError as exc:
            raise AIClientError(
                f"无法连接到模型服务 ({url})：{exc.reason}\n"
                "若使用本地模型，请先启动 `ollama serve`；也可点击「内置演练」免模型体验全链路。"
            ) from exc

        try:
            data = json.loads(resp_text)
        except json.JSONDecodeError as exc:
            raise AIClientError(f"模型返回了无效的 JSON：{exc}") from exc

        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list) or not choices:
            err = data.get("error") if isinstance(data, dict) else None
            raise AIClientError(f"模型未返回有效结果：{err or resp_text[:200]}")

        first_msg = choices[0].get("message") or {}
        if not isinstance(first_msg, dict):
            raise AIClientError("响应缺少 message 对象")
        return parse_assistant_message(first_msg)


@dataclass
class AgentEvent:
    """向 UI 实时投递的步骤事件。"""

    kind: str  # "step" | "thinking" | "tool_call" | "tool_result" | "answer"
    step: int
    title: str = ""
    detail: str = ""
    flag_found: bool = False


@dataclass
class AgentSession:
    """保存完整一次 Agent 研判轨迹，可直接导出为微调数据集样本。"""

    tools_schema: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    final_answer: str = ""
    steps_used: int = 0
    flag_found: bool = False
    stopped_early: bool = False

    def to_sft_record(self) -> dict[str, Any]:
        """导出符合 LLaMA-Factory / Unsloth OpenAI Tool-Use 规范的单条训练字典。"""
        return {
            "tools": self.tools_schema,
            "messages": self.messages,
        }

    def to_sft_jsonl(self) -> str:
        return json.dumps(self.to_sft_record(), ensure_ascii=False)


class AgentRunner:
    """有界多步工具调用执行器（ReAct / Function-Calling Loop）。"""

    def __init__(
        self,
        client: ChatClientProtocol,
        registry: Any,
        system_prompt: str,
        max_steps: int = 6,
        include_thinking_in_history: bool = True,
    ) -> None:
        self.client = client
        self.registry = registry
        self.system_prompt = system_prompt
        self.max_steps = max(1, min(int(max_steps), HARD_MAX_STEPS))
        self.include_thinking_in_history = include_thinking_in_history
        self._cancelled = False

    def cancel(self) -> None:
        self._cancelled = True

    def run(
        self,
        user_prompt: str,
        on_event: Callable[[AgentEvent], None] | None = None,
    ) -> AgentSession:
        def emit(event: AgentEvent) -> None:
            if on_event is not None:
                on_event(event)

        tools_schema = self.registry.openai_schemas()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user_prompt.strip()},
        ]
        session = AgentSession(tools_schema=tools_schema, messages=messages)

        for step in range(1, self.max_steps + 1):
            if self._cancelled:
                session.stopped_early = True
                break

            emit(AgentEvent(kind="step", step=step, title=f"第 {step} 轮推理请求中…"))
            turn = self.client.chat(messages=messages, tools=tools_schema)
            session.steps_used = step

            if turn.thinking:
                emit(
                    AgentEvent(
                        kind="thinking",
                        step=step,
                        title=f"第 {step} 轮思考过程",
                        detail=turn.thinking,
                    )
                )

            messages.append(
                turn.to_openai_message(
                    include_thinking=self.include_thinking_in_history
                )
            )

            if not turn.tool_calls:
                session.final_answer = turn.content
                emit(
                    AgentEvent(
                        kind="answer",
                        step=step,
                        title="研判完成",
                        detail=turn.content,
                        flag_found=session.flag_found,
                    )
                )
                return session

            for call in turn.tool_calls:
                if self._cancelled:
                    session.stopped_early = True
                    return session

                args_preview = json.dumps(call.arguments, ensure_ascii=False)
                emit(
                    AgentEvent(
                        kind="tool_call",
                        step=step,
                        title=f"调用工具: {call.name}",
                        detail=args_preview,
                    )
                )
                result = self.registry.execute(call.name, call.arguments)
                if result.flag_found:
                    session.flag_found = True

                result_json = result.to_json()
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "name": call.name,
                        "content": result_json,
                    }
                )
                emit(
                    AgentEvent(
                        kind="tool_result",
                        step=step,
                        title=f"工具返回: {result.summary}",
                        detail=result.output or result.error,
                        flag_found=result.flag_found,
                    )
                )

        # 达到最大工具轮数后，发一次不带 tools 的收尾总结请求
        if not self._cancelled:
            messages.append(
                {
                    "role": "user",
                    "content": "已达到最大工具调用轮数，请基于以上工具输出直接给出最终破译结论。",
                }
            )
            final_turn = self.client.chat(messages=messages, tools=None)
            messages.append(
                final_turn.to_openai_message(
                    include_thinking=self.include_thinking_in_history
                )
            )
            session.final_answer = final_turn.content
            emit(
                AgentEvent(
                    kind="answer",
                    step=session.steps_used,
                    title="达到最大轮数，输出总结",
                    detail=final_turn.content,
                    flag_found=session.flag_found,
                )
            )
        return session


class DemoMockClient:
    """内置免模型演练客户端：无需启动 Ollama 即可在本地完整跑通一遍多步工具调用规范。"""

    def __init__(self, inner_hex: str, key: str = "fusion2026") -> None:
        self._inner_hex = inner_hex
        self._key = key
        self._round = 0

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
    ) -> AssistantTurn:
        self._round += 1
        user_text = next(
            (m["content"] for m in messages if m.get("role") == "user"), ""
        )
        # 提取外层密文行
        cipher_match = re.search(r"密文[:：]\s*(\S+)", user_text)
        outer_cipher = cipher_match.group(1) if cipher_match else self._inner_hex

        if self._round == 1:
            return AssistantTurn(
                thinking=(
                    "观察输入：题目给出了带 `=` 结尾的可疑 Base64 字符串，同时附带线索 "
                    f"`key={self._key}`。先调用 `codec_smart_chain` 剥离外层无密钥编码，"
                    "避免人工手算出错。"
                ),
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="demo_call_1",
                        name="codec_smart_chain",
                        arguments={"text": outer_cipher, "max_depth": 3},
                    )
                ],
            )

        if self._round == 2:
            # 从上一轮 tool 返回中提取剥离后的 hex
            hex_candidate = self._inner_hex
            for m in reversed(messages):
                if m.get("role") == "tool":
                    try:
                        data = json.loads(m["content"])
                        hits = data.get("meta", {}).get("hits", [])
                        if hits:
                            hex_candidate = hits[0].get("output", hex_candidate)
                    except json.JSONDecodeError:
                        pass
                    break

            return AssistantTurn(
                thinking=(
                    f"外层 Base64 解码后得到纯十六进制串 `{hex_candidate}`，无密钥链未能直接出 Flag。"
                    f"结合题目提示的密钥 `{self._key}`，在 CTF 中十六进制流密文配任意长度密钥最常见的是 RC4。"
                    "调用 `codec_transform` 执行 RC4(format=hex) 解码。"
                ),
                content="",
                tool_calls=[
                    ToolCallRequest(
                        id="demo_call_2",
                        name="codec_transform",
                        arguments={
                            "codec": "RC4",
                            "action": "decode",
                            "text": hex_candidate,
                            "key": self._key,
                            "format": "hex",
                        },
                    )
                ],
            )

        # 第 3 轮：读取工具解出的明文做最终汇报
        recovered = ""
        for m in reversed(messages):
            if m.get("role") == "tool":
                try:
                    recovered = json.loads(m["content"]).get("output", "")
                except json.JSONDecodeError:
                    pass
                break

        return AssistantTurn(
            thinking="RC4 解密结果已命中标准 Flag 格式，整理完整解码链路返回给用户。",
            content=(
                "破译成功！完整多步还原链路如下：\n"
                "1. 外层剥离：`Base64 解码` → 得到十六进制密文流\n"
                f"2. 内层解密：`RC4 解码`（密钥 `{self._key}`，`format=hex`）\n\n"
                f"最终结果：`{recovered}`"
            ),
            tool_calls=[],
        )
