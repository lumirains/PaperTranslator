"""应用数据目录。

重构后便签跟着论文走（见 notes.py），这里只留配置、日志、缓存等
与论文无关的运行期产物。
"""

from __future__ import annotations

import os
from pathlib import Path

APP_NAME = "PaperTranslator"


def _app_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME


APP_DIR: Path = _app_dir()
CONFIG_PATH: Path = APP_DIR / "config.json"
LOGS_DIR: Path = APP_DIR / "logs"
CACHE_DIR: Path = APP_DIR / "cache"
# 论文目录只读时的便签回退位置
FALLBACK_NOTES_DIR: Path = APP_DIR / "notes"


def ensure_dirs() -> None:
    for directory in (APP_DIR, LOGS_DIR, CACHE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
