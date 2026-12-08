"""页面项：占位、渲染、缓存与释放。

坐标约定（很重要，见 docs/reader-spec.md §11）：
- 场景坐标 = PDF 点（1pt = 1/72 inch），每个 PageItem 的局部原点在**页面左上角**，
  与 Qt 一致，所以这里可以放心用 `x()/y()/width()/height()`。
- 只有写进 notes.json 的矩形才用 PDF 左下原点，转换集中在 `to_pdf_rect()` / `pdf_rect_to_local()`。

渲染后端（pdfium 串行、LCD 文字、选区渲染）在 renderer.py，这里重新导出以保持旧的导入路径。
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

from .highlight_item import HighlightLayer
from .renderer import (  # noqa: F401  重新导出
    MAX_RENDER_SCALE,
    MIN_RENDER_SCALE,
    PDFIUM_LOCK,
    REGION_DPI,
    REGION_PAD,
    PageRenderer,
    read_page_sizes,
    render_region,
)

log = logging.getLogger(__name__)

PAGE_BG = QColor("#FFFFFF")
PAGE_BORDER = QColor("#E8DFCC")
PAGE_HINT = QColor("#9A8F7B")


class PageItem(QGraphicsObject):
    """一页的显示单元：没有位图时画占位白纸，有位图时贴位图。"""

    def __init__(
        self,
        page_index: int,
        width: float,
        height: float,
        parent: QGraphicsItem | None = None,
    ) -> None:
        super().__init__(parent)
        self._index = page_index
        self._width = max(1.0, float(width))
        self._height = max(1.0, float(height))
        self._pixmap: QPixmap | None = None
        self._render_scale = 0.0
        self._request_id = -1
        self._message = ""
        self._highlights: HighlightLayer | None = None
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setZValue(0.0)

    # ---------------------------------------------------------- 几何
    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(0.0, 0.0, self._width, self._height)

    @property
    def page_index(self) -> int:
        return self._index

    @property
    def page_width(self) -> float:
        return self._width

    @property
    def page_height(self) -> float:
        return self._height

    def to_pdf_rect(self, local: QRectF) -> tuple[float, float, float, float]:
        """局部矩形（左上原点）-> notes.json 的 PDF 矩形（左下原点）。"""
        left = local.x()
        right = local.x() + local.width()
        bottom = self._height - (local.y() + local.height())
        top = self._height - local.y()
        return (left, bottom, right, top)

    def pdf_rect_to_local(
        self, rect: tuple[float, float, float, float], width: float | None = None
    ) -> QRectF:
        """notes.json 的 PDF 矩形 -> 局部矩形；高度按调用方给的内容高度。"""
        left, bottom, right, top = rect
        local_width = (right - left) if width is None else width
        local_height = top - bottom
        return QRectF(left, self._height - top, local_width, local_height)

    # ---------------------------------------------------------- 渲染状态
    def needs_render(self, scale: float) -> bool:
        if self._pixmap is None or self._render_scale <= 0:
            return True
        if scale > self._render_scale * 1.25:  # 放大后需要更清晰的图
            return True
        if self._render_scale > scale * 2.5:  # 缩得太小，重渲染以省内存
            return True
        return False

    def begin_render(self, request_id: int, scale: float) -> None:
        self._request_id = request_id
        if self._pixmap is None and not self._message:
            self._message = f"第 {self._index + 1} 页"
            self.update()

    def accept_image(self, request_id: int, image: object, scale: float) -> None:
        if request_id != self._request_id:
            return  # 过期结果
        if not isinstance(image, QImage) or image.isNull():
            return
        self._pixmap = QPixmap.fromImage(image)
        self._render_scale = scale
        self._message = ""
        self.update()

    def release(self) -> None:
        if self._pixmap is None and not self._message:
            return
        self._pixmap = None
        self._render_scale = 0.0
        self._request_id = -1
        self._message = f"第 {self._index + 1} 页"
        self.update()

    def set_message(self, message: str) -> None:
        self._message = message
        self._pixmap = None
        self.update()

    @property
    def has_bitmap(self) -> bool:
        return self._pixmap is not None

    @property
    def highlights(self) -> HighlightLayer:
        """荧光笔图层，首次访问时创建（提高的前景/文本层），不参与页面渲染队列。"""
        if self._highlights is None:
            self._highlights = HighlightLayer(self)
        return self._highlights

    @property
    def highlights_or_none(self) -> HighlightLayer | None:
        return self._highlights

    @property
    def render_scale(self) -> float:
        """当前位图的渲染倍率；没有位图时为 0。"""
        return self._render_scale

    # ---------------------------------------------------------- 绘制
    def _paint_pixel_aligned(self, painter: QPainter, rect: QRectF) -> bool:
        """位图尺寸与屏幕物理像素一致时，按整数像素 1:1 贴图。

        页面在场景里的起点和宽高几乎总是小数像素，直接缩放贴图会触发双线性
        插值，把 1px 的细笔画抹成两像素灰边（发糊的主因）。这里把起点吸附到整数物理像素，
        关掉插值。缩放过渡期或离屏缩略图尺寸不匹配时返回 False，走平滑缩放。
        """
        pixmap = self._pixmap
        if pixmap is None:
            return False
        world = painter.worldTransform()
        if (
            abs(world.m12()) > 1e-6
            or abs(world.m21()) > 1e-6
            or world.m11() <= 0
            or world.m22() <= 0
        ):
            return False
        device = painter.device()
        dpr = float(device.devicePixelRatioF()) if device is not None else 1.0
        dpr = max(1.0, dpr)
        phys_w = rect.width() * world.m11() * dpr
        phys_h = rect.height() * world.m22() * dpr
        if abs(pixmap.width() - phys_w) > 1.5 or abs(pixmap.height() - phys_h) > 1.5:
            return False

        origin = world.map(QPointF(0.0, 0.0))
        left = round(origin.x() * dpr) / dpr
        top = round(origin.y() * dpr) / dpr
        painter.save()
        painter.setWorldTransform(QTransform(), False)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
        painter.drawPixmap(
            QRectF(left, top, pixmap.width() / dpr, pixmap.height() / dpr),
            pixmap,
            QRectF(0.0, 0.0, float(pixmap.width()), float(pixmap.height())),
        )
        painter.restore()
        return True

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self._pixmap is not None and not self._pixmap.isNull():
            if not self._paint_pixel_aligned(painter, rect):
                painter.drawPixmap(rect, self._pixmap, QRectF(self._pixmap.rect()))
            painter.setPen(QPen(PAGE_BORDER, 1.0))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))
            return

        painter.fillRect(rect, PAGE_BG)
        painter.setPen(QPen(PAGE_BORDER, 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

        if self._message:
            painter.setPen(PAGE_HINT)
            font = painter.font()
            font.setPointSizeF(9.0)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._message)
