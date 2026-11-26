"""离线自检：验证 OCR -> 定位 -> 译文回贴 的完整链路，全程不联网。

用法：
    python scripts/selftest.py
产物：
    sample_output/selftest_patch.pdf
    sample_output/selftest_rect.png   被裁出的模拟截图
    sample_output/selftest_after.png  回贴后的页面
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import numpy as np  # noqa: E402
import pypdfium2 as pdfium  # noqa: E402
from PIL import Image  # noqa: E402

from app.ocr_engine import _to_lines, build_text  # noqa: E402
from app.pdf_locator import locate_by_template, locate_by_text  # noqa: E402
from app.pdf_patch import patch_pdf, render_page  # noqa: E402

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
OUT = ROOT / "sample_output"

# 摘要左栏的一段，PDF 点坐标（左下原点）
TARGET = (72.0, 246.0, 278.0, 375.0)

TRANSLATION = (
    "当前最先进的计算机视觉系统，通常是在固定的预设目标类别集合上训练，用于预测图像标签。"
    "这种受限的监督形式限制了它们的通用性与可用性，因为要指定其他任何视觉概念，都需要额外的人工标注数据。"
    "直接从原始文本中学习图像表征，是获得更广泛监督来源的一条有前景的替代路径。"
)


def crop_region(pdf_path: Path, page_index: int, rect: tuple[float, float, float, float], dpi: float = 150.0):
    document = pdfium.PdfDocument(str(pdf_path))
    try:
        page = document[page_index]
        _, page_height = page.get_size()
        scale = dpi / 72.0
        image = np.asarray(page.render(scale=scale).to_pil().convert("RGB"))
        left, bottom, right, top = rect
        x0 = max(0, int(left * scale))
        x1 = min(image.shape[1], int(right * scale))
        y0 = max(0, int((page_height - top) * scale))
        y1 = min(image.shape[0], int((page_height - bottom) * scale))
        return image[y0:y1, x0:x1].copy()
    finally:
        document.close()


def run_ocr(rgb: np.ndarray) -> str:
    from rapidocr import RapidOCR

    engine = RapidOCR(params={"Global.use_cls": False, "Global.log_level": "error"})
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    started = time.perf_counter()
    raw = engine(bgr)
    elapsed = time.perf_counter() - started
    lines = _to_lines(raw)
    text = build_text(lines, rgb.shape[1])
    print(f"  OCR 完成：{len(lines)} 行，{len(text)} 字符，{elapsed * 1000:.0f} ms")
    return text


def main() -> int:
    if not PDF.exists():
        print(f"缺少测试 PDF：{PDF}")
        return 1

    OUT.mkdir(parents=True, exist_ok=True)
    failures: list[str] = []

    print("[1/7] 打开 PDF")
    document = pdfium.PdfDocument(str(PDF))
    pages = len(document)
    document.close()
    print(f"  共 {pages} 页")
    if pages <= 0:
        failures.append("PDF 无法读取")

    print("[2/7] 裁切模拟截图")
    crop = crop_region(PDF, 0, TARGET)
    Image.fromarray(crop).save(OUT / "selftest_rect.png")
    print(f"  尺寸 {crop.shape[1]}x{crop.shape[0]}")
    if crop.size == 0:
        failures.append("模拟截图为空")

    print("[3/7] 本地 OCR")
    ocr_text = run_ocr(crop)
    print(f"  前 80 字：{ocr_text[:80]!r}")
    if len(ocr_text) < 30:
        failures.append("OCR 文本过短")

    print("[4/7] 用 OCR 文本定位 PDF 页面")
    started = time.perf_counter()
    location = locate_by_text(str(PDF), ocr_text)
    elapsed = time.perf_counter() - started
    if location is None:
        print("  文本层定位失败，尝试模板匹配兜底")
        location = locate_by_template(str(PDF), crop)
    if location is None:
        failures.append("定位失败")
        print("  定位失败")
    else:
        print(
            f"  第 {location.page_index + 1} 页，rect={tuple(round(v, 1) for v in location.rect)}，"
            f"置信度 {location.confidence:.2f}，方式 {location.method}，{elapsed * 1000:.0f} ms"
        )
        if location.page_index != 0:
            failures.append(f"页码错误：期望 1，实际 {location.page_index + 1}")
        overlap = _iou(location.rect, TARGET)
        print(f"  与真实区域 IoU：{overlap:.2f}")
        if overlap < 0.4:
            failures.append(f"定位区域偏差过大（IoU {overlap:.2f}）")

    print("[5/7] 回贴译文并校验")
    if location is not None:
        result = patch_pdf(location, TRANSLATION, OUT / "selftest_patch.pdf")
        print(f"  输出：{result.output_path.name}，字号 {result.font_size_pt:.1f}pt，{result.line_count} 行")
        out_doc = pdfium.PdfDocument(str(result.output_path))
        out_pages = len(out_doc)
        out_doc.close()
        if out_pages != pages:
            failures.append(f"页数不一致：{pages} -> {out_pages}")
        render_page(result.output_path, location.page_index, 120).save(OUT / "selftest_after.png")
        print(f"  页数校验：{pages} -> {out_pages}")

    print("[6/7] Mock 翻译与错误提示")
    try:
        from app.config import AppConfig
        from app.translator import ProviderError, build_provider

        mock_cfg = AppConfig()
        mock_cfg.llm.provider = "mock"
        provider = build_provider(mock_cfg)
        mock_text = provider.translate("this is a test")
        print(f"  Mock 译文长度：{len(mock_text)}")
        if not mock_text.strip():
            failures.append("Mock 译文为空")

        bad_cfg = AppConfig()
        bad_cfg.llm.provider = "deepseek"
        bad_cfg.llm.api_key = ""
        try:
            build_provider(bad_cfg)
            failures.append("缺少 Key 时未给出中文提示")
        except ProviderError as exc:
            print(f"  预期提示：{exc}")
    except Exception as exc:
        failures.append(f"翻译层自检异常：{exc}")

    print("[7/7] 存档读写")
    try:
        import tempfile

        import app.storage as storage

        original = storage.HISTORY_PATH
        with tempfile.TemporaryDirectory() as tmp:
            storage.HISTORY_PATH = Path(tmp) / "history.jsonl"
            try:
                storage.append_history({"id": "selftest", "source": "a", "translated": "b"})
                records = storage.iter_history(1)
                if not records or records[0].get("id") != "selftest":
                    failures.append("历史记录读写异常")
                else:
                    print("  历史记录读写正常")
            finally:
                storage.HISTORY_PATH = original
    except Exception as exc:
        failures.append(f"存档自检异常：{exc}")

    print("")
    if failures:
        print("自检未通过：")
        for item in failures:
            print(f"  - {item}")
        return 1

    print("自检全部通过。")
    return 0


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    ix0, iy0 = max(ax0, bx0), max(ay0, by0)
    ix1, iy1 = min(ax1, bx1), min(ay1, by1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = (ax1 - ax0) * (ay1 - ay0)
    area_b = (bx1 - bx0) * (by1 - by0)
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


if __name__ == "__main__":
    raise SystemExit(main())
