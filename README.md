<p align="center">
  <img src="app/assets/icon.png" width="128" alt="PaperTranslator icon">
</p>

<h1 align="center">PaperTranslator</h1>

<p align="center">
  <strong>原文留在纸上，译文落在纸边。</strong>
</p>

---

个人自用的 Windows 桌面论文阅读器：内置 PDF 阅读，框选一段英文，OCR 识别后翻译成中文便签，便签出现在原文位置、随时能拖走。

工作流：**主界面选论文 → 阅读器打开 → 框选一段 → 便签出现在原文旁边 → 可拖走**。

> 正在按 [`docs/reader-spec.md`](docs/reader-spec.md) 重写。
> 当前进度：**P0 骨架 + P1 阅读器 + P2 框选翻译 + P3 便签交互 + P4 打磨 + P5 荧光笔**已完成。
> 剩下的是规格里的「未定项」（对照原文、导出注释、荧光笔、多标签、全文检索）。

## 现在能用什么

| 功能 | 状态 |
|---|---|
| 主界面论文列表（扫描目录 + 最近打开 + 拖入 PDF） | 可用 |
| 阅读器：平滑滚动、Ctrl+滚轮缩放（25%~400%）、适合宽度、翻页 | 可用 |
| 页面虚拟化：只渲染可见页 ±2 页，其余释放 | 可用 |
| 高倍率清晰：按屏幕物理像素 1:1 渲染（PDFium LCD 子像素文字 + 整数像素对齐贴图 + 正确 RGB 通道） | 可用 |
| 阅读位置记忆（重启回到上次位置） | 可用 |
| 框选一段 → 后台局部 200 DPI 渲染 → OCR → 翻译 → 便签落到选区下方 | 可用 |
| 多段连选合并翻译：`Shift`+框选或点「连选」连续框选多段（支持跨栏/跨页），按 `Enter` 合并一次翻译 | 可用 |
| 便签：白底、信纸式行线、中英均匀两端对齐、Markdown（粗体/斜体/代码/列表/引用）与矢量 LaTeX 公式渲染、流式输出、高度贴合内容、可拖拽跨页 | 可用 |
| 便签拖左右边缘改宽度、悬停与选中样式 | 可用 |
| 便签右键：复制译文 / 复制原文（自动去换行）/ 编辑文本 / 置于顶层·底层 / 删除 | 可用 |
| 荧光笔：工具栏 / `Q`·`W` 切换，左键自由勾画，右键整笔擦除 | 可用 |
| 摘要注入与框选识别：工具栏「摘要」可手填或点「框选识别」多段 OCR 填回，每次翻译自动带上 | 可用 |
| 撤销与导出：`Ctrl+Z` 撤销删便签/荧光笔擦画；工具栏「导出」生成 Markdown 笔记 | 可用 |
| 翻译失败生成红色便签，带「重试」按钮，原文保留可重试 | 可用 |
| 大号编辑/摘要对话框（720×520，13pt） | 可用 |
| 托盘常驻，关窗不退出 | 可用 |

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

| 方式 | 行为 |
|---|---|
| 双击 `PaperTranslator.vbs` | 完全静默，不弹窗口（推荐，可发送到桌面快捷方式） |
| 双击 `PaperTranslator.bat` | 等价，只是会闪一下黑框 |
| `start.bat` / `python run.py` | 保留命令行，能直接看日志，排错用 |

重复点启动脚本不会再开第二个进程：第二次启动会把已有主界面叫到前台。

## 使用

### 主界面

- 启动后出现论文列表：文件名、便签数、最后打开时间。
- **双击**打开阅读器；**右键**可打开、定位文件或删除（从列表移除并清除便签/荧光笔/摘要，不删原 PDF）；也可以把 PDF 拖进窗口，或点右上角「打开 PDF」。
- 列表来源 = 设置里的论文目录（递归一层）+ 最近打开过的论文。
- 关闭窗口只是收进托盘；托盘菜单「打开主界面」可以叫回来。

### 阅读器

| 操作 | 行为 |
|---|---|
| 滚轮 | 平滑滚动（带缓动） |
| Ctrl + 滚轮 | 以鼠标为中心缩放（25% ~ 400%） |
| 中键拖拽 | 平移 |
| 左键拖拽页面空白 | 框选一段，松手开始识别翻译（框选模式） |
| `Shift`+左键框选 / 点工具栏「连选」 | 进入多段连选态（可跨栏/跨页继续框），按 `Enter` 合并翻译，`Esc` 清空 |
| 左键拖拽便签 | 移动便签 |
| 左键拖拽便签左右边缘 | 改宽度，高度实时重算（出现左右控制点） |
| 右键便签 | 复制译文 / 复制原文 / 编辑文本 / 置于顶层 / 置于底层 / 删除 |
| `Q` / `W` | 切换框选翻译 / 荧光笔 |
| 荧光笔：左键拖拽 | 在页面上自由勾画（不需要对齐文本） |
| 荧光笔：右键拖拽 | 碰到的笔画整条擦除 |
| `Ctrl+0` | 适合宽度 |
| `PageUp` / `PageDown` | 上一页 / 下一页 |
| `Ctrl+Home` / `Ctrl+End` | 首页 / 末页 |
| `Ctrl+=` / `Ctrl+-` | 放大 / 缩小 |
| `Ctrl+Z` | 取消进行中动作 / 撤销最后一个暂存框 / 恢复刚删便签与荧光笔 |

工具栏可以直接输入页码、选择缩放比例、点「适合宽度」一键适配窗口宽度（自适应模式：窗口尺寸变化时自动跟随，手动缩放后自动退出，按钮呈按下态表示开启中）。

### 框选翻译

1. 在页面上拖出一个矩形（小于 12×12 像素会被忽略）。
2. 松手后高亮框保留，便签位置先出现一条「识别中…」，随后变「翻译中…」。
3. 译文便签出现在选区正下方 4pt；下方放不下会依次改到上方、右侧。
4. 便签可以拖走，松手即写盘；下次打开论文仍在原位。
5. 识别不到文字时不生成便签，页面顶部浮一条提示。
6. 翻译失败会留一张红色便签，内容保留，点便签里的「重试」重新翻译。

点工具栏右侧「摘要」填写论文 abstract（也可以点对话框里的「框选识别」，在论文上连选多栏 OCR 后核对保存），每次翻译自动注入 system prompt（存在 `<论文>/meta.json`）。
翻译失败后重试会重新读取摘要，改完不用重启程序。
点工具栏右侧「导出」可将当前论文摘要与全部便签导出为 Markdown 文件。

### 荧光笔

1. 点工具栏「荧光笔」或按 `W` 进入，按 `Q` 回到框选翻译。
2. 左键按住直接画，不用对齐文字；画得接近水平时松手会自动拉直成横线，明显斜线保持原样。笔画按页面坐标保存，缩放/重开不会错位。
3. 右键按住划过笔画，**整条**删除（不是擦像素），拖动可以连续擦。
4. 每笔画完立即写盘，不用手动保存；`Ctrl+Z` 取消当前这一笔。

颜色和粗细在 `config.json` 的 `ui.highlight_color` / `ui.highlight_width` 改，改完重启生效。

## 数据位置

便签与元数据跟着论文走，放在 PDF 同目录的同名文件夹里：

```
D:/Papers/clip.pdf
D:/Papers/clip/
├── meta.json          abstract、最后阅读页码与滚动位置
├── notes.json         便签（rect 用 PDF 坐标，pt）
├── highlights.json    荧光笔笔画（页面局部坐标，pt）
└── images/            便签快照
```

论文所在目录不可写时，便签回退到数据目录下的 `notes\<pdf_hash>\`。

应用自己的配置、日志、缓存都在程序目录的 `data\` 里（`config.json`、`logs\`、`cache\`），
整个 `PaperTranslator` 文件夹可以直接拷走；程序目录不可写时自动回退到
`%APPDATA%\PaperTranslator\`。

## 配置

首次启动检测不到密钥会弹出设置面板。也可以手改程序目录下的 `data\config.json`，模板见 `config.example.json`。

### 翻译服务预设

| 预设 | 接口地址 | 默认模型 | 备注 |
|---|---|---|---|
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-3.5-flash-lite` | 国内需代理；`gemini-2.5-flash` 对该端点已 404 |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | 国内可直连 |
| 本地 Ollama | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | 完全离线，API Key 可以留空 |
| 本地 LM Studio | `http://127.0.0.1:1234/v1` | 手动填加载的模型 | 先在 LM Studio 打开 Local Server；API Key 可以留空 |
| 模拟 | 无 | `mock` | 不联网，用于验证界面流程 |

本机地址（`127.0.0.1` / `localhost`）会自动跳过系统代理，不会被 Clash 之类的 HTTP 代理劫走；
远程服务仍按「配置 → 环境变量 → 系统代理」的顺序解析。

密钥也可以放环境变量（优先级低于配置文件）：`GEMINI_API_KEY` / `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`。

### 翻译提示词

在 **`app/config.py`** 里：

- `PROMPT_INTRO`：开头一句“你是一个学术论文翻译助手。”
- `PROMPT_TASK`：修复断行、结合摘要意译、保留术语的要求
- `build_system_prompt(abstract)`：把 `【论文摘要】` 段插到两者之间

支持在 `config.json` 的 `llm.system_prompt` 里自定义翻译提示词：若包含 `{abstract}` 占位符，会自动替换为论文摘要；否则有摘要时自动追加到提示词末尾。

### 代理

按顺序自动解析，无需每次手填：

1. 配置里的 `proxy`
2. 环境变量 `HTTPS_PROXY` / `HTTP_PROXY` / `ALL_PROXY`
3. Windows 系统代理（读注册表 `Internet Settings`）

### 便签外观

`config.json` 的 `ui` 段，改完重启生效：

| 字段 | 默认 | 说明 |
|---|---|---|
| `note_font_size` | `8` | 字号，单位是**页面 pt**（和论文正文同一个坐标系） |
| `note_line_height` | `1.8` | 行高倍数，给行线留空间 |
| `note_rule_gap` | `3` | 灰线离文字底部的距离（pt） |
| `note_rule_color` | `#DCDCDC` | 行线颜色 |
| `highlight_width` | `12` | 荧光笔笔画粗细（**页面 pt**） |
| `highlight_color` | `#F2C94C` | 荧光笔颜色（约 42% 不透明） |

## 自检

```powershell
# 122 项：渲染与 LCD 1:1 像素对齐、RGB 通道、持久句柄异步选区渲染、虚拟化、缩放、滚动缓动、
# 便签字号/行线/高度/落点/改宽度、摘要注入与自定义提示词、多段连选合并翻译与并发选区隔离、
# 摘要框选 OCR、失败便签与重试、Ctrl+Z 撤销便签/荧光笔、导出 Markdown、
# 原子写盘与只读目录回退、代理隔离、主界面异步刷新
# 离线运行，自建临时 PDF，使用临时数据目录，不会碰真实配置
$env:QT_QPA_PLATFORM="offscreen"; python scripts/reader_smoke.py
```

## GPU 加速 OCR

CPU 版和 GPU 版 `onnxruntime` 不能共存，按顺序执行：

```powershell
pip uninstall -y onnxruntime
pip install -r requirements-gpu.txt
```

pip 安装的 `nvidia-*` wheel 把 cuBLAS / cuDNN 的 DLL 放在
`site-packages/nvidia/*/bin`，不在 PATH 里；程序启动时会自动把这些目录加入 DLL 搜索路径，
不需要手动配环境变量。

装完重启，日志里的 OCR 状态会从「CPU 就绪（未检测到 CUDA）」变成「GPU 就绪」。
实测 RTX 3090（驱动 617.42）：框选区域 OCR 从约 2.7s（含模型首跑）降到约 250ms，
CUDA 初始化失败会自动降级 CPU 并提示原因。

## 目录结构

```
.
├── run.py                  入口
├── PaperTranslator.vbs     静默启动器（双击即用，不弹命令行）
├── PaperTranslator.bat     同上，会闪一下黑框
├── start.bat               命令行启动（带日志，调试用）
├── app/
│   ├── main.py             编排：托盘 + 主界面 + 阅读器窗口
│   ├── single_instance.py  单实例：重复启动时叫出已有窗口
│   ├── home.py             主界面：论文列表、拖放、右键菜单
│   ├── library.py          论文目录扫描与时间描述
│   ├── notes.py            sidecar：meta.json / notes.json / images
│   ├── highlights.py       荧光笔 sidecar：highlights.json
│   ├── config.py           配置、provider 预设、提示词、代理解析
│   ├── settings.py         设置面板
│   ├── tray.py             托盘
│   ├── reader/
│   │   ├── window.py       阅读器窗口：工具栏、翻页、框选到便签的编排
│   │   ├── view.py         QGraphicsView：缓动滚动、缩放、虚拟化、框选
│   │   ├── page_item.py    页面项、1:1 像素对齐贴图、坐标换算
│   │   ├── renderer.py     PDF 持久句柄后台渲染线程（LCD 整页 + 异步选区）
│   │   ├── selection.py    选区数据与高亮框
│   │   ├── highlight_item.py 页面荧光笔图层：自由笔画、整笔擦除
│   │   ├── note_item.py    便签项：行线、自动高度、拖拽/改宽度、右键菜单、置顶置底
│   │   ├── note_layout.py  便签中英混排均匀两端对齐布局引擎
│   │   ├── math_render.py  纯 Qt 矢量 LaTeX 公式解析与绘制（Cambria Math）
│   │   └── editor.py       大号多行编辑对话框（便签 / 摘要）
│   ├── ocr_engine.py       RapidOCR 常驻线程、文本拼接与去换行
│   ├── translator.py       OpenAI 协议翻译（摘要注入）
│   ├── ui_theme.py         亮色主题（晨纸）、QSS、图标
│   └── logging_setup.py    日志与全局异常
└── scripts/
    └── reader_smoke.py     阅读器与框选翻译的离屏冒烟
```

> 首次运行会在程序目录生成 `data/`（`config.json`、`logs/`、`cache/`），已列入 `.gitignore`，不进版本库。

## 已知限制

- 页面按位图渲染。放大时按屏幕像素 1:1 重渲染（300% 就是 3 倍位图），
  但渲染倍率上限 6 倍；同时为控内存，2.5 倍以上只保留可见页、不预取邻页，
  快速滚动时会先看到占位白纸再出图。
- 单文档窗口：多篇论文请开多个窗口（多标签后加）。
- 便签的 `images/` 快照还没生成，目前只用文本渲染。
- 便签没有做视口裁剪以外的批处理，单页上百条时可能开始掉帧。
- 单个框选矩形只在单页内有效，跨栏或跨页请使用多段连选（`Shift`+框选或工具栏「连选」）。
- 荧光笔笔画只画在 PDF 页面上，便签内部不支持（便签高度随内容和宽度重排，自由笔画锚不住文字）。

## 许可证

MIT，详见 [LICENSE](LICENSE)。
