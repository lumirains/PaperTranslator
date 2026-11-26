"""本地存档：历史记录与截图。

history.jsonl 每行一条 JSON，追加写入，不重写全文件，保证长时间挂机也不会损坏。
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .paths import HISTORY_PATH, SHOTS_DIR, ensure_dirs

log = logging.getLogger(__name__)
_lock = threading.Lock()


def new_record_id(when: datetime | None = None) -> str:
    ts = (when or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"{ts}-{secrets.token_hex(2)}"


def save_screenshot(rgb: np.ndarray, record_id: str) -> Path:
    """保存 RGB ndarray 为 PNG，返回路径。失败不抛异常，返回空 Path。"""
    ensure_dirs()
    path = SHOTS_DIR / f"{record_id}.png"
    try:
        if rgb.ndim == 3 and rgb.shape[2] == 4:
            rgb = rgb[:, :, :3]
        Image.fromarray(np.ascontiguousarray(rgb)).save(path, "PNG", optimize=True)
        return path
    except Exception as exc:
        log.error("保存截图失败：%s", exc)
        return Path()


def append_history(record: dict[str, Any]) -> None:
    ensure_dirs()
    line = json.dumps(record, ensure_ascii=False)
    with _lock:
        with HISTORY_PATH.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def build_record(
    *,
    record_id: str,
    source_text: str,
    translated_text: str,
    model: str,
    provider: str,
    image_path: Path | str,
    source_window: str = "",
    pdf: dict | None = None,
    elapsed_ms: int | None = None,
    error: str = "",
) -> dict[str, Any]:
    return {
        "id": record_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "provider": provider,
        "model": model,
        "source": source_text,
        "translated": translated_text,
        "image": str(image_path) if image_path else "",
        "source_window": source_window,
        "pdf": pdf,
        "elapsed_ms": elapsed_ms,
        "error": error,
    }


def iter_history(limit: int = 20) -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    try:
        lines = HISTORY_PATH.read_text(encoding="utf-8").splitlines()
    except Exception as exc:
        log.error("读取历史失败：%s", exc)
        return []
    out: list[dict[str, Any]] = []
    for line in lines[-limit:]:
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return list(reversed(out))
