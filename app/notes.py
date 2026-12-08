"""论文数据（sidecar）：与 PDF 同名的文件夹里的 meta.json / notes.json / images。

规则见 docs/reader-spec.md §5：
- 便签目录 = `PDF 所在目录 / PDF 文件名（去扩展名）`
- 该目录不可写时回退到数据目录下的 `notes/<pdf_hash>/`（默认 `程序目录/data/notes/`）
- 便签高度不入库，每次按宽度和文本现算，改字号改行距都不会裁字
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .paths import FALLBACK_NOTES_DIR, atomic_write_text

log = logging.getLogger(__name__)


# ---------------------------------------------------------------- 目录解析


def pdf_key(pdf_path: str | Path) -> str:
    """路径哈希：只用于回退目录，稳定且不会重名。"""
    try:
        resolved = str(Path(pdf_path).resolve())
    except Exception:
        resolved = str(pdf_path)
    return hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:16]


def primary_dir(pdf_path: str | Path) -> Path:
    path = Path(pdf_path)
    return path.parent / path.stem


def fallback_dir(pdf_path: str | Path) -> Path:
    return FALLBACK_NOTES_DIR / pdf_key(pdf_path)


def _is_writable(directory: Path) -> bool:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        probe = directory / f".write_test_{secrets.token_hex(3)}"
        probe.write_bytes(b"")
        probe.unlink()
        return True
    except OSError:
        return False


def existing_sidecar(pdf_path: str | Path) -> Path | None:
    """只读场景用：返回已存在的便签目录，不创建任何东西。"""
    for candidate in (primary_dir(pdf_path), fallback_dir(pdf_path)):
        if candidate.is_dir():
            return candidate
    return None


def sidecar_dir(pdf_path: str | Path) -> Path:
    """写入场景用：优先同名文件夹，不可写则回退到数据目录。"""
    candidate = primary_dir(pdf_path)
    if _is_writable(candidate):
        return candidate
    fallback = fallback_dir(pdf_path)
    log.warning("论文目录不可写，便签改存：%s", fallback)
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


_SIDECAR_FILES = ("notes.json", "highlights.json", "meta.json")


def delete_sidecar(pdf_path: str | Path) -> bool:
    """删除一篇论文的便签/荧光笔/摘要数据，不动原 PDF。

    主目录（PDF 同名文件夹）只删本应用生成的文件与 images/，删空后再移除目录本身，
    避免误删用户在同名文件夹里放的其它文件；回退目录归本应用独占，直接整目录清理。
    """
    removed = False
    primary = primary_dir(pdf_path)
    if primary.is_dir():
        for name in _SIDECAR_FILES:
            target = primary / name
            if target.is_file():
                try:
                    target.unlink()
                    removed = True
                except OSError:
                    log.warning("删除文件失败：%s", target, exc_info=True)
        images = primary / "images"
        if images.is_dir():
            try:
                shutil.rmtree(images)
                removed = True
            except OSError:
                log.warning("删除图片目录失败：%s", images, exc_info=True)
        try:
            if not any(primary.iterdir()):
                primary.rmdir()
                removed = True
        except OSError:
            pass

    fallback = fallback_dir(pdf_path)
    if fallback.is_dir():
        try:
            shutil.rmtree(fallback)
            removed = True
        except OSError:
            log.warning("删除回退便签目录失败：%s", fallback, exc_info=True)
    return removed


def is_fallback(pdf_path: str | Path) -> bool:
    return not primary_dir(pdf_path).is_dir()


# ---------------------------------------------------------------- meta.json


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass
class PaperMeta:
    pdf: str
    abstract: str = ""
    updated_at: str = ""
    last_page: int = 0
    last_scroll: float = 0.0


def load_meta(pdf_path: str | Path) -> PaperMeta:
    path = Path(pdf_path)
    directory = existing_sidecar(path)
    if directory is not None:
        file = directory / "meta.json"
        if file.exists():
            try:
                raw = json.loads(file.read_text(encoding="utf-8"))
                return PaperMeta(
                    pdf=str(path),
                    abstract=str(raw.get("abstract", "")),
                    updated_at=str(raw.get("updated_at", "")),
                    last_page=max(0, int(raw.get("last_page", 0) or 0)),
                    last_scroll=min(1.0, max(0.0, float(raw.get("last_scroll", 0.0) or 0.0))),
                )
            except Exception:
                log.warning("meta.json 读取失败，按空摘要处理：%s", file)
    return PaperMeta(pdf=str(path))


def save_meta(meta: PaperMeta) -> Path:
    directory = sidecar_dir(meta.pdf)
    meta.updated_at = _now()
    target = directory / "meta.json"
    atomic_write_text(target, json.dumps(asdict(meta), ensure_ascii=False, indent=2))
    return target


# ---------------------------------------------------------------- notes.json


@dataclass
class Note:
    """一条便签。

    rect 使用页面坐标系（pt，PDF 左下原点）：left, bottom, right, top。
    高度由内容决定，不存储；width 独立存储，便于拖宽度后仍能复现。
    """

    id: str
    page: int
    rect: tuple[float, float, float, float]
    width: float
    source_text: str = ""
    translated_text: str = ""
    image: str = ""
    created_at: str = field(default_factory=_now)
    z_order: int = 0

    @classmethod
    def from_raw(cls, raw: dict) -> "Note":
        rect = tuple(float(v) for v in raw["rect"])
        if len(rect) != 4:
            raise ValueError("rect 必须是 4 个数")
        return cls(
            id=str(raw["id"]),
            page=max(0, int(raw["page"])),
            rect=rect,  # type: ignore[arg-type]
            width=float(raw.get("width") or (rect[2] - rect[0])),
            source_text=str(raw.get("source_text", "")),
            translated_text=str(raw.get("translated_text", "")),
            image=str(raw.get("image", "")),
            created_at=str(raw.get("created_at") or _now()),
            z_order=int(raw.get("z_order", 0) or 0),
        )

    def to_raw(self) -> dict:
        return asdict(self)

    @property
    def height(self) -> float:
        return self.rect[3] - self.rect[1]

    def preview(self, limit: int = 28) -> str:
        text = " ".join((self.translated_text or self.source_text or "").split())
        return text if len(text) <= limit else text[: limit - 1] + "…"


def new_note_id() -> str:
    return "n_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(2)


class NoteStore:
    """按论文读写便签。"""

    def __init__(self, pdf_path: str | Path) -> None:
        self._pdf = Path(pdf_path)

    # ---------------------------------------------------------- 路径
    @property
    def directory(self) -> Path:
        return sidecar_dir(self._pdf)

    @property
    def json_path(self) -> Path:
        directory = existing_sidecar(self._pdf)
        return (directory or primary_dir(self._pdf)) / "notes.json"

    def images_dir(self) -> Path:
        directory = self.directory / "images"
        directory.mkdir(parents=True, exist_ok=True)
        return directory

    def image_path(self, note_id: str) -> Path:
        return self.images_dir() / f"{note_id}.png"

    # ---------------------------------------------------------- 读写
    def load(self) -> list[Note]:
        path = self.json_path
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.error("读取便签失败：%s", exc)
            return []

        notes: list[Note] = []
        for item in raw.get("notes", []):
            try:
                notes.append(Note.from_raw(item))
            except Exception:
                log.warning("跳过损坏的便签记录：%s", item)
        return notes

    def save(self, notes: list[Note]) -> Path:
        # 写入走 sidecar_dir：论文目录只读时才会真正回退到数据目录
        target = self.directory / "notes.json"
        payload = {
            "pdf": str(self._pdf),
            "updated_at": _now(),
            "notes": [note.to_raw() for note in notes],
        }
        atomic_write_text(target, json.dumps(payload, ensure_ascii=False, indent=2))
        return target

    # ---------------------------------------------------------- 增删改
    def add(self, note: Note) -> list[Note]:
        notes = self.load()
        notes.append(note)
        self.save(notes)
        return notes

    def remove(self, note_id: str) -> list[Note]:
        notes = [n for n in self.load() if n.id != note_id]
        self.save(notes)
        return notes

    def update(self, note: Note) -> list[Note]:
        notes = self.load()
        for index, current in enumerate(notes):
            if current.id == note.id:
                notes[index] = note
                break
        else:
            notes.append(note)
        self.save(notes)
        return notes


def count_notes(pdf_path: str | Path) -> int:
    """扫描列表用：不创建任何目录。"""
    directory = existing_sidecar(pdf_path)
    if directory is None:
        return 0
    path = directory / "notes.json"
    if not path.exists():
        return 0
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    notes = raw.get("notes")
    return len(notes) if isinstance(notes, list) else 0


def read_meta_updated_at(pdf_path: str | Path) -> str:
    directory = existing_sidecar(pdf_path)
    if directory is None:
        return ""
    path = directory / "meta.json"
    if not path.exists():
        return ""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ""
    return str(raw.get("updated_at", ""))


def export_notes_markdown(pdf_path: str | Path, meta: PaperMeta, notes: list[Note]) -> str:
    """把一篇论文的便签导出成 Markdown：摘要 + 按页分组的译文与原文。"""
    from .ocr_engine import flatten_text

    lines: list[str] = [f"# {Path(pdf_path).stem}", ""]
    abstract = (meta.abstract or "").strip()
    if abstract:
        lines += ["## 摘要", "", abstract, ""]

    current_page = -1
    for note in sorted(notes, key=lambda n: (n.page, -n.rect[3], n.rect[0])):
        if note.page != current_page:
            current_page = note.page
            lines += [f"## 第 {note.page + 1} 页", ""]
        translated = (note.translated_text or "").strip()
        source = flatten_text(note.source_text)
        if translated:
            lines += [translated, ""]
        elif source:
            lines += ["（翻译缺失）", ""]
        if source:
            lines += [f"> 原文：{source}", ""]
    return "\n".join(lines).rstrip() + "\n"


def open_folder(path: Path) -> None:
    """尽量少写重复的 os.startfile 样板。"""
    if os.name != "nt":
        return
    os.startfile(str(path))  # noqa: S606
