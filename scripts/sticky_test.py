"""离线验证便签渲染与放置器（离屏，不需要鼠标）。

用法：
    set QT_QPA_PLATFORM=offscreen
    python scripts/sticky_test.py
产物：
    sample_output/style_note.png / style_mini.png / style_cover.png
    sample_output/sticky_page.png
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
OUT = ROOT / "sample_output"

TEXT = (
    "我们提出了一种名为 CLIP 的神经网络，它从自然语言监督中学习可迁移的视觉表征。"
    "只需提供图像与其配对文本，即可高效学习视觉概念，并在下游任务上表现出很强的零样本迁移能力。"
)


def main() -> int:
    from PySide6.QtWidgets import QApplication

    from app.pdf_patch import NOTE_STYLES, render_translation_image, render_page
    from app.sticky_note import StickyNoteDialog
    from app.ui_theme import BASE_QSS

    OUT.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []

    # 每次自检都从干净状态开始：清掉这份 PDF 的旧便签与旧产物
    from app.notes import get_store
    from app.pdf_patch import default_output_path

    store = get_store()
    for old in store.load(PDF):
        store.remove(PDF, old.note_id)
        try:
            Path(old.image).unlink(missing_ok=True)
        except Exception:
            pass

    stale = default_output_path(PDF)
    if stale.exists():
        stale.unlink()

    print("[1/4] 三种样式的渲染")
    for style in NOTE_STYLES:
        image, font_size, lines = render_translation_image(
            TEXT, 200.0, 120.0, dpi=150, style=style
        )
        image.save(OUT / f"style_{style}.png")
        print(f"  {style:6s} mode={image.mode} size={image.size} 字号={font_size:.1f} 行数={lines}")
        if lines <= 0:
            failures.append(f"{style} 未渲染出文字")

    print("[2/4] 构造便签对话框")
    app = QApplication(sys.argv)
    app.setStyleSheet(BASE_QSS)

    if not PDF.exists():
        print(f"  缺少 {PDF}，跳过对话框测试")
        return 0 if not failures else 1

    dialog = StickyNoteDialog(PDF, TEXT, page_index=0, initial_rect=None, style="note")
    dialog.show()
    app.processEvents()

    print("[3/4] 便签初始矩形")
    rect = dialog._canvas.note_rect()
    print(f"  {rect.left():.1f}, {rect.bottom():.1f}, {rect.width():.1f} x {rect.height():.1f}")
    if rect.width() < 40 or rect.height() < 30:
        failures.append("初始便签尺寸异常")
    page_w, page_h = dialog._page_size
    if rect.right() > page_w + 1 or rect.top() > page_h + 1:
        failures.append("便签超出页面范围")
    print(f"  页面尺寸 {page_w:.0f} x {page_h:.0f} pt")

    print("[4/4] 写入 PDF")
    dialog._apply()
    if dialog.result_path is None or not dialog.result_path.exists():
        failures.append("未生成输出文件")
        print("  写入失败")
    else:
        print(f"  {dialog.result_path.name}，字号 {dialog.result_font_pt:.1f}pt")
        import pypdfium2 as pdfium

        src_pages = len(pdfium.PdfDocument(str(PDF)))
        out_pages = len(pdfium.PdfDocument(str(dialog.result_path)))
        print(f"  页数 {src_pages} -> {out_pages}")
        if src_pages != out_pages:
            failures.append("页数不一致")
        render_page(dialog.result_path, 0, 110).save(OUT / "sticky_page.png")

    app.quit()
    print("")
    if failures:
        print("便签自检未通过：")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("便签自检通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
