"""AI 智能研判工作台（首个落地试点：编解码与乱码联合 Agent + 微调轨迹导出）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSettings, QThreadPool, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.ai_client import (
    AIClientError,
    AIConfig,
    AgentEvent,
    AgentRunner,
    AgentSession,
     DEFAULT_API_KEY,
    DEFAULT_BASE_URL,
    DEFAULT_MODEL,
    DemoMockClient,
    OpenAICompatClient,
)
from core.ai_tools import PILOT_SYSTEM_PROMPT, build_demo_challenge, build_pilot_registry
from ui import i18n
from ui.highlight import FLAG_BG, FLAG_FG, install_flag_highlighter
from ui.theme import MUTED

_PRESET_MODELS = (
    "qwen3:8b",
    "qwen3.5:9b",
    "qwen3.5:4b",
    "qwen2.5-coder:7b",
    "deepseek-r1:8b",
)


class _ProbeSignals(QObject):
    finished = Signal(object, str)  # (models_list, error)


class _ProbeTask(QRunnable):
    def __init__(self, config: AIConfig) -> None:
        super().__init__()
        self.config = config
        self.signals = _ProbeSignals()

    def run(self) -> None:
        try:
            models = OpenAICompatClient(self.config).list_models()
            self.signals.finished.emit(models, "")
        except Exception as exc:
            self.signals.finished.emit([], str(exc))


class _AgentSignals(QObject):
    stepEvent = Signal(object)       # AgentEvent
    finished = Signal(object, str)   # (AgentSession | None, error)


class _AgentTask(QRunnable):
    def __init__(self, runner: AgentRunner, prompt: str) -> None:
        super().__init__()
        self.runner = runner
        self.prompt = prompt
        self.signals = _AgentSignals()

    def run(self) -> None:
        try:
            session = self.runner.run(
                self.prompt,
                on_event=lambda ev: self.signals.stepEvent.emit(ev),
            )
            self.signals.finished.emit(session, "")
        except Exception as exc:
            self.signals.finished.emit(None, str(exc))


class AiPanel(QWidget):
    """本地大模型工具调用研判面板与 SFT 微调轨迹采集器。"""

    def __init__(self) -> None:
        super().__init__()
        self._registry = build_pilot_registry()
        self._runner: AgentRunner | None = None
        self._last_session: AgentSession | None = None
        self._active_task: _AgentTask | _ProbeTask | None = None
        self._build_ui()
        self.load_settings()

    # ---------------- UI 构建 ----------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(12)

        # 1. 模型连接配置组
        self.cfg_box = QGroupBox("模型连接配置")
        cfg_layout = QVBoxLayout(self.cfg_box)
        cfg_layout.setContentsMargins(12, 10, 12, 10)
        cfg_layout.setSpacing(8)
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(QLabel("接口地址:"))
        self.url_edit = QLineEdit(DEFAULT_BASE_URL)
        self.url_edit.setPlaceholderText("http://127.0.0.1:11434/v1")
        row1.addWidget(self.url_edit, 2)

        row1.addWidget(QLabel("模型名称:"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.setMinimumWidth(180)
        for m in _PRESET_MODELS:
            self.model_combo.addItem(m)
        row1.addWidget(self.model_combo, 1)
        cfg_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(QLabel("接口密钥:"))
        self.key_edit = QLineEdit(DEFAULT_API_KEY)
        self.key_edit.setEchoMode(QLineEdit.PasswordEchoOnEdit)
        self.key_edit.setPlaceholderText("本地 Ollama 填任意字符即可")
        row2.addWidget(self.key_edit, 1)

        row2.addWidget(QLabel("最大工具轮数:"))
        self.steps_spin = QSpinBox()
        self.steps_spin.setRange(1, 12)
        self.steps_spin.setValue(6)
        row2.addWidget(self.steps_spin)

        self.btn_probe = QPushButton("测试连接")
        self.btn_probe.clicked.connect(self._on_probe_connection)
        self.btn_save_cfg = QPushButton("保存配置")
        self.btn_save_cfg.clicked.connect(self._on_save_settings)
        row2.addWidget(self.btn_probe)
        row2.addWidget(self.btn_save_cfg)
        cfg_layout.addLayout(row2)
        layout.addWidget(self.cfg_box)

        # 2. 题目线索与指令输入区
        prompt_sec = QVBoxLayout()
        prompt_sec.setSpacing(5)
        prompt_head = QHBoxLayout()
        prompt_head.setSpacing(6)
        prompt_head.addWidget(QLabel("待研判密文与题目线索:"))
        prompt_head.addStretch()
        self.btn_demo = QPushButton("内置演练（免模型自检）")
        self.btn_demo.setToolTip("无需启动 Ollama，使用内置模拟响应器实测完整多步工具调用与微调样本导出")
        self.btn_demo.clicked.connect(self._on_run_demo)

        self.btn_run = QPushButton("开始 AI 研判")
        self.btn_run.setProperty("primary", True)
        self.btn_run.clicked.connect(self._on_run_real)

        self.btn_stop = QPushButton("停止")
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self._on_stop)

        for btn in (self.btn_demo, self.btn_run, self.btn_stop):
            prompt_head.addWidget(btn)
        prompt_sec.addLayout(prompt_head)

        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setPlaceholderText(
            "在此粘贴密文、乱码以及题目给出的任何提示（例如：图片备注提示 key=fusion2026，密文为……）"
        )
        self.prompt_edit.setMaximumHeight(100)
        install_flag_highlighter(self.prompt_edit)
        prompt_sec.addWidget(self.prompt_edit)
        layout.addLayout(prompt_sec)

        # 3. 多步工具调用轨迹树
        trace_sec = QVBoxLayout()
        trace_sec.setSpacing(5)
        trace_head = QHBoxLayout()
        trace_head.addWidget(QLabel("Agent 工具调用轨迹（点击条目查看完整输出）:"))
        trace_head.addStretch()
        self.status_label = QLabel("就绪（已挂载 4 项安全只读工具）")
        self.status_label.setStyleSheet(f"color:{MUTED};")
        trace_head.addWidget(self.status_label)
        trace_sec.addLayout(trace_head)

        self.trace_tree = QTreeWidget()
        self.trace_tree.setHeaderLabels(["轮次", "阶段", "摘要", "参数 / 返回预览"])
        self.trace_tree.setColumnWidth(0, 58)
        self.trace_tree.setColumnWidth(1, 90)
        self.trace_tree.setColumnWidth(2, 220)
        self.trace_tree.itemClicked.connect(self._on_trace_clicked)
        trace_sec.addWidget(self.trace_tree, 1)
        layout.addLayout(trace_sec, 1)

        # 4. 最终结论与微调样本导出栏
        ans_sec = QVBoxLayout()
        ans_sec.setSpacing(5)
        ans_head = QHBoxLayout()
        ans_head.setSpacing(6)
        ans_head.addWidget(QLabel("研判结论 / 步骤详情:"))
        ans_head.addStretch()
        self.btn_copy_ans = QPushButton("复制结论")
        self.btn_copy_ans.clicked.connect(self._on_copy_answer)
        self.btn_export_sft = QPushButton("导出微调样本 (.jsonl)")
        self.btn_export_sft.setEnabled(False)
        self.btn_export_sft.setToolTip("将本次多步工具调用轨迹追加导出为 LLaMA-Factory / Unsloth 标准训练样本")
        self.btn_export_sft.clicked.connect(self._on_export_sft)
        ans_head.addWidget(self.btn_copy_ans)
        ans_head.addWidget(self.btn_export_sft)
        ans_sec.addLayout(ans_head)

        self.answer_edit = QPlainTextEdit()
        self.answer_edit.setReadOnly(True)
        self.answer_edit.setMaximumHeight(130)
        install_flag_highlighter(self.answer_edit)
        ans_sec.addWidget(self.answer_edit)
        layout.addLayout(ans_sec)

    # ---------------- 配置读写 ----------------
    def current_config(self) -> AIConfig:
        return AIConfig(
            base_url=self.url_edit.text().strip() or DEFAULT_BASE_URL,
            api_key=self.key_edit.text().strip() or DEFAULT_API_KEY,
            model=self.model_combo.currentText().strip() or DEFAULT_MODEL,
            max_steps=self.steps_spin.value(),
        )

    def load_settings(self) -> None:
        s = QSettings("CTFusion", "CTFusion")
        self.url_edit.setText(str(s.value("ai/base_url", DEFAULT_BASE_URL) or DEFAULT_BASE_URL))
        self.key_edit.setText(str(s.value("ai/api_key", DEFAULT_API_KEY) or DEFAULT_API_KEY))
        saved_model = str(s.value("ai/model", DEFAULT_MODEL) or DEFAULT_MODEL)
        self.model_combo.setCurrentText(saved_model)
        try:
            steps = int(s.value("ai/max_steps", 6) or 6)
        except (TypeError, ValueError):
            steps = 6
        self.steps_spin.setValue(max(1, min(steps, 12)))

    def _on_save_settings(self) -> None:
        cfg = self.current_config()
        s = QSettings("CTFusion", "CTFusion")
        s.setValue("ai/base_url", cfg.normalized_base_url())
        s.setValue("ai/api_key", cfg.api_key)
        s.setValue("ai/model", cfg.model)
        s.setValue("ai/max_steps", cfg.clamped_max_steps())
        self.status_label.setText(f"配置已保存：{cfg.model}")

    # ---------------- 跨面板接收 ----------------
    def load_external_context(self, source: str, text: str) -> None:
        self.prompt_edit.setPlainText(text)
        self.status_label.setText(f"已从「{i18n.tr(source)}」载入待分析内容")

    # ---------------- 连接探测 ----------------
    def _on_probe_connection(self) -> None:
        self.btn_probe.setEnabled(False)
        self.status_label.setText("正在探测模型服务…")
        task = _ProbeTask(self.current_config())
        task.signals.finished.connect(self._on_probe_finished)
        self._active_task = task
        QThreadPool.globalInstance().start(task)

    def _on_probe_finished(self, models: object, error: str) -> None:
        self.btn_probe.setEnabled(True)
        self._active_task = None
        if error:
            self.status_label.setText("连接失败")
            self._info(error)
            return
        model_list = list(models) if isinstance(models, list) else []
        current = self.model_combo.currentText().strip()
        if model_list:
            self.model_combo.clear()
            for m in model_list:
                self.model_combo.addItem(m)
            if current in model_list:
                self.model_combo.setCurrentText(current)
            self.status_label.setText(f"连接成功，发现 {len(model_list)} 个可用模型")
        else:
            self.status_label.setText("接口已连通（服务端未返回模型列表，可手动输入模型名）")

    # ---------------- 执行 Agent 循环 ----------------
    def _set_running_ui(self, running: bool) -> None:
        self.btn_run.setEnabled(not running)
        self.btn_demo.setEnabled(not running)
        self.btn_stop.setEnabled(running)

    def _start_runner(self, runner: AgentRunner, prompt: str, label: str) -> None:
        self.trace_tree.clear()
        self.answer_edit.clear()
        self._last_session = None
        self.btn_export_sft.setEnabled(False)
        self._runner = runner
        self._set_running_ui(True)
        self.status_label.setText(label)

        task = _AgentTask(runner, prompt)
        task.signals.stepEvent.connect(self._on_agent_event)
        task.signals.finished.connect(self._on_agent_finished)
        self._active_task = task
        QThreadPool.globalInstance().start(task)

    def _on_run_real(self) -> None:
        prompt = self.prompt_edit.toPlainText().strip()
        if not prompt:
            self._info("请先粘贴待研判的密文或题目线索，或点击「内置演练（免模型自检）」体验。")
            return
        cfg = self.current_config()
        client = OpenAICompatClient(cfg)
        runner = AgentRunner(
            client=client,
            registry=self._registry,
            system_prompt=PILOT_SYSTEM_PROMPT,
            max_steps=cfg.clamped_max_steps(),
            include_thinking_in_history=cfg.enable_thinking,
        )
        self._start_runner(runner, prompt, f"正在调用 {cfg.model} 研判中…")

    def _on_run_demo(self) -> None:
        demo_prompt, inner_hex, key = build_demo_challenge()
        self.prompt_edit.setPlainText(demo_prompt)
        mock_client = DemoMockClient(inner_hex=inner_hex, key=key)
        runner = AgentRunner(
            client=mock_client,
            registry=self._registry,
            system_prompt=PILOT_SYSTEM_PROMPT,
            max_steps=self.steps_spin.value(),
        )
        self._start_runner(runner, demo_prompt, "正在执行内置演练链路…")

    def _on_stop(self) -> None:
        if self._runner is not None:
            self._runner.cancel()
            self.status_label.setText("正在停止…")

    def _on_agent_event(self, ev_obj: object) -> None:
        if not isinstance(ev_obj, AgentEvent):
            return
        if ev_obj.kind == "step":
            self.status_label.setText(ev_obj.title)
            return
        kind_labels = {
            "thinking": "思考",
            "tool_call": "调用工具",
            "tool_result": "工具返回",
            "answer": "最终结论",
        }
        preview = (ev_obj.detail or "").replace("\n", " ⏎ ")[:140]
        item = QTreeWidgetItem(
            [
                str(ev_obj.step),
                kind_labels.get(ev_obj.kind, ev_obj.kind),
                ev_obj.title,
                preview,
            ]
        )
        item.setData(0, Qt.UserRole, ev_obj.detail)
        if ev_obj.flag_found:
            item.setBackground(3, FLAG_BG)
            item.setForeground(3, FLAG_FG)
        self.trace_tree.addTopLevelItem(item)
        self.trace_tree.scrollToBottom()
        if ev_obj.kind == "answer":
            self.answer_edit.setPlainText(ev_obj.detail)

    def _on_agent_finished(self, session_obj: object, error: str) -> None:
        self._set_running_ui(False)
        self._runner = None
        self._active_task = None
        if error:
            self.status_label.setText("执行中断")
            self.answer_edit.setPlainText(error)
            return
        if isinstance(session_obj, AgentSession):
            self._last_session = session_obj
            self.btn_export_sft.setEnabled(bool(session_obj.messages))
            if session_obj.stopped_early:
                self.status_label.setText("已手动停止")
            elif session_obj.flag_found:
                self.status_label.setText(
                    f"破译成功！共执行 {session_obj.steps_used} 轮，已捕获 Flag"
                )
            else:
                self.status_label.setText(
                    f"研判完成（共 {session_obj.steps_used} 轮）"
                )
            if session_obj.final_answer and not self.answer_edit.toPlainText():
                self.answer_edit.setPlainText(session_obj.final_answer)

    def _on_trace_clicked(self, item: QTreeWidgetItem, _col: int) -> None:
        detail = item.data(0, Qt.UserRole)
        if detail:
            self.answer_edit.setPlainText(str(detail))

    def _on_copy_answer(self) -> None:
        text = self.answer_edit.toPlainText()
        if not text:
            self._info("当前没有可复制的结论。")
            return
        QGuiApplication.clipboard().setText(text)
        self.status_label.setText("已复制到剪贴板")

    def _on_export_sft(self) -> None:
        if self._last_session is None:
            return
        default_dir = str(Path.home() / "Desktop" / "ctfusion_sft_dataset.jsonl")
        target, _ = QFileDialog.getSaveFileName(
            self,
            "导出微调样本 (追加写入 JSONL)",
            default_dir,
            "JSON Lines (*.jsonl);;All Files (*)",
        )
        if not target:
            return
        line = self._last_session.to_sft_jsonl() + "\n"
        try:
            with open(target, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError as exc:
            self._info(f"导出失败：\n{exc}")
            return
        self.status_label.setText(f"已追加 1 条微调样本至 {Path(target).name}")

    def _info(self, msg: str) -> None:
        QMessageBox.information(self, "CTFusion 提示", msg)
