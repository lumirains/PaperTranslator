# PaperTranslator

常驻托盘的轻量文献翻译工具。按下快捷键框选屏幕上的论文片段，本地 OCR 识别，调用任意兼容 OpenAI 协议的大模型翻译，译文在鼠标旁弹出。

不做阅读器，不做批注，不抢你的工作流——按一下，看完，关掉。

## 特性

- **托盘常驻**：没有主窗口，启动后只在系统托盘出现。
- **框选即译**：默认 `Alt+Q` 呼出遮罩，画面冻结压暗，拖拽框选后松手即开始。
- **高分屏正确**：按显示器逐个建立坐标闭环，150% / 200% 缩放下框选范围与实际像素严格一致。
- **本地 OCR**：RapidOCR 常驻内存，模型只加载一次；装了 GPU 版 onnxruntime 自动走显卡，否则 CPU，失败自动降级并在托盘提示。
- **协议开放**：翻译走 OpenAI 协议，Gemini 兼容端点、DeepSeek、本地 Ollama、任何自建服务都只需改三个字段。
- **结果浮窗**：无边框圆角置顶，可拖拽、复制、图钉固定，未固定时点击别处自动隐藏。
- **本地存档**：每次翻译保存原文、译文、模型与原始截图，可回溯。
- **可贴回 PDF**：识别截图来源的 PDF 与页码，把中文译文渲染成图片叠回原位置，另存为 `原名_zh.pdf`，原文件不动。
- **手动便签**：结果窗一键打开页面预览，位置、大小、长宽比全部由你拖，像贴便利贴一样放到任意空白处。

## 环境要求

- Windows 10 / 11
- Python 3.10 ~ 3.12（推荐 3.12）
- 显卡非必需

## 安装

用 conda（推荐，环境隔离）：

```powershell
conda create -n translator python=3.12 -y
conda activate translator
pip install -r requirements.txt
```

或者用 venv：

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

启动：

```powershell
python run.py
```

## 配置

首次启动检测不到密钥时会自动弹出设置面板。也可以手动编辑 `%APPDATA%\PaperTranslator\config.json`（模板见 `config.example.json`）。

### 翻译服务预设

| 预设 | 接口地址 | 默认模型 | 备注 |
|---|---|---|---|
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` | 使用官方 OpenAI 兼容端点，国内需代理 |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | 国内直连，Gemini 不可用时的替代 |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | 完全离线，API Key 随便填非空值 |
| 模拟 | 无 | `mock` | 不联网，返回占位译文，用于验证界面 |

密钥也可以放环境变量，优先级低于配置文件：`GEMINI_API_KEY` / `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`。

### 代理

按以下顺序自动解析，无需每次手填：

1. 配置里的 `proxy`
2. 环境变量 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`
3. Windows 系统代理（读注册表 `Internet Settings`）

设置面板的「测试连接」会真实发一条极短请求，用来确认密钥与网络是否可用。

### 快捷键

默认 `Alt+Q`，格式如 `ctrl+shift+a`、`alt+space`。必须在设置里改，避免手改文件后拼错。

## 使用

1. 运行 `python run.py`，托盘出现图标（左键单击也可触发翻译）。
2. 在 Edge / Acrobat 里打开论文，按 `Alt+Q`。
3. 拖拽框选要翻译的段落，松开鼠标。
4. 译文浮窗出现在鼠标旁：`⧉` 复制，`⌖` 固定，`✕` 关闭，`Esc` 或点击别处隐藏。
5. 记录与截图保存在 `%APPDATA%\PaperTranslator\`，托盘菜单可直接打开。

首次框选前 OCR 需要约 1 秒预热，托盘会显示「加载中…」，加载完成后变为「CPU 就绪」或「GPU 就绪」。

## 译文贴回 PDF

前提是截图来自 PDF 阅读器，且该 PDF 在已配置的目录里。

1. 设置面板里把论文所在目录加入 `pdf.dirs`（可以加多个）。
2. 在 Edge 里打开 PDF，正常框选翻译。
3. 如果定位成功，会在 PDF 同目录生成 `原名_zh.pdf`，并弹出「已贴回 PDF」提示。

定位策略分两级：

- **文本层匹配（首选）**：用 OCR 文本在该页文字层里模糊对齐，再用字符框取精确矩形。速度快、精度高，适合绝大多数电子版论文。
- **模板匹配（兜底）**：PDF 是扫描件时，把各页渲染成缩略图与截图做多尺度匹配，命中后用高 DPI 精修坐标。较慢，且依赖页面清晰度。

写回方式是把中文排版成 300 DPI 图片，再用 reportlab 生成 overlay、pypdf 合并到目标页。这样绕开了 CJK 字体嵌入的一堆坑，跨阅读器显示完全一致；代价是译文不可选中、不可搜索。

> 原文件永远不会被修改。如果输出文件已存在会被覆盖，但源 PDF 只读。

### 手动贴便签

自动定位不一定每次都准，尤其是扫描版、截图跨栏或页面被缩放时。结果窗顶部的 `▤` 按钮可以直接把译文做成一张便签，位置由你决定：

1. 翻译完成后点 `▤`。
2. 弹出该页预览，便签框默认落在右下角；如果自动定位成功，会先摆到原文位置。
3. 拖动便签内部移动位置；拖八个控制点调整大小与长宽比；在空白处直接拖拽可以新建一个。
4. 顶部可切换页码和样式（便签 / 极简 / 覆盖原文）。
5. 「适应内容」会按当前宽度把高度收窄到刚好放下。
6. 点「贴上去」写入 `_zh.pdf`。

便签默认叠加到已有的 `_zh.pdf` 上；贴错了的话，勾选「从空白重来」重新生成，或者直接删掉 `_zh.pdf`。

## GPU 加速（可选）

CPU 识别一段 800×500 的文字约 100~250ms，对整体体验影响不大。想让 RTX 显卡出力：

```powershell
pip uninstall -y onnxruntime onnxruntime-gpu
pip install -r requirements-gpu.txt
```

`onnxruntime-gpu[cuda,cudnn]` 会通过 pip 自带 CUDA 12.8 运行时与 cuDNN 9，**不需要安装 CUDA Toolkit**，也不会与系统里已有的 CUDA 11.8 冲突。只要求 NVIDIA 驱动版本达标，可用 `nvidia-smi` 查看：

| Driver Version | 结论 |
|---|---|
| `>= 570.x` | 完美支持 |
| `527.41 ~ 569.x` | 大概率可用（minor version compatibility） |
| `< 527.41` | 需要用 `onnxruntime-gpu==1.18.1`（CUDA 11.8 构建） |

装好后重启程序，托盘状态会自动从「CPU 就绪」变成「GPU 就绪」，代码无需改动。若初始化失败会自动降级回 CPU 并提示原因。

## 自检

```powershell
# 端到端：OCR -> 定位 -> 回贴 -> Mock 翻译 -> 存档（全程不联网）
python scripts/selftest.py

# 离屏 UI 冒烟
$env:QT_QPA_PLATFORM="offscreen"; python scripts/smoke_ui.py

# 只验证 PDF 定位与回贴
python scripts/pdf_demo.py
```

自检产物在 `sample_output/`，包括裁切出的模拟截图、回贴前后的页面渲染图，可直接打开对比。

## 打包（可选）

```powershell
pip install pyinstaller
pyinstaller --noconfirm --windowed --name PaperTranslator ^
  --collect-all rapidocr ^
  --collect-binaries onnxruntime ^
  --hidden-import PySide6.QtWidgets run.py
```

`--collect-all rapidocr` 必须加，否则模型与配置 yaml 不会被带进包里，运行时会报找不到模型。产物在 `dist/PaperTranslator/`。

## 目录结构

```
run.py                  入口
app/
  main.py               编排：托盘 / 热键 / 截图 / OCR / 翻译 / 弹窗
  config.py             配置读写、服务预设、代理解析
  hotkey.py             Win32 RegisterHotKey 全局热键
  screenshot.py         分屏冻结遮罩与逐屏 DPR 裁剪
  ocr_engine.py         RapidOCR 常驻线程与行序重排
  translator.py         OpenAI 协议翻译层与错误映射
  popup.py              无边框置顶结果窗
  settings.py           设置面板
  tray.py               托盘
  pdf_locator.py        PDF 页面定位
  pdf_patch.py          译文图片渲染与回贴
  pdf_worker.py         回贴后台任务
  storage.py            历史记录与截图存档
  ui_theme.py           深色主题、QSS、图标绘制
scripts/
  selftest.py           端到端离线自检
  smoke_ui.py           离屏 UI 冒烟
  pdf_demo.py           PDF 定位与回贴演示
```

## 隐私

- 截图、原文、译文、日志全部只存在本机 `%APPDATA%\PaperTranslator\`。
- 唯一的外发数据是**识别后的文字**，发送给你配置的翻译服务。
- `config.json` 含密钥，已在 `.gitignore` 中排除；`config.example.json` 不含任何真实密钥。
- 论文 PDF 与截图目录同样被忽略，不会被误提交。

## 已知限制

- **旋转页**：`/Rotate` 为 90/270 的 PDF 页，回贴位置可能偏移，日志会给出警告。
- **扫描版 PDF**：只能走模板匹配，页面缩放或裁剪较大时可能定位失败，此时不会生成 `_zh.pdf`，可改用手动便签。
- **屏幕小字**：低于约 4pt 的渲染字号 OCR 容易出错，建议在阅读器里稍微放大再框选。
- **双栏排版**：已按列重排，但标题跨栏时可能位置略有偏移，不影响翻译语义。
- **PDF 回贴的译文不可选中**，这是图片方案的固有代价。

## 许可证

MIT，详见 [LICENSE](LICENSE)。

依赖许可均为宽松协议（PySide6 为 LGPL 动态链接，MIT 项目可用）：RapidOCR 为 Apache-2.0，onnxruntime / mss / openai / Pillow / rapidfuzz 为 MIT 系，pypdf / reportlab / pypdfium2 为 BSD 系。刻意避开了 AGPL 的 PyMuPDF 与 LGPL 的 pynput。
