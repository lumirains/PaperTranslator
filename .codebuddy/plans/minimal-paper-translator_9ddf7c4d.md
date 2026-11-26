---
name: minimal-paper-translator
overview: 在 d:\Projects\Translator 从零构建一个 Windows 桌面端轻量文献翻译工具：托盘常驻 + Alt+Q 框选截图 + 本地 RapidOCR 识别 + 可切换的 OpenAI 兼容 LLM 翻译 + 置顶结果浮窗，翻译结果本地留存，并支持把中文译文以图片形式贴回原 PDF。今晚离线完成尽可能多的功能并产出可自检的结果。
design:
  styleKeywords:
    - 深色玻璃拟态
    - Windows 11 原生
    - 克制的微动效
    - 低打扰
    - 高对比排版
  fontSystem:
    fontFamily: Microsoft YaHei UI
    heading:
      size: 15px
      weight: 600
    subheading:
      size: 12px
      weight: 500
    body:
      size: 13px
      weight: 400
  colorSystem:
    primary:
      - "#5B8CFF"
      - "#7BA3FF"
    background:
      - "#1B1D22"
      - "#24272E"
      - "#2E3340"
      - "#0A0C10"
    text:
      - "#E8EAF0"
      - "#9AA0AB"
      - "#FFFFFF"
    functional:
      - "#3DDC97"
      - "#FF6B6B"
      - "#F2C14E"
      - "#3A3F4A"
todos:
  - id: env-setup
    content: 创建 conda 环境 translator（Python 3.12）并安装 CPU 依赖，验证关键库导入
    status: completed
  - id: core-skeleton
    content: 编写配置、存档、日志与异常骨架，实现托盘常驻与原生全局热键
    status: completed
    dependencies:
      - env-setup
  - id: selection-overlay
    content: 实现分屏冻结画面遮罩与逐屏 DPR 精确裁剪
    status: completed
    dependencies:
      - core-skeleton
  - id: ocr-engine
    content: 封装 RapidOCR：后台预热、CPU/GPU 探测、降级提示与行序重排
    status: completed
    dependencies:
      - core-skeleton
  - id: llm-provider
    content: 实现 OpenAI 兼容翻译层，内置 Gemini、DeepSeek、Ollama、Mock 预设与中文错误映射
    status: completed
    dependencies:
      - env-setup
  - id: result-ui
    content: 实现无边框置顶结果窗与设置面板，支持复制、图钉、失焦隐藏
    status: completed
    dependencies:
      - selection-overlay
      - ocr-engine
      - llm-provider
  - id: pdf-patch
    content: 用 [skill:pdf] 实现 PDF 文本定位、旋转处理与译文图片叠加写回
    status: completed
    dependencies:
      - llm-provider
  - id: selftest-docs
    content: 编写离线自检脚本与交付文档，用 CLIP 论文生成样例产物
    status: completed
    dependencies:
      - result-ui
      - pdf-patch
---

## 产品概述

一个 Windows 桌面端的轻量文献翻译工具。程序常驻系统托盘，没有主界面；用全局快捷键在屏幕上框选一段外文论文内容，自动完成文字识别与中文翻译，并在鼠标附近弹出一个极简的置顶小窗展示译文。译文与原始截图会保存在本地；在识别到来源 PDF 时，还可以把中文译文以图片形式贴回 PDF，生成一份中文批注版副本。

## 核心功能

- **托盘常驻**：启动后不出现主窗口，仅在托盘显示图标。右键菜单包含「框选翻译（显示当前快捷键）」「设置」「OCR 引擎状态」「打开记录目录」「退出」。
- **快捷键框选**：默认 `Alt+Q` 呼出全屏遮罩，画面冻结变暗；左键拖拽出选区，松开即完成并自动退出；`Esc` 或右键取消；位移过小视为误触。多显示器、不同缩放比例下，框选范围与实际截图区域必须完全一致。
- **本地 OCR**：启动时在后台预加载识别模型，避免首次截图等待。优先使用 GPU，失败自动降级为 CPU，并在托盘显示当前引擎状态。识别结果按阅读顺序重排后交给翻译。
- **翻译**：非流式请求，等待期间显示加载态与取消按钮。翻译服务可切换，支持任何兼容 OpenAI 协议的服务（Gemini 兼容端点、DeepSeek、本地 Ollama 等），无需改代码，只需改配置；在没有网络或密钥的情况下也能用内置模拟模式跑通全流程。
- **结果窗**：无边框、圆角、默认置顶、带阴影。可拖拽移动，提供「复制译文」「图钉固定」「关闭」三个按钮。未固定时按 `Esc` 或点击窗口外部自动隐藏，再次触发时立刻复用。
- **本地存档**：每次翻译自动保存原文、译文、模型名、时间与截图原图，形成可追溯的记录；支持一键打开记录目录。
- **PDF 回贴**：自动识别截图来源的 PDF 与页码，把中文译文渲染成图片叠加到原文位置，另存为 `原名_zh.pdf`，绝不修改原文件；定位失败时提供缩略图手动选页。
- **设置面板**：配置翻译服务预设、接口地址、密钥、模型名、快捷键、代理，并提供连接测试与首次使用引导。

## 视觉与交互

深色玻璃质感，接近 Windows 11 原生的克制风格。遮罩层压暗且保留底图细节，选区边框为细亮蓝色并浮出尺寸角标。结果窗为半透明深色卡片，12px 圆角与柔和投影，译文用高对比正文排版，标题与按钮层级分明。所有动效克制、无弹跳，强调「一下就好」的低打扰手感。


## 技术栈

| 层 | 选型 | 理由 |
|---|---|---|
| 语言 | Python 3.12（conda 新环境 `translator`） | RapidOCR / onnxruntime / pypdfium2 在 cp312 均有官方 wheel；3.14 无稳定轮子 |
| GUI | PySide6（LGPL-3.0，动态链接） | 托盘、无边框置顶窗、全屏遮罩一站式；MIT 项目可用 |
| 截屏 | mss（MIT） | 按物理像素抓屏，支持逐显示器 |
| 全局热键 | Win32 `RegisterHotKey` + `QAbstractNativeEventFilter`（ctypes，零依赖） | 回调经 WM_HOTKEY 进入主线程，天然线程安全，不受输入法影响，规避 pynput 的 LGPL |
| OCR | rapidocr 3.x（Apache-2.0）+ onnxruntime（MIT） | 注意包名已由 `rapidocr-onnxruntime` 变更为 `rapidocr` |
| 翻译 | openai（MIT）+ 自定义 base_url | 一套代码通吃 Gemini 兼容端点 / DeepSeek / Ollama |
| PDF 定位 | pypdfium2（Apache-2.0/BSD）+ rapidfuzz（MIT） | 文本层模糊定位为主，模板匹配兜底 |
| PDF 写回 | Pillow（MIT-CMU）+ reportlab（BSD）+ pypdf（BSD） | 图片叠加，绕开 CJK 字体嵌入 |
| 禁用 | PyMuPDF（AGPL）、pynput（LGPL） | 许可证污染 |

## 实现策略

**1. 环境隔离**
`D:\Tools\Anaconda\Scripts\conda.exe create -n translator python=3.12 -y`，之后所有依赖走 pip（conda 的 PySide6 偏旧）。今晚装 CPU 版 `onnxruntime`（约 15MB，安装快、无 2GB CUDA 依赖）；代码通过 provider 探测自动识别 GPU，用户日后装 `onnxruntime-gpu[cuda,cudnn]` 即自动生效，无需改码。他的驱动 617.42 / CUDA UMD 13.4 完全支持该路线。

**2. 截图链路：按屏独立闭环（核心正确性）**
混合 DPI 下 Qt 逻辑坐标与 mss 物理像素不是全局线性关系，禁止整体换算。做法：
- `EnumDisplayMonitors` + `GetMonitorInfoW` 取每屏物理 rect 与 `\\.\DISPLAY1` 设备名，与 `QScreen.name()` 建立映射；
- 触发瞬间先 `GetForegroundWindow` + `GetWindowTextW` 记录来源窗口（关键：必须在遮罩抢焦点之前）；
- 每屏一个全屏遮罩窗口，几何用 `screen.geometry()`（逻辑坐标）；进入时用 mss 按物理 rect 逐屏抓图作「冻结背景」，缩放到逻辑尺寸绘制；
- 用户拖拽得到该屏窗口内逻辑 rect，乘该屏 `devicePixelRatio()` 得物理区域，直接从已抓好的 ndarray 切片。
- `setHighDpiScaleFactorRoundingPolicy(PassThrough)` 保证 125%/150% 精确表达；位移 < 4px 视为取消。

**3. OCR 线程模型**
单例 worker 线程常驻模型（模型加载耗时不可在每次截图重建），任务经队列串行执行，结果用 Signal 回主线程。构造时传 `use_cuda = "CUDAExecutionProvider" in ort.get_available_providers()`，`Global.use_cls=False` 省 20~40ms。识别框按 y 中心分组、组内按 x 排序，解决双栏串行。抽象 `OCRBackend` 协议，预留给 Pix2Text。

**4. 翻译层：统一 OpenAI 协议**
`LLMProvider` 抽象出 `translate(text) -> str`，实现 `OpenAICompatProvider`（base_url + key + model，超时 90s，重试 2 次指数退避）与 `MockProvider`（离线确定性返回，带 200ms 模拟延迟）。预设表：Gemini 兼容端点 `https://generativelanguage.googleapis.com/v1beta/openai/`、DeepSeek `https://api.deepseek.com/v1`、Ollama `http://127.0.0.1:11434/v1`。代理三级回退：config → 环境变量 → 注册表 `ProxyServer`。错误映射为中文：401 密钥无效、429 配额、连接失败、超时。**今晚不发起任何 Google 域名请求**，连接测试按钮只实现不触发。

**5. PDF 回贴：文本层优先、模板匹配兜底**
- 定位：从窗口标题正则提取 `*.pdf` 文件名，在配置的论文目录查找（找不到则弹文件选择）。用 pypdfium2 提取全页文本，与 OCR 文本做 `rapidfuzz.partial_ratio_alignment` 选页并拿到字符区间，用 `get_charbox` 求并集得到页面精确矩形。扫描版无文本层时，用 40 DPI 缩略图 + `cv2.matchTemplate`（TM_CCORR_NORMED）多尺度定位，再 150 DPI 精修。
- 坐标系：pypdfium2 的 charbox 与 reportlab 同为左下原点，天然对齐；若自检发现某版本为左上原点，只在一处做 y 翻转。
- 旋转：先用 pypdf `page.transfer_rotation_to_content()` 把 /Rotate 物理化到内容流，页面尺寸随之交换，再做叠加，避免 90/270 度错位。
- 渲染：Pillow 读 `C:\Windows\Fonts\msyh.ttc`（index 0），按 bbox 宽度逐字测量换行，300 DPI（1pt = 4.1667px）出 RGBA PNG；字号自适应，最小 6pt，避免溢出压字。
- 写回：reportlab 建等尺寸 overlay 页 → `drawImage` 到目标矩形 → pypdf `merge_page` → 写入 `原名_zh.pdf`。缓存按 PDF 路径哈希 + mtime 失效。
- 定位失败降级为缩略图网格手选页码。

**6. 存档与安全**
根目录 `%APPDATA%\PaperTranslator\`：`config.json`、`history.jsonl`（追加写，含 `pdf{path,page,rect,mode}` 预留字段）、`shots/*.png`、`logs/app.log`（2MB×3 滚动）。首次运行无配置时自动弹设置。全局 `excepthook` 写日志并托盘气泡提示，保证无人值守时不静默崩溃。`.gitignore` 排除 config.json、shots、logs、缓存与虚拟环境。

## 性能与边界

| 操作 | 预期 | 说明 |
|---|---|---|
| 遮罩呼出 | < 120ms | 两屏 1080p 抓图约 30~60ms |
| OCR | 100~250ms（CPU） | 模型常驻，仅推理 |
| 文本层定位 | 50~150ms / 48 页 | 全页文本一次提取并缓存 |
| 模板匹配兜底 | 1~3s | 40 DPI 缩略图 + 5 档尺度，命中后单页精修 |
| 图片渲染与合并 | < 200ms | 单段落级别 |

热路径规避：不做每帧重抓屏、不做逐页重建引擎、不做全分辨率多尺度匹配。模板匹配失败即降级，不重试轰炸。

## 架构

```mermaid
graph TD
    A["run.py / app.main<br/>QApplication"] --> B["tray<br/>托盘与菜单"]
    A --> C["hotkey<br/>RegisterHotKey"]
    A --> D["ocr_engine<br/>常驻 worker 线程"]
    C -->|Signal| E["screenshot<br/>分屏遮罩"]
    E -->|裁剪 ndarray| D
    D -->|Signal 文本| F["translator<br/>LLMProvider"]
    F -->|完成| G["popup<br/>结果窗"]
    G --> H["storage<br/>history + shots"]
    G --> I["pdf_locator + pdf_patch"]
    B --> J["settings"]
    J --> K["config"]
    K -.热更新.-> C
    K -.热更新.-> F
```

## 目录结构

```
d:/Projects/Translator/
├── run.py                        # [NEW] 入口，创建 QApplication 并启动 AppController
├── app/
│   ├── __init__.py               # [NEW] 版本号
│   ├── main.py                   # [NEW] 应用编排：托盘/热键/OCR 预热/流程串联与信号连线
│   ├── config.py                 # [NEW] 配置读写、默认值、provider 预设表、热更新通知
│   ├── storage.py                # [NEW] AppData 路径、history.jsonl 追加、截图与日志落盘
│   ├── logging_setup.py          # [NEW] 滚动日志与全局 excepthook
│   ├── ui_theme.py               # [NEW] 调色板、QSS、圆角阴影、字体常量
│   ├── tray.py                   # [NEW] QSystemTrayIcon、内存绘制图标、菜单与状态文案
│   ├── hotkey.py                 # [NEW] RegisterHotKey + nativeEventFilter，支持热更新
│   ├── screenshot.py             # [NEW] 显示器枚举、分屏遮罩、冻结背景、DPR 精确裁剪
│   ├── ocr_engine.py             # [NEW] OCRBackend 协议、RapidOCR 实现、预热线程、行序重排
│   ├── translator.py             # [NEW] LLMProvider 抽象、OpenAI 兼容实现、Mock、错误映射
│   ├── popup.py                  # [NEW] 无边框置顶结果窗、加载态、复制/图钉/关闭、失焦隐藏
│   ├── settings.py               # [NEW] 设置对话框：预设、URL、Key、模型、快捷键、代理
│   ├── pdf_locator.py            # [NEW] 标题解析、目录查找、文本层与模板匹配定位
│   └── pdf_patch.py              # [NEW] Pillow 中文排版、reportlab overlay、pypdf 合并、旋转处理
├── scripts/
│   └── selftest.py               # [NEW] 离线端到端自检，产出样例与报告
├── docs/
│   └── minimal_ocr_llm_translator_spec.md  # [MOVE] 原需求文档归档
├── config.example.json           # [NEW] 配置模板（不含真实密钥）
├── requirements.txt              # [NEW] CPU 依赖
├── requirements-gpu.txt          # [NEW] GPU 依赖与升级说明
├── PROGRESS.md                   # [NEW] 当晚完成度、已验证项、待用户验证项
├── README.md                     # [NEW] 安装、代理、GPU、打包、隐私
├── LICENSE                       # [NEW] MIT
└── .gitignore                    # [NEW] 密钥、截图、日志、缓存、环境
```

## 关键接口

```python
class LLMProvider(Protocol):
    name: str
    def translate(self, text: str) -> str: ...

class OCRBackend(Protocol):
    status: str                      # loading / gpu / cpu / error
    def recognize(self, image_bgr: np.ndarray) -> list[OcrLine]: ...

@dataclass
class PatchRequest:
    pdf_path: str
    page_index: int                  # 0-based
    rect: tuple[float, float, float, float]   # PDF 点坐标，左下原点
    text: str
    mode: str = "cover"              # cover / beside
```

## 执行注意

- 今晚全流程只用 Mock provider 验证；开发、自检、日志中不得出现对 `generativelanguage.googleapis.com` 的请求。
- RapidOCR 首次运行需从魔搭下载模型；若网络失败，日志与托盘必须给出中文指引（含手动放置路径），自检脚本自动跳过 OCR 阶段并标记 `SKIPPED`，不得中断其余验证。
- pip 若超时，回退清华镜像 `-i https://pypi.tuna.tsinghua.edu.cn/simple`。
- 无人值守：所有后台线程捕获异常并 Signal 回报，主线程 excepthook 兜底；每阶段结束写 PROGRESS.md，便于次日接手。
- 冒烟顺序：托盘图标出现 → Alt+Q 遮罩 → 框选出图 → Mock 译文 → 落盘 → 对 CLIP 论文定位并生成 `_zh.pdf`。


## 设计风格
深色玻璃拟态 + Windows 11 原生质感，克制、低打扰。不使用全屏主界面，所有视觉集中在两个瞬间：框选遮罩与结果卡片。

## 遮罩层
全屏冻结画面压暗（黑色 68% 透明度），未选区保持原亮度，形成强聚焦。选区外描 1px `#5B8CFF` 亮边 + 外侧 1px 暗边保证任何背景下可见；左上角浮出尺寸角标（等宽数字，12px，圆角 4px，深底白字），实时显示物理像素尺寸。光标为十字准星。

## 结果窗
宽 460px、高度随内容自适应（最大 620px），圆角 12px，背景 `#1B1D22` 95% 不透明 + 1px `#3A3F4A` 描边，柔和外投影。顶部 28px 为拖拽区，左侧显示模型名小字，右侧依次为图钉、复制、关闭三个 24×24 幽灵按钮，hover 时底色 `#2E3340`。正文左对齐、行高 1.55，首段无缩进，段落间距 8px。加载态为三点律动 + 「翻译中」+ 取消按钮，不使用进度条。底部留 8px 呼吸空间。

## 设置面板
420×560 的固定尺寸对话框，深色卡片风格。表单采用顶部标签 + 下方输入框的纵向结构，输入框高 34px、圆角 8px、聚焦时描边变 `#5B8CFF`。翻译服务为下拉预设，选择后自动填充接口地址与模型名，仍可手改。底部右侧主按钮「保存」为 `#5B8CFF` 实心，左侧「测试连接」为幽灵样式。密钥输入框默认掩码，右侧提供眼睛图标切换。

## 交互细节
所有 hover 过渡 120ms ease-out；窗口出现用 160ms 淡入 + 8px 上浮；隐藏不做动画以免拖沓。图钉激活时按钮填充为强调色并保持窗口常驻。错误提示以内联红色文本出现在按钮上方，不使用弹窗二次打断。

## Agent Extensions

### Skill
- **pdf**
  - Purpose: 实现并校验 PDF 叠加写回链路，包括页面渲染、文本坐标获取、overlay 合并、旋转页处理与产物结构验证
  - Expected outcome: 生成可正常打开的 `原名_zh.pdf`，页数与原文件一致，译文图片落在正确位置，旋转页不错位，并提供渲染截图供人工检查
