"""把中文译文以图片形式贴回 PDF。

为什么用图片而不是直接写文字：
- PDF 里写 CJK 需要字体嵌入、子集化、CID 编码，坑极多，跨阅读器还容易出豆腐块；
- 渲染成图片后所见即所得，Edge / Acrobat / WPS 显示完全一致；
- 代价是文字不可选中、体积略增，对「读懂论文」这个场景可以接受。

坐标约定：rect 为 PDF 页面坐标（pt），原点左下，与 reportlab 一致。
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .pdf_locator import PdfLocation

log = logging.getLogger(__name__)

FONT_CANDIDATES: tuple[str, ...] = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
)

TEXT_COLOR = (30, 32, 38)
BG_COLOR = (255, 255, 255)
PADDING_PT = 2.0


@dataclass
class PatchResult:
    output_path: Path
    page_index: int
    rect: tuple[float, float, float, float]
    font_size_pt: float
    line_count: int
    dpi: int


def find_chinese_font() -> str:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise FileNotFoundError("系统中找不到可用的中文字体（msyh.ttc / simhei.ttf 等）")


def _wrap_text(text: str, font: ImageFont.FreeTypeFont, max_width: float, draw: ImageDraw.ImageDraw) -> list[str]:
    """逐字累加测宽；英文尽量在空格处断，避免把单词劈开。"""
    lines: list[str] = []
    for paragraph in (text or "").split("\n"):
        paragraph = paragraph.rstrip()
        if not paragraph.strip():
            lines.append("")
            continue

        current = ""
        for char in paragraph:
            candidate = current + char
            if draw.textlength(candidate, font=font) <= max_width or not current:
                current = candidate
                continue

            if char in "，。、；：！？）」』%】" and current:
                # 中文标点不允许出现在行首，允许轻微超宽
                current = candidate
                continue

            space_index = current.rfind(" ")
            if char.isascii() and space_index > len(current) * 0.45:
                lines.append(current[:space_index])
                current = current[space_index + 1 :] + char
            else:
                lines.append(current)
                current = char

        if current:
            lines.append(current)
    return lines


def render_translation_image(
    text: str,
    width_pt: float,
    height_pt: float,
    dpi: int = 300,
    font_size_pt: float | None = None,
    bg: tuple[int, int, int] = BG_COLOR,
    fg: tuple[int, int, int] = TEXT_COLOR,
) -> tuple[Image.Image, float, int]:
    """把译文渲染成与 bbox 等尺寸的图片，返回 (image, 实际字号, 行数)。"""
    scale = dpi / 72.0
    width_px = max(8, int(round(width_pt * scale)))
    height_px = max(8, int(round(height_pt * scale)))
    padding = max(1, int(round(PADDING_PT * scale)))
    usable_w = max(4, width_px - padding * 2)
    usable_h = max(4, height_px - padding * 2)

    font_path = find_chinese_font()
    image = Image.new("RGB", (width_px, height_px), bg)
    draw = ImageDraw.Draw(image)

    # 从「bbox 短边的一半」开始按 0.88 递减，找到第一个能完整放下的字号。
    # 直接用 height*0.72 起步会得到荒谬的大字号（bbox 矮时尤其明显）。
    start_pt = float(font_size_pt) if font_size_pt else max(8.0, min(width_pt, height_pt) * 0.5)
    candidates: list[float] = []
    size = start_pt
    while size >= 4.5:
        candidates.append(size)
        size *= 0.88

    chosen_size = candidates[-1] if candidates else 4.5
    chosen_lines: list[str] = []
    chosen_line_height = 0.0
    truncated = False

    for candidate in candidates:
        try:
            font = ImageFont.truetype(font_path, max(6, int(round(candidate * scale))), index=0)
        except Exception as exc:
            log.error("加载字体失败：%s", exc)
            raise
        lines = _wrap_text(text, font, usable_w, draw)
        line_height = candidate * scale * 1.42
        chosen_size = candidate
        chosen_lines = lines
        chosen_line_height = line_height
        if len(lines) * line_height <= usable_h:
            break

    try:
        font = ImageFont.truetype(font_path, max(6, int(round(chosen_size * scale))), index=0)
    except Exception:
        font = ImageFont.load_default()

    y = padding
    drawn = 0
    for line in chosen_lines:
        if y + chosen_line_height > height_px - padding + 1:
            truncated = True
            break
        draw.text((padding, y), line, font=font, fill=fg)
        y += chosen_line_height
        drawn += 1

    if truncated:
        log.warning("译文超出 bbox，已截断（%d/%d 行）", drawn, len(chosen_lines))

    return image, chosen_size, drawn


def expand_rect(
    rect: tuple[float, float, float, float],
    page_size: tuple[float, float],
    margin: float = 1.5,
) -> tuple[float, float, float, float]:
    """向外扩一点，避免白底与原文之间出现切边。"""
    left, bottom, right, top = rect
    return (
        max(0.0, left - margin),
        max(0.0, bottom - margin),
        min(page_size[0], right + margin),
        min(page_size[1], top + margin),
    )


def build_overlay(
    image: Image.Image,
    rect: tuple[float, float, float, float],
    page_size: tuple[float, float],
) -> bytes:
    """生成与目标页等尺寸的 overlay PDF，按 rect 贴图。"""
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=page_size)
    left, bottom, right, top = rect
    width = max(1.0, right - left)
    height = max(1.0, top - bottom)
    pdf.drawImage(
        ImageReader(image),
        left,
        bottom,
        width=width,
        height=height,
        mask=None,
        preserveAspectRatio=False,
    )
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def default_output_path(pdf_path: str | Path) -> Path:
    source = Path(pdf_path)
    return source.with_name(f"{source.stem}_zh.pdf")


def patch_pdf(
    location: PdfLocation,
    text: str,
    output_path: str | Path | None = None,
    dpi: int = 300,
) -> PatchResult:
    """把译文贴到 PDF 指定页的指定矩形，另存为新文件，绝不修改原文件。"""
    from pypdf import PdfReader, PdfWriter

    if not text.strip():
        raise ValueError("译文为空，无法写回")

    source = Path(location.path)
    target = Path(output_path) if output_path else default_output_path(source)
    if target.resolve() == source.resolve():
        raise ValueError("输出路径不能与原文件相同")

    rect = expand_rect(location.rect, location.page_size, margin=1.5)
    image, font_size, line_count = render_translation_image(
        text, rect[2] - rect[0], rect[3] - rect[1], dpi=dpi
    )
    overlay_bytes = build_overlay(image, rect, location.page_size)

    # pypdf 7 起，merge 的页面必须先 attach 到 writer，否则 replace_contents 会拒绝执行
    writer = PdfWriter(clone_from=str(source))
    page_total = len(writer.pages)
    if not 0 <= location.page_index < page_total:
        raise IndexError(f"页码超出范围：{location.page_index}，共 {page_total} 页")

    overlay_reader = PdfReader(io.BytesIO(overlay_bytes))
    writer.add_page(overlay_reader.pages[0])
    overlay_index = len(writer.pages) - 1

    page = writer.pages[location.page_index]
    rotation = int(getattr(page, "rotation", 0) or 0)
    if rotation:
        log.warning("第 %d 页存在旋转 %s°，叠加位置可能不精确", location.page_index + 1, rotation)

    page.merge_page(writer.pages[overlay_index])
    del writer.pages[overlay_index]

    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as handle:
        writer.write(handle)

    log.info(
        "已写回 PDF：%s 第 %d 页，字号 %.1fpt，%d 行",
        target,
        location.page_index + 1,
        font_size,
        line_count,
    )
    return PatchResult(
        output_path=target,
        page_index=location.page_index,
        rect=location.rect,
        font_size_pt=font_size,
        line_count=line_count,
        dpi=dpi,
    )


def render_page(pdf_path: str | Path, page_index: int, dpi: float = 100.0) -> Image.Image:
    """渲染一页，自检与预览用。"""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(pdf_path))
    try:
        page = document[page_index]
        return page.render(scale=dpi / 72.0).to_pil().convert("RGB")
    finally:
        document.close()
