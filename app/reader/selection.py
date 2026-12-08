"""框选矩形与坐标换算。

选区只在单页内有效：起点落在哪一页，矩形就被夹在该页范围内。
坐标系：
- 场景坐标 = PDF 点；
- `rect_local` 是页面局部坐标（左上原点，pt），用来在页面项上画高亮；
- `rect_pdf` 是 notes.json 的坐标（左下原点，left/bottom/right/top），用来渲染与存储。
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGraphicsItem

SELECTION_BORDER = QColor("#A9701F")
SELECTION_FILL = QColor(169, 112, 31, 31)  # 约 12% 陶橙
SELECTION_HANDLE_BG = QColor("#FFFDF7")


@dataclass(frozen=True)
class Selection:
    page_index: int
    rect_local: QRectF
    rect_pdf: tuple[float, float, float, float]

    @property
    def width(self) -> float:
        return self.rect_local.width()

    @property
    def height(self) -> float:
        return self.rect_local.height()


class SelectionOverlay(QGraphicsItem):
    """页面项的子项：跟随页面，不受缩放影响。"""

    def __init__(self, parent: QGraphicsItem) -> None:
        super().__init__(parent)
        self._rect = QRectF()
        self._badge = ""
        self.setZValue(100.0)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def rect(self) -> QRectF:
        return QRectF(self._rect)

    def set_rect(self, rect: QRectF) -> None:
        self.prepareGeometryChange()
        self._rect = QRectF(rect)
        self.update()

    def set_badge(self, text: str) -> None:
        """多段连选时在选区左上角显示编号，标明拼接顺序。"""
        self._badge = str(text or "")
        self.update()

    def clear(self) -> None:
        self._badge = ""
        self.set_rect(QRectF())

    def boundingRect(self) -> QRectF:  # noqa: N802
        return self._rect.adjusted(-5.0, -5.0, 5.0, 5.0).united(
            self._rect.adjusted(-5.0, -24.0, 24.0, 5.0)
        )

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        if self._rect.isNull() or self._rect.width() <= 0 or self._rect.height() <= 0:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self._rect, SELECTION_FILL)
        pen = QPen(SELECTION_BORDER, 1.0)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(self._rect)

        # 四角控制点：和设计稿一致，暗示这里可以重新框选
        handle = 3.5
        painter.setBrush(SELECTION_HANDLE_BG)
        painter.setPen(QPen(SELECTION_BORDER, 1.0))
        for x, y in (
            (self._rect.left(), self._rect.top()),
            (self._rect.right(), self._rect.top()),
            (self._rect.left(), self._rect.bottom()),
            (self._rect.right(), self._rect.bottom()),
        ):
            painter.drawEllipse(QPointF(x, y), handle, handle)

        if self._badge:
            badge = QRectF(self._rect.left() - 2.0, self._rect.top() - 20.0, 18.0, 18.0)
            if badge.top() < self.parentItem().boundingRect().top():
                badge.moveTop(self._rect.top() + 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(SELECTION_BORDER)
            painter.drawRoundedRect(badge, 6.0, 6.0)
            font = painter.font()
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(SELECTION_HANDLE_BG)
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, self._badge)


def clamp_point(rect: QRectF, point: QPointF) -> QPointF:
    """把场景点夹在页面矩形里，避免选区跨页。"""
    return QPointF(
        min(max(point.x(), rect.left()), rect.right()),
        min(max(point.y(), rect.top()), rect.bottom()),
    )
