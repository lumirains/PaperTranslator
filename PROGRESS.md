# 开发进度

> 记录时间：2026-11-26 夜
> 环境：`D:\Tools\Anaconda\envs\translator`（Python 3.12.16）
> 约束：今晚全程未访问任何 Gemini / Google 域名，所有翻译验证均使用 Mock 通道。

## 一、完成度

| 模块 | 状态 | 说明 |
|---|---|---|
| 独立环境 | 完成 | `translator` 环境，未触碰原有 5 个环境 |
| 托盘常驻 | 完成 | 无主窗口，内存绘制图标，菜单含触发/设置/OCR 状态/记录目录/退出 |
| 全局热键 | 完成 | Win32 `RegisterHotKey`，零第三方依赖，改键即时生效 |
| 分屏框选 | 完成 | 冻结画面遮罩、逐屏 DPR 裁剪、尺寸角标、Esc/右键取消 |
| 本地 OCR | 完成 | RapidOCR 常驻线程、预热、CPU/GPU 探测、双栏行序重排、小图放大预处理 |
| 翻译层 | 完成 | OpenAI 协议，Gemini/DeepSeek/Ollama/Mock 预设，超时与重试，错误中文化 |
| 结果浮窗 | 完成 | 无边框圆角置顶、拖拽、复制、图钉、失焦隐藏、加载态/错误态 |
| 设置面板 | 完成 | 服务预设、URL、Key、模型、快捷键、代理、论文目录、测试连接 |
| 本地存档 | 完成 | `history.jsonl` + `shots/*.png`，追加写，失败不阻断 |
| PDF 定位 | 完成 | 文本层模糊匹配为主，模板匹配兜底 |
| PDF 回贴 | 完成 | Pillow 渲染中文 + reportlab overlay + pypdf 合并，原文件只读 |
| 手动便签 | 完成 | 页面预览 + 八向缩放 + 三样式 + 页码切换 + 适应内容 + 叠加控制 |
| 界面入口 | 完成 | 结果窗新增 `▤` 按钮，自动定位成功时便签直接落在原文位置 |
| 文档 | 完成 | README / LICENSE / 配置模板 / 依赖清单 |

## 二、自动化验证结果

### `python scripts/selftest.py` —— 7 项全通过

| 阶段 | 结果 |
|---|---|
| 打开 PDF | 48 页（CLIP 论文，Letter 尺寸，有文本层） |
| 裁切模拟截图 | 429×269 px |
| 本地 OCR | 11 行 / 522 字符 / 约 1.9s（CPU） |
| 文本层定位 | 第 1 页，置信度 0.96，耗时 43ms，与真实区域 IoU 0.79 |
| 回贴译文 | 字号 10.0pt / 7 行，页数 48 → 48 一致 |
| Mock 翻译与错误提示 | Mock 正常返回；缺 Key 时给出中文提示 |
| 存档读写 | 通过 |

产物：`sample_output/selftest_rect.png`、`sample_output/selftest_after.png`、`sample_output/selftest_patch.pdf`。
其中 `selftest_after.png` 可直接查看中文叠加效果。

### `python scripts/smoke_ui.py` —— 5 项全通过

结果窗（结果态/复制/错误态）与设置面板（440×620，1080p 屏内可完整显示）均能正常构造。

### `python scripts/pipeline_test.py` —— 通过

模拟截图 → OCR（337 字符）→ Mock 翻译 → 弹窗 → 存档，4.3 秒全链路贯通，历史记录命中。

### `python scripts/sticky_test.py` —— 通过

三种样式渲染正常（note/mini 为 RGBA 圆角，cover 为 RGB）；便签初始矩形 240×170pt 落在页面右下角；写入后页数 48 → 48 一致。
产物：`sample_output/style_note.png`、`sample_output/sticky_page.png`。

## 三、需要你人工验证的部分

以下依赖真实桌面交互，我无法在无人值守下替你确认：

1. **托盘**：启动后是否只出现托盘图标、图标在 125% 缩放下是否清晰、左右键行为。
2. **框选手感**：`Alt+Q` 呼出是否立即冻结、拖拽是否跟手、`Esc` 与右键能否取消、误触（位移 < 4px）是否被忽略。
3. **高分屏**：若接第二块屏或改缩放，框选 100×50 区域后确认输出的物理尺寸是否精确。
4. **结果窗**：拖拽是否顺滑、点击窗口外部是否隐藏、图钉后是否常驻、复制是否成功。
5. **真实翻译**：填入 Gemini 或 DeepSeek 密钥后跑一次，确认首字延迟与译文质量。
6. **PDF 回贴**：在设置里填论文目录 → 用 Edge 打开 CLIP 论文 → 框选摘要 → 看是否生成 `..._zh.pdf` 并弹出提示。
7. **手动便签**：点结果窗的 `▤`，试着拖动便签、拖角缩放、切页、换样式、点「适应内容」，确认鼠标交互跟手、坐标不漂移。

## 四、已知问题与限制

- **旋转页**：`/Rotate` 为 90/270 的页面回贴位置可能偏移，代码会写警告日志。
- **贴错会累积**：便签默认叠加到已有 `_zh.pdf`，贴错需勾选「从空白重来」或手动删除该文件。
- **双栏标题**：跨栏标题可能被归入某一栏，导致顺序略有偏移，不影响语义。
- **OCR 小字**：低于约 4pt 的渲染字号识别率下降，已加小图 2× 放大缓解。
- **`auto_patch` 配置项**：当前以「论文目录是否为空」作为开关，该字段暂未生效。
- **PyInstaller**：仅给了命令，未实际打包验证。

## 五、建议的验证顺序

```powershell
# 1. 先看离线效果（不联网、不点鼠标也能看）
start sample_output/selftest_after.png

# 2. 自检是否全绿
D:\Tools\Anaconda\envs\translator\python.exe scripts/selftest.py

# 3. 启动主程序，验证托盘与框选
D:\Tools\Anaconda\envs\translator\python.exe run.py
```

第 3 步启动后，先在设置里把翻译服务切成「模拟（离线自检用）」，不填 Key 也能完整走一遍框选 → 弹窗 → 存档，确认交互无误后再换成真实服务。
