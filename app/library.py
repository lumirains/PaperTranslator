"""论文库：扫描配置里的目录，汇总便签数与最近打开时间。

只做"发现 + 摘要信息"，不做全文索引。扫描深度默认一层（目录本身 + 一级子目录），
避免把整个磁盘或图片目录拖进来。
"""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .notes import count_notes, existing_sidecar, read_meta_updated_at

log = logging.getLogger(__name__)

PDF_SUFFIX = ".pdf"


@dataclass(frozen=True)
class PaperEntry:
    path: Path
    note_count: int = 0
    opened_at: datetime | None = None
    mtime: float = 0.0

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def key(self) -> str:
        return str(self.path).lower()


def _scan_dir(root: Path, max_depth: int, out: dict[str, Path]) -> None:
    if not root.is_dir():
        return

    stack: list[tuple[Path, int]] = [(root, 0)]
    while stack:
        current, depth = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            if entry.name.lower().endswith(PDF_SUFFIX):
                                path = Path(entry.path)
                                out.setdefault(str(path.resolve()).lower(), path)
                        elif entry.is_dir(follow_symlinks=False) and depth < max_depth:
                            if entry.name.startswith((".", "_", "$")):
                                continue
                            stack.append((Path(entry.path), depth + 1))
                    except OSError:
                        continue
        except OSError as exc:
            log.warning("扫描目录失败 %s：%s", current, exc)


def _parse_time(text: str) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return -1


# 侧边文件缓存：只有 notes.json / meta.json 的 mtime 或所在目录变了才重新解析 JSON
_SIDE_CACHE: dict[str, tuple[tuple[str, int, int], int, datetime | None]] = {}
_SIDE_LOCK = threading.Lock()


def _sidecar_info(path: Path) -> tuple[int, datetime | None]:
    directory = existing_sidecar(path)
    if directory is None:
        return 0, None
    signature = (
        str(directory),
        _mtime_ns(directory / "notes.json"),
        _mtime_ns(directory / "meta.json"),
    )
    key = str(path).lower()
    with _SIDE_LOCK:
        cached = _SIDE_CACHE.get(key)
    if cached is not None and cached[0] == signature:
        return cached[1], cached[2]
    count = count_notes(path)
    opened = _parse_time(read_meta_updated_at(path))
    with _SIDE_LOCK:
        _SIDE_CACHE[key] = (signature, count, opened)
    return count, opened


def invalidate_sidecar_cache(pdf_path: str | Path) -> None:
    """删除便签后清掉缓存，避免再次打开时读到旧便签数。"""
    keys = {str(pdf_path).lower()}
    try:
        keys.add(str(Path(pdf_path).resolve()).lower())
    except OSError:
        pass
    with _SIDE_LOCK:
        for key in keys:
            _SIDE_CACHE.pop(key, None)


def _build(path: Path) -> PaperEntry:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    count, opened = _sidecar_info(path)
    return PaperEntry(
        path=path,
        note_count=count,
        opened_at=opened,
        mtime=mtime,
    )


def scan_papers(
    dirs: list[str] | tuple[str, ...],
    recent: list[str] | tuple[str, ...] = (),
    max_depth: int = 1,
    hidden: list[str] | tuple[str, ...] = (),
) -> list[PaperEntry]:
    """返回排好序的论文列表：最近打开优先，其余按修改时间。"""
    found: dict[str, Path] = {}

    for directory in dirs:
        text = str(directory).strip()
        if text:
            _scan_dir(Path(text), max_depth, found)

    for item in recent:
        text = str(item).strip()
        if not text:
            continue
        path = Path(text)
        if path.suffix.lower() == PDF_SUFFIX and path.is_file():
            try:
                found.setdefault(str(path.resolve()).lower(), path)
            except OSError:
                continue

    if hidden:
        hidden_keys: set[str] = set()
        for item in hidden:
            text = str(item).strip()
            if not text:
                continue
            hidden_keys.add(text.lower())
            try:
                hidden_keys.add(str(Path(text).resolve()).lower())
            except OSError:
                pass
        for key in list(found):
            if key in hidden_keys or str(found[key]).lower() in hidden_keys:
                found.pop(key, None)

    recent_order = {str(item).lower(): index for index, item in enumerate(recent)}
    entries = [_build(path) for path in found.values()]

    def sort_key(entry: PaperEntry) -> tuple[int, int, float]:
        index = recent_order.get(entry.key)
        if index is not None:
            return (0, index, 0.0)
        stamp = entry.opened_at.timestamp() if entry.opened_at else entry.mtime
        return (1, 0, -stamp)

    entries.sort(key=sort_key)
    return entries


def describe_time(entry: PaperEntry) -> str:
    """把时间说成人话，列表里只占几个字。"""
    stamp = entry.opened_at
    if stamp is None:
        try:
            stamp = datetime.fromtimestamp(entry.mtime)
        except (OSError, ValueError):
            return "未知时间"

    now = datetime.now()
    delta = now - stamp
    seconds = delta.total_seconds()
    if seconds < 0:
        return "刚刚"
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{int(seconds // 60)} 分钟前"
    if stamp.date() == now.date():
        return "今天"
    day_gap = (now.date() - stamp.date()).days
    if day_gap == 1:
        return "昨天"
    if day_gap < 30:
        return f"{day_gap} 天前"
    return stamp.strftime("%Y-%m-%d")
