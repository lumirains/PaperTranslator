"""应用数据目录。所有运行期产物都在 %APPDATA%/PaperTranslator 下，不污染仓库。"""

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
HISTORY_PATH: Path = APP_DIR / "history.jsonl"
SHOTS_DIR: Path = APP_DIR / "shots"
LOGS_DIR: Path = APP_DIR / "logs"
CACHE_DIR: Path = APP_DIR / "cache"


def ensure_dirs() -> None:
    for directory in (APP_DIR, SHOTS_DIR, LOGS_DIR, CACHE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
