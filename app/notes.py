"""便签数据（sidecar）。

便签不再「烧」进 PDF，而是独立存放：
- 图片在 notes/images/<note_id>.png
- 元数据在 notes/<pdf 哈希>.json

PDF 只是在生成时按需读取这些数据并挂成注释，
所以便签可以随时隐藏、删除、移动，原文永远是干净的。
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .paths import APP_DIR

log = logging.getLogger(__name__)

NOTES_DIR = APP_DIR / "notes"
IMAGES_DIR = NOTES_DIR / "images"


@dataclass
class Note:
    note_id: str
    page: int
    rect: tuple[float, float, float, float]  # PDF 坐标 left, bottom, right, top
    image: str  # PNG 绝对路径
    text: str
    style: str = "note"
    visible: bool = True
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))

    @property
    def width(self) -> float:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> float:
        return self.rect[3] - self.rect[1]

    def preview(self, limit: int = 28) -> str:
        text = " ".join((self.text or "").split())
        return text if len(text) <= limit else text[: limit - 1] + "…"


def new_note_id() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)


class NoteStore:
    """按 PDF 分组存取便签。"""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root or NOTES_DIR
        self._images = self._root / "images"

    # ---------------------------------------------------------- 路径
    def _ensure(self) -> None:
        self._root.mkdir(parents=True, exist_ok=True)
        self._images.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _key(pdf_path: str | Path) -> str:
        try:
            resolved = str(Path(pdf_path).resolve())
        except Exception:
            resolved = str(pdf_path)
        return hashlib.sha1(resolved.encode("utf-8")).hexdigest()[:16]

    def json_path(self, pdf_path: str | Path) -> Path:
        return self._root / f"{self._key(pdf_path)}.json"

    @property
    def images_dir(self) -> Path:
        self._images.mkdir(parents=True, exist_ok=True)
        return self._images

    def image_path(self, note_id: str) -> Path:
        return self.images_dir / f"{note_id}.png"

    # ---------------------------------------------------------- 读写
    def load(self, pdf_path: str | Path) -> list[Note]:
        path = self.json_path(pdf_path)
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
                notes.append(
                    Note(
                        note_id=str(item["note_id"]),
                        page=int(item["page"]),
                        rect=tuple(float(v) for v in item["rect"]),  # type: ignore[arg-type]
                        image=str(item.get("image", "")),
                        text=str(item.get("text", "")),
                        style=str(item.get("style", "note")),
                        visible=bool(item.get("visible", True)),
                        created_at=str(item.get("created_at", "")),
                    )
                )
            except Exception:
                log.warning("跳过损坏的便签记录：%s", item)
        return notes

    def save(self, pdf_path: str | Path, notes: list[Note]) -> None:
        self._ensure()
        payload = {
            "pdf": str(Path(pdf_path)),
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "notes": [asdict(note) for note in notes],
        }
        self.json_path(pdf_path).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    # ---------------------------------------------------------- 增删改
    def add(self, pdf_path: str | Path, note: Note) -> list[Note]:
        notes = self.load(pdf_path)
        notes.append(note)
        self.save(pdf_path, notes)
        return notes

    def remove(self, pdf_path: str | Path, note_id: str) -> list[Note]:
        notes = [n for n in self.load(pdf_path) if n.note_id != note_id]
        self.save(pdf_path, notes)
        return notes

    def set_visible(self, pdf_path: str | Path, note_id: str, visible: bool) -> list[Note]:
        notes = self.load(pdf_path)
        for note in notes:
            if note.note_id == note_id:
                note.visible = visible
        self.save(pdf_path, notes)
        return notes

    def update_rect(
        self, pdf_path: str | Path, note_id: str, rect: tuple[float, float, float, float]
    ) -> list[Note]:
        notes = self.load(pdf_path)
        for note in notes:
            if note.note_id == note_id:
                note.rect = rect
        self.save(pdf_path, notes)
        return notes

    def counts(self, pdf_path: str | Path) -> tuple[int, int]:
        notes = self.load(pdf_path)
        visible = sum(1 for n in notes if n.visible)
        return len(notes), visible


_store: NoteStore | None = None


def get_store() -> NoteStore:
    global _store
    if _store is None:
        _store = NoteStore()
    return _store
