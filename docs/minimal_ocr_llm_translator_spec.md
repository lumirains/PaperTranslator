# 极简桌面端论文 OCR + LLM 翻译器开发需求文档

## 1. 项目概述
开发一款极简、轻量的桌面端文献翻译工具（主平台 Windows），专注于**快捷键框选截图 -> 本地 GPU OCR -> Google AI Studio 大模型流式翻译 -> 独立置顶小窗展示**。软件平时仅在系统托盘常驻，不设复杂主界面，不实现文献阅读器与批注功能。

---

## 2. 核心交互与功能需求

### 2.1 系统托盘常驻
* 启动后无主窗口，仅在系统托盘显示图标。
* 托盘右键菜单包含：
  * **触发框选翻译**（附带当前快捷键提示）
  * **设置**（打开极简配置面板：配置 `GEMINI_API_KEY`、选择模型、编辑 System Prompt、修改快捷键、配置 HTTP 代理）
  * **OCR 引擎状态提示**（显示当前使用 GPU / CPU）
  * **退出**

### 2.2 快捷键框选截图
* 支持全局快捷键（默认如 `Alt+Q`，可在设置中修改）呼出全屏半透明截图遮罩。
* **交互手感**：按下快捷键进入遮罩 -> 鼠标左键按下拖拽框选区域 -> 松开左键瞬间完成截图并自动退出遮罩。
* 按 `Esc` 或鼠标右键可随时取消本次框选。
* **高分屏适配（关键）**：必须正确处理 Windows 多显示器与 DPI 缩放（物理像素 vs 逻辑像素），确保框选坐标与实际截图区域完全一致。

### 2.3 本地 GPU OCR（适配 RTX 3090 24GB）
* 在应用启动时于后台线程**异步预加载 OCR 模型**，避免首次截图等待。
* **默认引擎**：`RapidOCR`（`rapidocr-onnxruntime` + `onnxruntime-gpu`），利用 GPU 加速实现低延迟识别；若 GPU 初始化失败，自动优雅降级为 CPU 推理并在托盘提示。
* **可扩展接口**：OCR 模块需封装为独立类/接口，预留后续切换为 `Pix2Text`（公式转 LaTeX）的扩展能力。
* 识别出的多行文本直接按换行拼接交由大模型处理，无需在本地编写复杂的粘连/断行正则清洗逻辑。

### 2.4 LLM 流式翻译（Google AI Studio API）
* 使用官方 Python SDK `google-genai` 调用 Gemini API（默认推荐 `gemini-2.5-flash` 等低延迟模型）。
* 支持读取本地 `config.json` 或环境变量中的 `GEMINI_API_KEY`，以及可选的代理设置（`HTTP_PROXY` / `HTTPS_PROXY`）。
* **默认 System Prompt**（用户可在设置中自定义修改）：
  > 你是一个学术论文翻译助手。用户会输入一段通过 OCR 识别的英文论文片段（可能包含断行错误、单词粘连或轻微识别错字）。请你先在内部自动修复断行与拼写粘连，再结合学术语境给出通顺、准确的中文意译，保留关键英文专业术语或缩写（必要时在括号内附注英文原词）。直接输出译文，不要输出多余的寒暄或解释。
* 必须启用**流式输出（Streaming）**，降低等待感。

### 2.5 极简独立结果弹窗
* 无边框、圆角、默认置顶（`Always on Top`）的轻量悬浮窗，出现在鼠标附近或屏幕合适位置（防止超出屏幕边界）。
* 实时流式渲染译文（支持基础 Markdown / 纯文本清晰排版）。
* 弹窗交互：
  * 支持鼠标拖拽窗口位置。
  * 提供极简操作按钮：**复制译文**、**图钉（固定/取消失焦自动隐藏）**、**关闭**。
  * 未固定状态下，按 `Esc` 或点击窗口外部自动隐藏（不销毁实例以便下次秒开）。

---

## 3. 技术栈与项目结构建议

### 3.1 技术栈
* **语言**：Python 3.10+
* **GUI 与托盘**：`PySide6`（统一负责 `QSystemTrayIcon`、全屏框选遮罩、无边框置顶弹窗及配置窗口）
* **截屏**：`mss`
* **全局快捷键**：`pynput`（或 `keyboard`，注意通过 Qt 信号槽跨线程安全触发 UI，禁止在非主线程直接操作 Qt 组件）
* **本地 GPU OCR**：`rapidocr-onnxruntime`、`onnxruntime-gpu`（以及 `Pillow` / `numpy`）
* **大模型 SDK**：`google-genai`

### 3.2 建议目录结构
```text
minimal-paper-translator/
├── main.py              # 程序入口：初始化 Qt 应用、托盘与后台 OCR 预加载
├── config.py            # 配置文件读写（config.json）、默认 Prompt 与代理管理
├── hotkey.py            # 全局快捷键监听（线程安全发送 Qt 信号）
├── screenshot.py        # 全屏半透明框选遮罩与高分屏 DPI 截图（mss）
├── ocr_engine.py        # 本地 GPU OCR 封装（RapidOCR + GPU/CPU 自动回退）
├── translator.py        # Google AI Studio (google-genai) 流式翻译封装
├── popup.py             # 极简无边框置顶结果弹窗与设置对话框
├── requirements.txt     # 依赖清单
├── .gitignore           # 忽略 config.json、__pycache__、虚拟环境等
└── README.md            # 安装、GPU 环境配置与使用说明
```

---

## 4. 给执行 Agent 的实现要求
1. **线程安全**：OCR 推理与 LLM 流式请求必须放在 `QThread` / `QRunnable` 后台线程执行，通过 Qt Signal 将流式文本块实时传回主线程更新弹窗，确保界面全程不卡顿。
2. **异常处理**：API Key 未配置、网络超时、API 配额报错或截图取消时，弹窗或托盘需给出清晰的中文提示，严禁程序静默崩溃或闪退。
3. **配置安全**：`config.json` 中包含用户的 `GEMINI_API_KEY`，务必在 `.gitignore` 中忽略，并提供 `config.example.json` 作为模板。
4. **交付验证**：完成代码后，确保 `requirements.txt` 完整、提供清晰的启动命令与打包（如 PyInstaller）可选说明，并逐项核对高分屏框选、托盘常驻、GPU OCR 与流式弹窗逻辑。
