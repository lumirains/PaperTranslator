"""荧光笔笔画（sidecar）：与便签同目录的 highlights.json。

坐标用**页面局部坐标**（pt，左上原点），因为荧光笔是画在纸面上的标记，
不锚定文本；PDF 页尺寸固定，所以缩放、重开、改窗口都不会错位。
"""

from __future__ import annotations

import json
import logging
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .notes import existing_sidecar, primary_dir, sidecar_dir

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_stroke_id() -> str:
    return "s_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + secrets.token_hex(2)


@dataclass
class Stroke:
    """一笔荧光笔。

    points 是页面局部坐标（左上原点，pt）；width 也是 pt，与论文正文同坐标系。
    """

    id: str
    page: int
    width: float
    color: str
    points: list[tuple[float, float]]
    created_at: str = field(default_factory=_now)

    @classmethod
    def from_raw(cls, raw: dict) -> "Stroke":
        points = [(float(x), float(y)) for x, y in raw["points"]]
        if not points:
            raise ValueError("笔画没有点")
        return cls(
            id=str(raw["id"]),
            page=max(0, int(raw["page"])),
            width=max(1.0, float(raw.get("width") or 12.0)),
            color=str(raw.get("color") or "#F2C94C"),
            points=points,
            created_at=str(raw.get("created_at") or _now()),
        )

    def to_raw(self) -> dict:
        return asdict(self)


class HighlightStore:
    """按论文读写荧光笔。与 NoteStore 共用回退目录规则。"""

    def __init__(self, pdf_path: str | Path) -> None:
        self._pdf = Path(pdf_path)

    @property
    def directory(self) -> Path:
        return sidecar_dir(self._pdf)

    @property
    def json_path(self) -> Path:
        directory = existing_sidecar(self._pdf)
        return (directory or primary_dir(self._pdf)) / "highlights.json"

    def load(self) -> list[Stroke]:
        path = self.json_path
        if not path.exists():
            return []
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log.error("读取荧光笔失败：%s", exc)
            return []

        strokes: list[Stroke] = []
        for item in raw.get("strokes", []):
            try:
                strokes.append(Stroke.from_raw(item))
            except Exception:
                log.warning("跳过损坏的荧光笔记录：%s", item)
        return strokes

    def save(self, strokes: list[Stroke]) -> Path:
        target = self.json_path
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pdf": str(self._pdf),
            "updated_at": _now(),
            "strokes": [stroke.to_raw() for stroke in strokes],
        }
        target.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return target
