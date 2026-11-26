"""PDF 定位：从截图找到它在哪份 PDF 的哪一页、哪个矩形。

两条路：
1. 文本层匹配（首选）：PDF 有文字层时，用 OCR 文本模糊匹配页面文本，
   再用 pypdfium2 的字符框求出精确矩形，精度高、速度快；
2. 模板匹配（兜底）：扫描版没有文字层，就把各页渲染成缩略图做多尺度匹配，
   命中后再用高 DPI 精修。

坐标约定：本模块统一返回 PDF 页面坐标（单位 pt，原点左下），与 reportlab 一致。
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pypdfium2 as pdfium

log = logging.getLogger(__name__)

_PDF_NAME_RE = re.compile(r"([^\\/:*?\"<>|]+\.pdf)", re.IGNORECASE)


@dataclass
class PdfLocation:
    path: str
    page_index: int
    rect: tuple[float, float, float, float]  # left, bottom, right, top（pt，左下原点）
    page_size: tuple[float, float]  # width, height（pt）
    confidence: float
    method: str  # text / template

    @property
    def width(self) -> float:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> float:
        return self.rect[3] - self.rect[1]


# ---------------------------------------------------------------- 找文件


def guess_pdf_name(window_title: str) -> str:
    """从窗口标题里抽 PDF 文件名。Edge 的标题通常是「文件名.pdf - Microsoft Edge」。"""
    if not window_title:
        return ""
    matches = _PDF_NAME_RE.findall(window_title)
    if not matches:
        return ""
    return matches[-1].strip()


def find_pdf(name: str, directories: list[str]) -> Path | None:
    if not name:
        return None
    for raw in directories:
        root = Path(raw).expanduser()
        if not root.exists():
            continue
        direct = root / name
        if direct.is_file():
            return direct
        try:
            for candidate in root.rglob(name):
                if candidate.is_file():
                    return candidate
        except Exception as exc:
            log.warning("搜索目录失败 %s：%s", root, exc)
    return None


# ---------------------------------------------------------------- 文本层定位


def _clean_text(text: str) -> str:
    """清掉 PDF 文本层里常见的解码残渣，否则会污染模糊匹配分数。"""
    if not text:
        return ""
    for bad in ("\ufffe", "\ufffd", "\x00"):
        text = text.replace(bad, "")
    return text


def _page_text(textpage) -> str:
    try:
        return _clean_text(textpage.get_text_range() or "")
    except Exception:
        return ""


def _union_charbox(textpage, start: int, end: int, count: int) -> tuple[float, float, float, float] | None:
    boxes: list[tuple[float, float, float, float]] = []
    for index in range(max(0, start), min(end, count)):
        try:
            left, bottom, right, top = textpage.get_charbox(index, loose=True)
        except Exception:
            continue
        if right - left > 0.5 and top - bottom > 0.5:
            boxes.append((float(left), float(bottom), float(right), float(top)))
    if not boxes:
        return None
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def locate_by_text(
    pdf_path: str,
    ocr_text: str,
    min_score: float = 62.0,
) -> PdfLocation | None:
    """在 PDF 文本层里定位 OCR 文本对应的页面与矩形。"""
    from rapidfuzz import fuzz

    raw_text = ocr_text or ""
    needle = " ".join(raw_text.split())
    if len(needle) < 12:
        return None

    try:
        document = pdfium.PdfDocument(pdf_path)
    except Exception as exc:
        log.error("打开 PDF 失败：%s", exc)
        return None

    best: tuple[float, int, str] | None = None
    try:
        for page_index in range(len(document)):
            page = document[page_index]
            textpage = page.get_textpage()
            try:
                text = _page_text(textpage)
            finally:
                textpage.close()
            if not text.strip():
                continue
            haystack = " ".join(text.split())
            score = float(fuzz.partial_ratio(needle, haystack, score_cutoff=0))
            if best is None or score > best[0]:
                best = (score, page_index, haystack)
            if score >= 96:
                break
    finally:
        document.close()

    if best is None or best[0] < min_score:
        log.info("文本层未命中（最高分 %.1f）", best[0] if best else 0.0)
        return None

    score, page_index, _ = best
    return _refine_by_text(pdf_path, page_index, raw_text, score)


def _refine_by_text(pdf_path: str, page_index: int, ocr_text: str, score: float) -> PdfLocation | None:
    from rapidfuzz import fuzz

    document = pdfium.PdfDocument(pdf_path)
    try:
        page = document[page_index]
        page_width, page_height = page.get_size()
        textpage = page.get_textpage()
        try:
            count = int(textpage.count_chars())
            text = _page_text(textpage)
            if not text.strip():
                return None

            # 先把 OCR 文本按行拆开，逐行在页面文本里找位置，最后取并集
            normalized = " ".join(ocr_text.split())
            raw_lines = [line.strip() for line in ocr_text.splitlines() if line.strip()]
            if not raw_lines:
                raw_lines = [normalized] if normalized else []
            if not raw_lines:
                return None

            rects = []
            for line in raw_lines[:10]:
                if len(line) < 3:
                    continue
                alignment = fuzz.partial_ratio_alignment(line, text, score_cutoff=55)
                if alignment is None:
                    continue
                box = _union_charbox(
                    textpage, int(alignment.dest_start), int(alignment.dest_end), count
                )
                if box is not None:
                    rects.append(box)

            if not rects:
                alignment = fuzz.partial_ratio_alignment(normalized, text, score_cutoff=45)
                if alignment is not None:
                    box = _union_charbox(
                        textpage, int(alignment.dest_start), int(alignment.dest_end), count
                    )
                    if box is not None:
                        rects.append(box)

            if not rects:
                return None

            rect = (
                min(r[0] for r in rects),
                min(r[1] for r in rects),
                max(r[2] for r in rects),
                max(r[3] for r in rects),
            )
            return PdfLocation(
                path=pdf_path,
                page_index=page_index,
                rect=rect,
                page_size=(float(page_width), float(page_height)),
                confidence=score / 100.0,
                method="text",
            )
        finally:
            textpage.close()
    finally:
        document.close()


# ---------------------------------------------------------------- 模板匹配兜底


def _render_gray(page, dpi: float) -> np.ndarray:
    import cv2

    bitmap = page.render(scale=dpi / 72.0)
    pil = bitmap.to_pil()
    array = np.asarray(pil.convert("RGB"))
    return cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)


def locate_by_template(
    pdf_path: str,
    screenshot_rgb: np.ndarray,
    coarse_dpi: float = 36.0,
    fine_dpi: float = 150.0,
    min_score: float = 0.42,
) -> PdfLocation | None:
    """扫描版兜底：多尺度模板匹配找页，再用高 DPI 精修坐标。"""
    try:
        import cv2
    except Exception as exc:
        log.error("缺少 cv2，无法模板匹配：%s", exc)
        return None

    needle = cv2.cvtColor(screenshot_rgb, cv2.COLOR_RGB2GRAY)
    if needle.shape[0] < 24 or needle.shape[1] < 24:
        return None

    scales = (0.35, 0.45, 0.55, 0.7, 0.85, 1.0, 1.2, 1.45, 1.75)
    best: tuple[float, int, float, int, int] | None = None

    document = pdfium.PdfDocument(pdf_path)
    try:
        for page_index in range(len(document)):
            page_gray = _render_gray(document[page_index], coarse_dpi)
            page_h, page_w = page_gray.shape
            for scale in scales:
                scaled = cv2.resize(
                    needle,
                    (max(1, int(needle.shape[1] * scale)), max(1, int(needle.shape[0] * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                if scaled.shape[0] > page_h or scaled.shape[1] > page_w:
                    continue
                result = cv2.matchTemplate(page_gray, scaled, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, max_loc = cv2.minMaxLoc(result)
                if best is None or max_val > best[0]:
                    best = (float(max_val), page_index, scale, int(max_loc[0]), int(max_loc[1]))
            if best is not None and best[0] >= 0.92:
                break
    finally:
        document.close()

    if best is None or best[0] < min_score:
        log.info("模板匹配未命中（最高 %.2f）", best[0] if best else 0.0)
        return None

    coarse_score, page_index, _scale, _, _ = best
    return _refine_by_template(pdf_path, page_index, screenshot_rgb, coarse_score, fine_dpi)


def _refine_by_template(
    pdf_path: str, page_index: int, screenshot_rgb: np.ndarray, score: float, fine_dpi: float
) -> PdfLocation | None:
    import cv2

    needle = cv2.cvtColor(screenshot_rgb, cv2.COLOR_RGB2GRAY)
    document = pdfium.PdfDocument(pdf_path)
    try:
        page = document[page_index]
        page_width, page_height = page.get_size()
        page_gray = _render_gray(page, fine_dpi)
        page_h, page_w = page_gray.shape

        candidate_scales = np.linspace(0.2, 2.2, 41)
        best: tuple[float, float, int, int] | None = None
        for scale in candidate_scales:
            scaled = cv2.resize(
                needle,
                (max(1, int(needle.shape[1] * scale)), max(1, int(needle.shape[0] * scale))),
                interpolation=cv2.INTER_AREA,
            )
            if scaled.shape[0] > page_h or scaled.shape[1] > page_w:
                continue
            result = cv2.matchTemplate(page_gray, scaled, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(result)
            if best is None or max_val > best[0]:
                best = (float(max_val), float(scale), int(max_loc[0]), int(max_loc[1]))

        if best is None:
            return None

        fine_score, scale, x, y = best
        template_w = needle.shape[1] * scale
        template_h = needle.shape[0] * scale

        # 像素 -> PDF 点（左下原点）
        k = fine_dpi / 72.0
        left = x / k
        right = (x + template_w) / k
        top = page_height - (y / k)
        bottom = page_height - ((y + template_h) / k)

        return PdfLocation(
            path=pdf_path,
            page_index=page_index,
            rect=(float(left), float(bottom), float(right), float(top)),
            page_size=(float(page_width), float(page_height)),
            confidence=max(score, fine_score),
            method="template",
        )
    finally:
        document.close()


# ---------------------------------------------------------------- 统一入口


def locate(
    pdf_path: str,
    ocr_text: str,
    screenshot_rgb: np.ndarray,
) -> PdfLocation | None:
    location = locate_by_text(pdf_path, ocr_text)
    if location is not None:
        return location
    log.info("文本层定位失败，尝试模板匹配")
    return locate_by_template(pdf_path, screenshot_rgb)


def page_count(pdf_path: str) -> int:
    try:
        document = pdfium.PdfDocument(pdf_path)
        try:
            return len(document)
        finally:
            document.close()
    except Exception:
        return 0


def render_page_thumbnail(pdf_path: str, page_index: int, dpi: float = 70.0):
    """给 UI 用的缩略图（PIL Image）。"""
    document = pdfium.PdfDocument(pdf_path)
    try:
        page = document[page_index]
        return page.render(scale=dpi / 72.0).to_pil()
    finally:
        document.close()
