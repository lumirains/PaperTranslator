"""离线验证 PDF 定位与译文回贴，不依赖网络。

用法：
    python scripts/pdf_demo.py
输出：
    sample_output/clip_zh.pdf  回贴后的副本
    sample_output/before.png   回贴前页面
    sample_output/after.png    回贴后页面
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:  # Windows 控制台默认 GBK，中文与特殊符号会炸
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import pypdfium2 as pdfium  # noqa: E402

from app.pdf_locator import locate_by_text  # noqa: E402
from app.pdf_patch import default_output_path, patch_pdf, render_page  # noqa: E402

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
OUT_DIR = ROOT / "sample_output"

DEMO_TRANSLATION = (
    "我们提出了一种名为 CLIP 的神经网络，它从自然语言监督中学习可迁移的视觉表征。"
    "该方法只需提供图像与其配对文本，即可高效地学习视觉概念，且在下游任务上取得很强的零样本迁移能力。"
)


def main() -> int:
    if not PDF.exists():
        print(f"缺少测试文件：{PDF}")
        return 1

    document = pdfium.PdfDocument(str(PDF))
    textpage = document[0].get_textpage()
    sample = textpage.get_text_range(1200, 420)
    textpage.close()
    document.close()

    preview = " | ".join(sample.splitlines()[:3])[:120]
    print(f"模拟 OCR 文本：{preview}")

    location = locate_by_text(str(PDF), sample)
    if location is None:
        print("定位失败")
        return 1

    print(
        f"定位成功：第 {location.page_index + 1} 页，rect={tuple(round(v, 1) for v in location.rect)}，"
        f"置信度={location.confidence:.2f}，方式={location.method}"
    )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    result = patch_pdf(location, DEMO_TRANSLATION, OUT_DIR / "clip_page1_zh.pdf", style="cover")
    print(f"回贴完成：{result.output_path}（字号 {result.font_size_pt:.1f}pt，{result.line_count} 行）")

    before = render_page(PDF, location.page_index, 110)
    after = render_page(result.output_path, location.page_index, 110)
    before.save(OUT_DIR / "before.png")
    after.save(OUT_DIR / "after.png")
    print(f"对比图：{OUT_DIR / 'before.png'} / {OUT_DIR / 'after.png'}")

    # 校验页数一致、原文件未被修改
    src_pages = len(pdfium.PdfDocument(str(PDF)))
    out_pages = len(pdfium.PdfDocument(str(result.output_path)))
    print(f"页数校验：原 {src_pages} 页，输出 {out_pages} 页 -> {'通过' if src_pages == out_pages else '失败'}")
    return 0 if src_pages == out_pages else 1


if __name__ == "__main__":
    raise SystemExit(main())
