"""应用数据目录。

默认便携：配置、日志、缓存都放在程序目录下的 `data/`，
整个 PaperTranslator 文件夹可以直接拷走。
程序目录不可写时（例如放在 Program Files）回退到 `%APPDATA%\\PaperTranslator`。
测试或多份数据可以用环境变量 `PAPERTRANSLATOR_HOME` 指定。
"""

from __future__ import annotations

import logging
import os
import secrets
import shutil
from pathlib import Path

APP_NAME = "PaperTranslator"
HOME_ENV = "PAPERTRANSLATOR_HOME"

log = logging.getLogger(__name__)


def _legacy_dir() -> Path:
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME


def _is_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / ".write_test"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def _app_dir() -> Path:
    override = os.environ.get(HOME_ENV, "").strip()
    if override:
        directory = Path(override).expanduser()
        if _is_writable(directory):
            return directory
        log.warning("%s 指向的目录不可写，改用默认位置：%s", HOME_ENV, directory)

    portable = Path(__file__).resolve().parent.parent / "data"
    if _is_writable(portable):
        return portable
    return LEGACY_DIR


LEGACY_DIR: Path = _legacy_dir()
APP_DIR: Path = _app_dir()
CONFIG_PATH: Path = APP_DIR / "config.json"
LOGS_DIR: Path = APP_DIR / "logs"
CACHE_DIR: Path = APP_DIR / "cache"
# 论文目录只读时的便签回退位置
FALLBACK_NOTES_DIR: Path = APP_DIR / "notes"


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    """先写同目录临时文件再 os.replace，崩溃或断电不会留下写一半的 JSON。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{secrets.token_hex(4)}.tmp"
    try:
        with open(tmp, "w", encoding=encoding, newline="") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def ensure_dirs() -> None:
    for directory in (APP_DIR, LOGS_DIR, CACHE_DIR):
        directory.mkdir(parents=True, exist_ok=True)


def migrate_legacy() -> None:
    """便携模式首次启动：把旧 %APPDATA% 里的 config.json 复制过来。"""
    if APP_DIR == LEGACY_DIR or CONFIG_PATH.exists():
        return
    source = LEGACY_DIR / "config.json"
    if not source.is_file():
        return
    try:
        shutil.copy2(source, CONFIG_PATH)
        log.info("已把旧配置迁移到 %s", CONFIG_PATH)
    except OSError:
        log.warning("旧配置迁移失败", exc_info=True)
