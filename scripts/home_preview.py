"""主界面离屏预览：用假数据渲染论文库与空状态，输出到 sample_output/。

用法：
    set QT_QPA_PLATFORM=offscreen && python scripts/home_preview.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_TMP = Path(tempfile.mkdtemp(prefix="pt_home_"))
os.environ["APPDATA"] = str(_TMP)
os.environ["PAPERTRANSLATOR_HOME"] = str(_TMP / "PaperTranslator")

from PySide6.QtWidgets import QApplication

import app.home as home_mod
from app.config import AppConfig
from app.library import PaperEntry
from app.ui_theme import BASE_QSS, WINDOW_QSS

OUT = ROOT / "sample_output"

SAMPLES = [
    ("Learning Transferable Visual Models From Natural Language Supervision", 12, 10),
    ("Attention Is All You Need", 18, 60 * 20),
    ("Deep Residual Learning for Image Recognition", 8, 60 * 24 * 3),
    ("BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding", 5, 60 * 24 * 5),
    ("Generative Adversarial Nets", 0, 60 * 24 * 9),
    ("An Image is Worth 16x16 Words: Transformers for Image Recognition at Scale", 3, 60 * 24 * 15),
]


def fake_entries() -> list[PaperEntry]:
    now = datetime.now()
    return [
        PaperEntry(
            path=Path("D:/Papers") / f"{title}.pdf",
            note_count=notes,
            opened_at=now - timedelta(minutes=minutes),
        )
        for title, notes, minutes in SAMPLES
    ]


def main() -> None:
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(BASE_QSS + WINDOW_QSS)
    OUT.mkdir(exist_ok=True)

    cfg = AppConfig()
    cfg.library.dirs = ["D:/Papers"]

    home_mod.scan_papers = lambda *_a, **_k: fake_entries()
    win = home_mod.HomeWindow(cfg)
    win.show()
    app.processEvents()
    win._list.setCurrentRow(2)
    win.grab().save(str(OUT / "home_preview.png"))

    win._search.setText("zzz")
    app.processEvents()
    win.grab().save(str(OUT / "home_nomatch_preview.png"))

    win._search.clear()
    home_mod.scan_papers = lambda *_a, **_k: []
    win.refresh()
    app.processEvents()
    win.grab().save(str(OUT / "home_empty_preview.png"))
    print("done", OUT)


if __name__ == "__main__":
    main()
