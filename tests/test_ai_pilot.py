"""AI 模型通信规范、安全工具注册表与编解码试点闭环测试。"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.ai_client import (
    AgentEvent,
    AgentRunner,
    DemoMockClient,
    parse_assistant_message,
)
from core.ai_tools import (
    MAX_TOOL_OUTPUT_CHARS,
    PILOT_SYSTEM_PROMPT,
    build_demo_challenge,
    build_pilot_registry,
)

try:
    from PySide6.QtWidgets import QApplication

    from ui.main_window import MainWindow
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]
    MainWindow = None  # type: ignore[assignment]


class AiProtocolAndToolsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = build_pilot_registry()

    def test_parse_native_openai_tool_calls_and_reasoning(self) -> None:
        msg = {
            "role": "assistant",
            "reasoning_content": "先尝试维吉尼亚解密",
            "content": "",
            "tool_calls": [
                {
                    "id": "call_abc",
                    "type": "function",
                    "function": {
                        "name": "codec_transform",
                        "arguments": '{"codec":"维吉尼亚","action":"decode","text":"kpfj","key":"ctf"}',
                    },
                }
            ],
        }
        turn = parse_assistant_message(msg)
        self.assertEqual(turn.thinking, "先尝试维吉尼亚解密")
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].name, "codec_transform")
        self.assertEqual(turn.tool_calls[0].arguments["key"], "ctf")

    def test_parse_qwen_xml_tool_call_and_think_tags(self) -> None:
        msg = {
            "role": "assistant",
            "content": (
                "<think>\n检测到 UTF-8 被当成 Latin-1 的典型乱码特征。\n</think>\n"
                "<tool_call>\n"
                '{"name": "mojibake_repair", "arguments": {"text": "æµ‹è¯•"}}\n'
                "</tool_call>"
            ),
        }
        turn = parse_assistant_message(msg)
        self.assertIn("典型乱码特征", turn.thinking)
        self.assertEqual(turn.content, "")
        self.assertEqual(len(turn.tool_calls), 1)
        self.assertEqual(turn.tool_calls[0].name, "mojibake_repair")
        self.assertEqual(turn.tool_calls[0].arguments["text"], "æµ‹è¯•")

    def test_jsfuck_is_blocked_by_security_policy(self) -> None:
        listing = self.registry.execute("codec_list", {})
        self.assertTrue(listing.ok)
        self.assertNotIn("JSFuck", listing.output)

        res = self.registry.execute(
            "codec_transform",
            {"codec": "JSFuck", "action": "decode", "text": "[]+![]"},
        )
        self.assertFalse(res.ok)
        self.assertIn("禁止 AI 自动调用", res.error)

    def test_codec_transform_vigenere_and_mojibake(self) -> None:
        enc = self.registry.execute(
            "codec_transform",
            {"codec": "vigenere", "action": "encode", "text": "flag{hello_qwen}", "key": "key"},
        )
        self.assertTrue(enc.ok)
        dec = self.registry.execute(
            "codec_transform",
            {"codec": "维吉尼亚密码", "action": "decode", "text": enc.output, "key": "key"},
        )
        self.assertTrue(dec.ok)
        self.assertTrue(dec.flag_found)
        self.assertEqual(dec.output, "flag{hello_qwen}")

        garbled = "flag{乱码测试成功}".encode("utf-8").decode("latin-1")
        repaired = self.registry.execute("mojibake_repair", {"text": garbled})
        self.assertTrue(repaired.ok)
        self.assertTrue(repaired.flag_found)
        self.assertIn("flag{乱码测试成功}", repaired.output)

    def test_output_truncation_guard(self) -> None:
        huge = "A" * (MAX_TOOL_OUTPUT_CHARS + 500)
        res = self.registry.execute(
            "codec_transform",
            {"codec": "ROT13", "action": "decode", "text": huge},
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.truncated)
        self.assertIn("已截断", res.output)

    def test_end_to_end_agent_runner_and_sft_jsonl_export(self) -> None:
        prompt, inner_hex, key = build_demo_challenge()
        client = DemoMockClient(inner_hex=inner_hex, key=key)
        events: list[AgentEvent] = []
        runner = AgentRunner(
            client=client,
            registry=self.registry,
            system_prompt=PILOT_SYSTEM_PROMPT,
            max_steps=6,
        )
        session = runner.run(prompt, on_event=events.append)
        self.assertTrue(session.flag_found)
        self.assertEqual(session.steps_used, 3)
        self.assertIn("flag{ctfusion_ai_pilot_ready}", session.final_answer)

        # 校验导出的微调数据集单行 JSONL 结构
        sft_row = json.loads(session.to_sft_jsonl())
        self.assertEqual(len(sft_row["tools"]), 4)
        roles = [m["role"] for m in sft_row["messages"]]
        self.assertEqual(
            roles,
            ["system", "user", "assistant", "tool", "assistant", "tool", "assistant"],
        )


@unittest.skipUnless(QApplication is not None, "需要安装 PySide6")
class AiPanelUiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.window = MainWindow()

    def tearDown(self) -> None:
        self.window.close()

    def test_decoder_handoff_to_ai_panel(self) -> None:
        dec = self.window.decoder_panel
        dec.combo.setCurrentIndex(
            next(
                i
                for i in range(dec.combo.count())
                if dec.combo.itemData(i).name == "RC4"
            )
        )
        dec.key_edit.setText("ctf2026")
        dec.input_edit.setPlainText("9a8b7c6d")
        dec._on_ai_assist()

        self.assertIs(self.window.tabs.currentWidget(), self.window.ai_panel)
        loaded = self.window.ai_panel.prompt_edit.toPlainText()
        self.assertIn("ctf2026", loaded)
        self.assertIn("9a8b7c6d", loaded)


if __name__ == "__main__":
    unittest.main()
