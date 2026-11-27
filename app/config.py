"""配置读写与 provider 预设。

设计原则：
- 所有字段带默认值，缺字段不会导致启动失败；
- 只认识 dataclass 里声明的字段，未知字段忽略，避免手改配置后崩溃；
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

from .paths import APP_DIR, CONFIG_PATH

log = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = (
    "你是一个学术论文翻译助手。用户会输入一段通过 OCR 识别的英文论文片段"
    "（可能包含断行错误、单词粘连或轻微识别错字）。请你先在内部自动修复断行与拼写粘连，"
    "再结合学术语境给出通顺、准确的中文意译，保留关键英文专业术语或缩写"
    "（必要时在括号内附注英文原词）。直接输出译文，不要输出多余的寒暄或解释。"
)

# provider 预设：用户只需选一个，base_url 与 model 自动填充，仍可手改
PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    "gemini": {
        "label": "Google Gemini（OpenAI 兼容端点）",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-3.5-flash",
        "env_key": "GEMINI_API_KEY",
        "hint": "国内需代理；旧模型名如 gemini-2.5-flash 可能已下线，可用 gemini-3.5-flash-lite 更省额度",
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
        "hint": "完全离线；API Key 随便填一个非空值即可",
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


@dataclass
class LLMConfig:
    provider: str = "gemini"
    base_url: str = ""
    api_key: str = ""
    model: str = ""
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    temperature: float = 0.2
    timeout: float = 90.0
    max_retries: int = 2
    stream_internal: bool = False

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
class OCRConfig:
    gpu: str = "auto"  # auto / on / off


@dataclass
class PdfConfig:
    dirs: list[str] = field(default_factory=list)
    patch_mode: str = "note"  # note / mini / cover
    auto_patch: bool = False
    render_dpi: int = 300
    last_path: str = ""  # 上次用过的 PDF，避免每次弹文件选择


@dataclass
class UIConfig:
    popup_width: int = 460
    popup_max_height: int = 620


@dataclass
class AppConfig:
    llm: LLMConfig = field(default_factory=LLMConfig)
    ocr: OCRConfig = field(default_factory=OCRConfig)
    pdf: PdfConfig = field(default_factory=PdfConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    hotkey: str = "alt+q"
    proxy: str = ""
    log_level: str = "INFO"


# ---------------------------------------------------------------- 读写

def _filter_fields(cls: type, raw: object) -> dict:
    if not isinstance(raw, dict):
        return {}
    names = {f.name for f in dataclasses.fields(cls)}
    return {k: v for k, v in raw.items() if k in names}


def parse_config(raw: dict | None) -> AppConfig:
    raw = raw or {}
    cfg = AppConfig(
        llm=LLMConfig(**_filter_fields(LLMConfig, raw.get("llm"))),
        ocr=OCRConfig(**_filter_fields(OCRConfig, raw.get("ocr"))),
        pdf=PdfConfig(**_filter_fields(PdfConfig, raw.get("pdf"))),
        ui=UIConfig(**_filter_fields(UIConfig, raw.get("ui"))),
    )
    for name in ("hotkey", "proxy", "log_level"):
        if isinstance(raw.get(name), str):
            setattr(cfg, name, raw[name])
    # 目录统一成字符串列表
    cfg.pdf.dirs = [str(d) for d in cfg.pdf.dirs if str(d).strip()]
    return cfg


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
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(dataclasses.asdict(cfg), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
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
