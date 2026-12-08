"""配置读写与 provider 预设。

设计原则：
- 所有字段带默认值，缺字段不会导致启动失败；
- 只认识 dataclass 里声明的字段，未知字段忽略（v0.1 的 hotkey / pdf 段自然失效）；
- API Key 支持回退到环境变量；
- 代理支持 配置 -> 环境变量 -> Windows 系统代理 三级回退。
"""

from __future__ import annotations

import copy
import dataclasses
import json
import logging
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from .paths import APP_DIR, CONFIG_PATH, atomic_write_text

log = logging.getLogger(__name__)

# 翻译提示词骨架。摘要段在每次请求时按需插入（见 docs/reader-spec.md §8.3）。
PROMPT_INTRO = "你是一个学术论文翻译助手。"
PROMPT_TASK = (
    "用户会输入一段通过 OCR 识别的英文论文片段（可能包含断行错误、单词粘连或识别错字）。\n"
    "请先修复断行与拼写粘连，再结合摘要中的研究背景给出通顺、准确的中文意译，\n"
    "保留关键英文术语或缩写（必要时括号附注英文原词）。直接输出译文，不要寒暄。"
)


def _default_prompt(abstract: str = "") -> str:
    parts = [PROMPT_INTRO]
    text = (abstract or "").strip()
    if text:
        parts.append(f"【论文摘要】\n{text}")
    parts.append(PROMPT_TASK)
    return "\n\n".join(parts)


DEFAULT_SYSTEM_PROMPT = _default_prompt()


def build_system_prompt(abstract: str = "", template: str = "") -> str:
    """摘要为空时省略摘要段，其余结构固定。

    template 为空或等于默认提示词时用内置结构；用户自定义了提示词时：
    含 `{abstract}` 占位符就替换，不含则把摘要追加在末尾。
    """
    text = (abstract or "").strip()
    custom = (template or "").strip()
    if not custom or custom == DEFAULT_SYSTEM_PROMPT.strip():
        return _default_prompt(text)
    if "{abstract}" in custom:
        return custom.replace("{abstract}", text)
    if text:
        return f"{custom}\n\n【论文摘要】\n{text}"
    return custom

# provider 预设：用户只需选一个，base_url 与 model 自动填充，仍可手改
PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini（OpenAI 兼容端点）",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.5-flash-lite",
        "env_key": "GEMINI_API_KEY",
        "hint": "国内需代理；gemini-2.5-flash 对该端点已 404，用 3.5-flash-lite 更省额度",
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "env_key": "DEEPSEEK_API_KEY",
        "hint": "国内可直连，适合作为 Gemini 的替代",
    },
    "ollama": {
        "label": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "env_key": "",
        "hint": "完全离线；API Key 可以留空，程序内部填占位值",
    },
    "lmstudio": {
        "label": "本地 LM Studio",
        "base_url": "http://127.0.0.1:1234/v1",
        "model": "",
        "env_key": "",
        "hint": "先在 LM Studio 里加载模型并打开 Local Server；模型名照抄加载的那一个，API Key 可留空",
    },
    "mock": {
        "label": "模拟（离线自检用）",
        "base_url": "",
        "model": "mock",
        "env_key": "",
        "hint": "不发任何网络请求，返回固定译文，用于验证界面流程",
    },
    "custom": {
        "label": "自定义（任意 OpenAI 兼容服务）",
        "base_url": "",
        "model": "",
        "env_key": "OPENAI_API_KEY",
        "hint": "任何兼容 /chat/completions 的地址",
    },
}

# 本地服务不校验 API Key；OpenAI SDK 要求非空，内部填占位值
LOCAL_PROVIDERS = ("ollama", "lmstudio")


def provider_needs_key(provider: str) -> bool:
    return provider not in LOCAL_PROVIDERS


def is_loopback_url(url: str) -> bool:
    """判断接口地址是否指向本机，本机请求不能走 HTTP 代理。"""
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except ValueError:
        return False
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"}


@dataclass
class LLMConfig:
    provider: str = "gemini"
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    temperature: float = 0.2
    timeout: float = 90.0
    max_retries: int = 2
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    stream: bool = True
    stream_internal: bool = False  # 兼容旧配置文件字段

    def resolved(self) -> "LLMConfig":
        """空值用预设补齐，用户手填的优先。"""
        preset = PROVIDER_PRESETS.get(self.provider, {})
        out = copy.deepcopy(self)
        if not out.base_url.strip():
            out.base_url = preset.get("base_url", "")
        if not out.model.strip():
            out.model = preset.get("model", "")
        return out


@dataclass
class LibraryConfig:
    """论文库：扫描目录 + 最近打开 + 从列表隐藏的论文。"""

    dirs: list[str] = field(default_factory=list)
    recent: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)

    @staticmethod
    def _norm(path: str | Path) -> set[str]:
        raw = str(path).strip()
        keys = {raw.lower()} if raw else set()
        try:
            keys.add(str(Path(raw).resolve()).lower())
        except OSError:
            pass
        return keys

    def remember(self, path: str | Path, limit: int = 30) -> None:
        target = str(path)
        keys = self._norm(target)
        others = [p for p in self.recent if not (self._norm(p) & keys)]
        self.recent = [target, *others][:limit]
        # 重新打开曾经移除过的论文时，自动取消隐藏
        if self.hidden:
            self.hidden = [p for p in self.hidden if not (self._norm(p) & keys)]

    def remove(self, path: str | Path, hide: bool = False) -> None:
        """从最近打开中移除；若来自扫描目录则记入 hidden，避免刷新又扫回来。"""
        target = str(path)
        keys = self._norm(target)
        self.recent = [p for p in self.recent if not (self._norm(p) & keys)]
        if hide and not any(self._norm(p) & keys for p in self.hidden):
            self.hidden.append(target)


@dataclass
class ReaderConfig:
    default_zoom: str = "fit_width"  # fit_width 或 "100%" 这类百分比
    page_gap: int = 16
    render_dpi: int = 110
    prefetch_pages: int = 2


@dataclass
class OCRConfig:
    gpu: str = "auto"  # auto / on / off


@dataclass
class UIConfig:
    note_font_size: float = 8.0  # 页面 pt
    note_line_height: float = 1.8
    note_rule_gap: float = 3.0  # 行线离文字底部的距离
    note_rule_color: str = "#DCDCDC"
    highlight_width: float = 12.0  # 荧光笔笔画粗细（页面 pt）
    highlight_color: str = "#F2C94C"


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    library: LibraryConfig = field(default_factory=LibraryConfig)
    reader: ReaderConfig = field(default_factory=ReaderConfig)
    ocr: OCRConfig = field(default_factory=OCRConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    proxy: str = ""
    log_level: str = "INFO"


# ---------------------------------------------------------------- 读写


def _filter_fields(cls: type, raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    names = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in raw.items() if k in names}


def _str_list(value: object, limit: int | None = None) -> list[str]:
    if isinstance(value, str):
        value = [part for part in value.split(";")]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out[:limit] if limit else out


def parse_config(raw: dict | None) -> AppConfig:
    raw = raw or {}
    cfg = AppConfig(
        llm=LLMConfig(**_filter_fields(LLMConfig, raw.get("llm"))),
        library=LibraryConfig(**_filter_fields(LibraryConfig, raw.get("library"))),
        reader=ReaderConfig(**_filter_fields(ReaderConfig, raw.get("reader"))),
        ocr=OCRConfig(**_filter_fields(OCRConfig, raw.get("ocr"))),
        ui=UIConfig(**_filter_fields(UIConfig, raw.get("ui"))),
    )
    for name in ("proxy", "log_level"):
        if isinstance(raw.get(name), str):
            setattr(cfg, name, raw[name])

    cfg.library.dirs = _str_list(cfg.library.dirs)
    cfg.library.recent = _str_list(cfg.library.recent, 30)
    cfg.library.hidden = _str_list(cfg.library.hidden)
    cfg.reader.page_gap = max(0, min(80, _as_int(cfg.reader.page_gap, 16)))
    cfg.reader.render_dpi = max(72, min(300, _as_int(cfg.reader.render_dpi, 110)))
    cfg.reader.prefetch_pages = max(0, min(5, _as_int(cfg.reader.prefetch_pages, 2)))
    cfg.ui.note_font_size = max(6.0, min(24.0, _as_float(cfg.ui.note_font_size, 8.0)))
    cfg.ui.note_line_height = max(1.0, min(3.0, _as_float(cfg.ui.note_line_height, 1.8)))
    cfg.ui.note_rule_gap = max(1.0, min(16.0, _as_float(cfg.ui.note_rule_gap, 3.0)))
    cfg.ui.highlight_width = max(2.0, min(48.0, _as_float(cfg.ui.highlight_width, 12.0)))
    if not _is_hex_color(cfg.ui.highlight_color):
        cfg.ui.highlight_color = "#F2C94C"

    # 旧配置升级：save_config 会把当时的默认值写死进文件，这里按旧默认值做一次性迁移
    ui_raw = raw.get("ui") if isinstance(raw.get("ui"), dict) else {}
    if "note_rule_gap" not in ui_raw:
        if abs(cfg.ui.note_font_size - 11.0) < 1e-6:
            cfg.ui.note_font_size = 8.0
        if abs(cfg.ui.note_line_height - 1.6) < 1e-6:
            cfg.ui.note_line_height = 1.8
    elif (
        cfg.ui.note_font_size in (9.0, 10.0)
        and abs(cfg.ui.note_line_height - 1.8) < 1e-6
    ):
        cfg.ui.note_font_size = 8.0
    return cfg


def _as_int(value: object, fallback: int) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _as_float(value: object, fallback: float) -> float:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return fallback


def _is_hex_color(value: object) -> bool:
    if not isinstance(value, str):
        return False
    text = value.strip()
    return len(text) == 7 and text.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in text[1:])


def load_config(path: Path | None = None) -> AppConfig:
    p = path or CONFIG_PATH
    if not p.exists():
        return AppConfig()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except Exception as exc:  # 配置文件损坏不应阻止启动
        log.error("读取配置失败，使用默认值：%s", exc)
        return AppConfig()
    cfg = parse_config(raw)
    log.info("已加载配置：%s", p)
    return cfg


def save_config(cfg: AppConfig, path: Path | None = None) -> Path:
    p = path or CONFIG_PATH
    atomic_write_text(p, json.dumps(dataclasses.asdict(cfg), ensure_ascii=False, indent=2))
    log.info("配置已保存：%s", p)
    return p


# ---------------------------------------------------------------- 运行时解析


def resolve_api_key(llm: LLMConfig) -> tuple[str, str]:
    """返回 (key, 来源)。来源用于提示用户 key 是从哪儿来的。"""
    if llm.api_key.strip():
        return llm.api_key.strip(), "config"
    preset = PROVIDER_PRESETS.get(llm.provider, {})
    env_name = preset.get("env_key", "")
    if env_name:
        value = os.environ.get(env_name, "").strip()
        if value:
            return value, f"env:{env_name}"
    return "", "missing"


def normalize_proxy(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    return raw


def _windows_system_proxy() -> str:
    if sys.platform != "win32":
        return ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
            if not enabled:
                return ""
            server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except Exception:
        return ""
    server = str(server or "").strip()
    if not server:
        return ""
    # 可能是 "http=127.0.0.1:7890;https=127.0.0.1:7890" 这种形式
    if "=" in server:
        mapping = {}
        for part in server.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                mapping[k.strip().lower()] = v.strip()
        server = mapping.get("http") or mapping.get("https") or ""
    return normalize_proxy(server)


def resolve_proxy(cfg: AppConfig) -> str:
    """配置 > 环境变量 > Windows 系统代理。返回空串表示直连。"""
    if cfg.proxy.strip():
        return normalize_proxy(cfg.proxy)
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        value = os.environ.get(name, "").strip()
        if value:
            return normalize_proxy(value)
    return _windows_system_proxy()


def next_to_binary(path: str) -> Path:
    return APP_DIR / path
