"""离线验证便签注释：添加 -> 隐藏 -> 删除，检查 PDF 里的注释数量。

用法：
    python scripts/notes_test.py
产物：
    sample_output/notes_2.pdf   两条便签
    sample_output/notes_1.pdf   隐藏一条后
    sample_output/notes_hidden.png  渲染检查
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from pypdf import PdfReader  # noqa: E402

from app.notes import Note  # noqa: E402
from app.pdf_patch import build_annotated_pdf, render_page, render_translation_image  # noqa: E402

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
OUT = ROOT / "sample_output"

TEXT_A = "我们提出了一种名为 CLIP 的神经网络，它从自然语言监督中学习可迁移的视觉表征。"
TEXT_B = "该方法在超过 30 个现有计算机视觉数据集上进行基准测试，展现出很强的零样本迁移能力。"


def count_annots(pdf_path: Path) -> list[int]:
    reader = PdfReader(str(pdf_path))
    counts = []
    for page in reader.pages:
        annots = page.get("/Annots")
        if annots is None:
            counts.append(0)
        else:
            counts.append(len(annots.get_object()))
    return counts


def main() -> int:
    if not PDF.exists():
        print("缺少测试 PDF")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="notes_"))

    image_a, _fs, _ln = render_translation_image(TEXT_A, 200, 110, dpi=250, style="note")
    image_b, _fs, _ln = render_translation_image(TEXT_B, 220, 120, dpi=250, style="mini")
    png_a = tmp / "note_a.png"
    png_b = tmp / "note_b.png"
    image_a.save(png_a)
    image_b.save(png_b)

    note_a = Note("test-a", 0, (330.0, 300.0, 530.0, 410.0), str(png_a), TEXT_A, "note")
    note_b = Note("test-b", 1, (80.0, 500.0, 300.0, 620.0), str(png_b), TEXT_B, "mini")

    # 原 PDF 自带链接注释，所以用「比基线多几条」来判断
    base = count_annots(PDF)
    print(f"原文件自带注释：第1页 {base[0]} 条，第2页 {base[1]} 条")

    def delta(counts: list[int]) -> tuple[int, int]:
        return counts[0] - base[0], counts[1] - base[1]

    print("[1/4] 两条便签")
    two = build_annotated_pdf(PDF, [note_a, note_b], OUT / "notes_2.pdf")
    diff = delta(count_annots(two))
    print(f"  新增：第1页 {diff[0]} 条，第2页 {diff[1]} 条")
    if diff != (1, 1):
        failures.append(f"两条便签的新增注释数不对：{diff}")

    print("[2/4] 隐藏第 2 条")
    note_b.visible = False
    one = build_annotated_pdf(PDF, [note_a, note_b], OUT / "notes_1.pdf")
    diff = delta(count_annots(one))
    print(f"  新增：第1页 {diff[0]} 条，第2页 {diff[1]} 条")
    if diff != (1, 0):
        failures.append(f"隐藏后新增注释数不对：{diff}")

    print("[3/4] 取消隐藏")
    note_b.visible = True
    back = build_annotated_pdf(PDF, [note_a, note_b], OUT / "notes_back.pdf")
    diff = delta(count_annots(back))
    print(f"  新增：第1页 {diff[0]} 条，第2页 {diff[1]} 条")
    if diff != (1, 1):
        failures.append(f"取消隐藏失败：{diff}")

    print("[4/4] 删除一条")
    only = build_annotated_pdf(PDF, [note_a], OUT / "notes_only_a.pdf")
    diff = delta(count_annots(only))
    print(f"  新增：第1页 {diff[0]} 条，第2页 {diff[1]} 条")
    if diff != (1, 0):
        failures.append(f"删除便签失败：{diff}")

    render_page(one, 0, 110).save(OUT / "notes_hidden.png")
    print(f"  渲染图：{OUT / 'notes_hidden.png'}")

    # 页数必须始终与原始一致
    src_pages = len(PdfReader(str(PDF)).pages)
    for name in ("notes_2.pdf", "notes_1.pdf", "notes_back.pdf", "notes_only_a.pdf"):
        pages = len(PdfReader(str(OUT / name)).pages)
        if pages != src_pages:
            failures.append(f"{name} 页数不一致：{pages} != {src_pages}")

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
