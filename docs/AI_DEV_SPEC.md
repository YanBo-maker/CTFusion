# CTFusion AI 模型接入与工具调用开发规范 (v1.0)

本文档定义了 **CTFusion** 接入本地微调大语言模型（如 `Qwen3-8B`、`Qwen3.5-9B`、`Qwen4` 小尺寸系列模型）及兼容云端 API 的统一架构边界、通信协议、工具注册规范、安全红线与微调数据集对齐格式。后续将现有面板逐步改造为 AI 协同功能时，必须严格遵守本规范。

---

## 1. 核心架构原则

1. **职责分离（大脑 vs. 手脚）**
   - **确定性计算归 `core/`**：所有字节级编解码、哈希、CRC32 反查、LSB 提取、PNG 结构解析、乱码枚举、`bkcrack` 进程调用一律由 `core/` 现有纯算法模块执行，**严禁让语言模型心算编码转换或字节偏移**。
   - **推理与编排归模型（Agent）**：模型仅负责分析题目提示线索、识别异常特征、推断未知参数（如从元数据/提示词提取密钥、IV、偏移量、自定义码表）、选择并串联多个工具，以及对非标准 Flag（如拼音、LeetSpeak、无花括号明文）进行语义判读。
2. **零重型依赖（保护打包体积）**
   - `CTFusion` 客户端通过 Python 标准库（`urllib.request`、`json`）以 HTTP 协议连接模型推理端，**不在 `requirements.txt` 中引入 `torch`、`transformers` 等重型深度学习库**，确保 `PyInstaller` 打包体积与启动速度不受影响。
   - 本地模型统一由外部推理服务（`Ollama`、`llama-server`、`vLLM`、`LM Studio`）承载并暴露 OpenAI 兼容接口。

---

## 2. 模型连接与配置规范 (`AIConfig`)

所有 AI 配置统一持久化在 `QSettings("CTFusion", "CTFusion")` 的 `ai/` 命名空间下，禁止在各面板硬编码地址或密钥：

| 配置键 (`QSettings`) | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `ai/base_url` | `str` | `http://127.0.0.1:11434/v1` | OpenAI 兼容接口根路径（默认对接本地 Ollama） |
| `ai/api_key` | `str` | `ollama` | 本地服务可填任意非空占位符；云端服务填真实 Bearer Token |
| `ai/model` | `str` | `qwen3:8b` | 模型标识（微调后填入自定义模型名，如 `ctfusion-qwen4-8b`） |
| `ai/temperature` | `float` | `0.2` | 低温采样，保证工具调用 JSON 参数格式稳定 |
| `ai/max_steps` | `int` | `6` | 单次研判允许的最大工具调用轮数（硬上限 `12`，防止小模型死循环） |
| `ai/timeout_sec` | `int` | `60` | 单轮 HTTP 请求超时秒数 |
| `ai/enable_thinking` | `bool` | `True` | 是否允许并解析 `<think>...</think>` 思维链块 |

---

## 3. 模型通信与输出兼容规范

为兼容不同本地量化后端（Ollama GGUF、vLLM、llama.cpp）及 7B~9B 微调模型的输出差异，`core/ai_client.py` 必须同时处理以下格式：

1. **请求格式**：标准 `POST {base_url}/chat/completions`，携带 `messages` 数组与 `tools`（JSON Schema 列表）。
2. **思维链剥离（Thinking Extraction）**：
   - 若响应包含 `reasoning_content` 字段（DeepSeek / vLLM 风格）或正文中带有 `<think>...</think>` 标签（Qwen3 / Qwen3.5 / Qwen4 风格），客户端必须将其剥离到独立的 `AssistantTurn.thinking` 字段，**不得将 `<think>` 内容混入最终正文或工具参数解析器**。
3. **双通道工具调用解析（Dual-Channel Tool Call Parsing）**：
   - **通道 A（优先）**：解析标准 OpenAI 响应结构 `choices[0].message.tool_calls`。
   - **通道 B（本地微调模型兜底）**：当部分本地推理引擎未开启原生 `--jinja` 工具解析时，Qwen 系列模型会在正文输出如下标签：
     ```xml
     <tool_call>
     {"name": "codec_transform", "arguments": {"codec": "RC4", "action": "decode", "text": "...", "key": "ctf2026"}}
     </tool_call>
     ```
     客户端必须自动捕获 `<tool_call>...</tool_call>` 并将其归一化为标准的 `ToolCallRequest(id, name, arguments)` 对象。

---

## 4. 工具注册与返回信封规范 (`core/ai_tools.py`)

### 4.1 命名与 Schema 约定
- 工具名称一律使用小写 `snake_case`，以模块领域作为前缀：
  - `codec_*`：编解码与链式破译（如 `codec_list`、`codec_smart_chain`、`codec_transform`）
  - `mojibake_*`：乱码修复与编码转换（如 `mojibake_repair`）
  - `file_*`：文件头鉴定、结构解析、属性与字符串提取（后续扩展）
  - `image_*` / `audio_*`：隐写分析与条码扫描（后续扩展）
  - `zip_*`：伪加密检测、CRC32 反查、`bkcrack` 已知明文攻击（后续扩展）
  - `jwt_*`：JWT 解析与验签（后续扩展）
- 每个工具通过 `ToolSpec` 声明精确的 JSON Schema，参数尽量扁平化（仅使用 `string`、`integer`、`boolean`），降低 7B~9B 小模型的构造出错率。

### 4.2 统一返回信封 (`ToolResult`)
工具处理函数**严禁向 Agent 主循环抛出未捕获异常**。无论执行成功还是参数错误，统一序列化为如下 JSON 字符串写入 `role: "tool"` 消息：

```json
{
  "ok": true,
  "tool": "codec_transform",
  "summary": "RC4 解码成功，检测到 Flag 格式",
  "output": "flag{welcome_to_ctfusion_agent}",
  "flag_found": true,
  "meta": {
    "codec": "RC4",
    "action": "decode",
    "readability": 1.75
  },
  "error": ""
}
```

当参数不合法或解码失败时，返回 `ok: false` 与明确的中文错误原因（如 `"AES 密钥长度必须为 16/24/32 字节，当前为 5 字节"`），供模型在下一轮自动修正参数重试。

### 4.3 安全红线与上下文保护
1. **禁止高危副作用操作**：AI 工具集默认**只读、纯内存计算**。像 `JSFuck`（调用本机 Node.js 执行代码）、覆盖写入磁盘文件、解压高危压缩包炸弹等操作**严禁暴露给 AI 自动执行**。
2. **输出长度截断保护**：所有工具填入 `ToolResult.output` 的文本默认限制在 `4096` 字符以内（超出部分截断并附带 `truncated: true` 标记），防止大文件字符串撑爆模型上下文或拖慢本地显卡推理。

---

## 5. 微调数据集对齐规范（SFT Trajectory Schema）

为了让 `CTFusion` 既是**推理工具**又是**微调数据生成器**，`AgentRunner` 内部维护的对话轨迹（Trajectory）严格对齐 **`LLaMA-Factory` / `Unsloth` 标准 OpenAI Tool-Calling JSONL 格式**：

```json
{
  "tools": [
    {
      "type": "function",
      "function": {
        "name": "codec_transform",
        "description": "调用指定编码/密码算法执行编码或解码（支持密钥、IV、自定义字母表及算法专属参数）。",
        "parameters": { "type": "object", "properties": { "..." : "..." }, "required": ["codec", "action", "text"] }
      }
    }
  ],
  "messages": [
    { "role": "system", "content": "你是 CTFusion 内置的本地 CTF 智能研判助手..." },
    { "role": "user", "content": "题目备注写着 key=fusion，密文是 9b56... 请破译" },
    {
      "role": "assistant",
      "content": "<think>用户提供了十六进制密文与提示 key=fusion，先尝试 RC4 解密...</think>",
      "tool_calls": [
        {
          "id": "call_1",
          "type": "function",
          "function": {
            "name": "codec_transform",
            "arguments": "{\"codec\": \"RC4\", \"action\": \"decode\", \"text\": \"9b56...\", \"key\": \"fusion\", \"params\": {\"format\": \"hex\"}}"
          }
        }
      ]
    },
    {
      "role": "tool",
      "tool_call_id": "call_1",
      "name": "codec_transform",
      "content": "{\"ok\": true, \"tool\": \"codec_transform\", \"summary\": \"RC4 解码成功，命中 Flag\", \"output\": \"flag{...}\", \"flag_found\": true, \"meta\": {}, \"error\": \"\"}"
    },
    {
      "role": "assistant",
      "content": "<think>工具已成功解出标准 Flag。</think>破译成功！路径为 `RC4(key=fusion, hex)`，最终 Flag 为：`flag{...}`"
    }
  ]
}
```

在「AI 研判」界面中点击 **「导出微调样本 (.jsonl)」**（或后续通过批量合成脚本调用 `AgentSession.to_sft_record()`），即可直接追加生成用于微调 7B~9B 模型的训练样本。

---

## 6. 界面线程与跨面板联动规范

1. **后台线程隔离**：所有网络/本地推理调用必须封装在 `QRunnable` 子类中，交由 `QThreadPool.globalInstance()` 执行，并通过 `QObject` 自定义 `Signal` 回传步骤事件与最终答案，严禁在 UI 主线程直接发起同步 HTTP 请求。
2. **跨面板一键送审**：现有功能面板（如 `DecoderPanel`、`FilePanel`、`ZipPanel`）如需联动 AI，统一暴露信号：
   ```python
   aiAnalyzeRequested = Signal(str, str)  # (来源模块名, 待研判上下文文本)
   ```
   由 `MainWindow` 统一接收并自动跳转至「AI 研判」页签填充上下文。
3. **多语言兼容**：新增固定界面文案需同步在 `ui/i18n.py` 的 `_EN` 映射表中补充英文词条，确保 10 国语言切换测试（`tests/test_i18n.py`）100% 通过。

---

## 7. 首个落地试点：文本编解码与乱码联合研判

作为本规范的第一个端到端验证样板，已实现以下闭环：
- **协议与运行引擎**：`core/ai_client.py`（`AIConfig`、OpenAI 兼容客户端、`<think>` / `<tool_call>` 解析器、`AgentRunner` 多步循环、SFT 轨迹导出与免模型离线演练器）。
- **试点工具包**：`core/ai_tools.py`（首批接入 `codec_list`、`codec_smart_chain`、`codec_transform`、`mojibake_repair` 四个只读工具，自动拦截 `JSFuck` 等执行类算法）。
- **界面接入**：
  - 新增 `ui/ai_panel.py`（「AI 研判」主工作台：支持配置本地 Ollama / API、查看每一步工具调用详情、免模型内置演练测试、一键导出微调 JSONL 样本）。
  - 改造 `ui/decoder_panel.py`：顶部新增 **「AI 辅助破译」** 按钮，当常规「一键智能解码」无法解出带密钥/变种密码时，一键将密文与当前线索送入 AI 研判页签。
