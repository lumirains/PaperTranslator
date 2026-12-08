"""页面上的荧光笔图层：自由笔画 + 整笔擦除。

- 作为 PageItem 的子项，坐标与页面局部坐标一致（左上原点，pt）；
- z 值 10：压在页面位图之上、便签（20）之下；
- 不接收鼠标事件，所有画/擦都由 ReaderView 统一分发，避免和便签拖拽抢事件。
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsItem

from ..highlights import Stroke, new_stroke_id

LAYER_Z = 10.0
PEN_ALPHA = 108  # 约 42% 不透明：盖住文字仍能看清正文
MIN_STEP = 0.9  # pt，太密的点不记，省内存也让路径更顺


def _build_path(points: list[tuple[float, float]]) -> QPainterPath:
    """折线转平滑路径：相邻线段中点之间用二次曲线过渡。"""
    path = QPainterPath()
    if not points:
        return path
    path.moveTo(QPointF(*points[0]))
    if len(points) == 1:
        return path
    for index in range(1, len(points) - 1):
        current = QPointF(*points[index])
        nxt = QPointF(*points[index + 1])
        middle = QPointF((current.x() + nxt.x()) / 2.0, (current.y() + nxt.y()) / 2.0)
        path.quadTo(current, middle)
    path.lineTo(QPointF(*points[-1]))
    return path


def _distance_to_segment(
    px: float, py: float, ax: float, ay: float, bx: float, by: float
) -> float:
    dx = bx - ax
    dy = by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _stroke_distance(stroke: Stroke, x: float, y: float) -> float:
    points = stroke.points
    if len(points) == 1:
        return math.hypot(x - points[0][0], y - points[0][1])
    best = float("inf")
    for index in range(len(points) - 1):
        best = min(
            best,
            _distance_to_segment(x, y, *points[index], *points[index + 1]),
        )
    return best


def _straighten_if_horizontal(stroke: Stroke) -> None:
    """手画得差不多是水平的，就拉成一条真正的横线。

    只处理「横向跨度够长、上下漂移不大」的笔画；明显斜线保持原样，
    避免把用户想画的对角线也强行掰平。
    """
    points = stroke.points
    if len(points) < 3:
        return
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    span = max(xs) - min(xs)
    drift = max(ys) - min(ys)
    if span < 40.0:
        return
    if drift > max(stroke.width, span * 0.12):
        return

    mean_y = sum(ys) / len(ys)
    stroke.points = [(min(xs), mean_y), (max(xs), mean_y)]


class HighlightLayer(QGraphicsItem):
    def __init__(self, page: QGraphicsItem) -> None:
        super().__init__(page)
        self._strokes: list[Stroke] = []
        self._paths: dict[str, QPainterPath] = {}
        self._live: Stroke | None = None
        self.setZValue(LAYER_Z)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.setAcceptHoverEvents(False)

    # ---------------------------------------------------------- 几何
    def _page_size(self) -> tuple[float, float]:
        page = self.parentItem()
        return float(getattr(page, "page_width", 1.0)), float(getattr(page, "page_height", 1.0))

    def boundingRect(self) -> QRectF:  # noqa: N802
        width, height = self._page_size()
        return QRectF(0.0, 0.0, width, height)

    @property
    def count(self) -> int:
        return len(self._strokes)

    def strokes(self) -> list[Stroke]:
        return list(self._strokes)

    # ---------------------------------------------------------- 增删
    def add_stroke(self, stroke: Stroke) -> None:
        self._strokes.append(stroke)
        self._paths.pop(stroke.id, None)
        self.update()

    def begin_stroke(self, point: QPointF, color: str, width: float) -> Stroke:
        page = self.parentItem()
        stroke = Stroke(
            id=new_stroke_id(),
            page=int(getattr(page, "page_index", 0)),
            width=max(1.0, float(width)),
            color=color,
            points=[(point.x(), point.y())],
        )
        self._strokes.append(stroke)
        self._live = stroke
        self._dirty(point, stroke.width)
        return stroke

    def extend_stroke(self, point: QPointF) -> None:
        stroke = self._live
        if stroke is None:
            return
        last_x, last_y = stroke.points[-1]
        if math.hypot(point.x() - last_x, point.y() - last_y) < MIN_STEP:
            return
        stroke.points.append((point.x(), point.y()))
        self._paths.pop(stroke.id, None)
        radius = stroke.width / 2.0 + 2.0
        self.update(
            QRectF(
                min(last_x, point.x()) - radius,
                min(last_y, point.y()) - radius,
                abs(point.x() - last_x) + 2 * radius,
                abs(point.y() - last_y) + 2 * radius,
            )
        )

    def finish_stroke(self) -> Stroke | None:
        stroke = self._live
        self._live = None
        if stroke is not None:
            _straighten_if_horizontal(stroke)
            self._paths.pop(stroke.id, None)
            self.update()
        return stroke

    def cancel_stroke(self) -> None:
        stroke = self._live
        self._live = None
        if stroke is None:
            return
        try:
            self._strokes.remove(stroke)
        except ValueError:
            pass
        self._paths.pop(stroke.id, None)
        self.update()

    def erase_at(self, point: QPointF, radius: float) -> Stroke | None:
        """命中即整笔删除，一次最多删一笔（拖动时由调用方循环）。

        返回被删除的笔画（真值），没命中返回 None，供撤销栈记录。
        """
        for index, stroke in enumerate(self._strokes):
            if stroke is self._live:
                continue
            threshold = max(radius, stroke.width / 2.0 + 1.5)
            if _stroke_distance(stroke, point.x(), point.y()) <= threshold:
                del self._strokes[index]
                self._paths.pop(stroke.id, None)
                self.update()
                return stroke
        return None

    def remove_stroke_by_id(self, stroke_id: str) -> Stroke | None:
        """按 id 删一笔（撤销刚画的笔画用）。"""
        for index, stroke in enumerate(self._strokes):
            if stroke.id == stroke_id and stroke is not self._live:
                del self._strokes[index]
                self._paths.pop(stroke.id, None)
                self.update()
                return stroke
        return None

    # ---------------------------------------------------------- 绘制
    def _dirty(self, point: QPointF, width: float) -> None:
        radius = width / 2.0 + 2.0
        self.update(
            QRectF(point.x() - radius, point.y() - radius, 2 * radius, 2 * radius)
        )

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        if not self._strokes:
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        for stroke in self._strokes:
            color = QColor(stroke.color)
            if not color.isValid():
                color = QColor("#F2C94C")
            color.setAlpha(PEN_ALPHA)

            pen = QPen(color, max(1.0, stroke.width))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)

            if len(stroke.points) == 1:
                x, y = stroke.points[0]
                radius = stroke.width / 2.0
                painter.setBrush(color)
                painter.drawEllipse(QPointF(x, y), radius, radius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                continue

            path = self._paths.get(stroke.id)
            if path is None:
                path = _build_path(stroke.points)
                self._paths[stroke.id] = path
            painter.drawPath(path)
