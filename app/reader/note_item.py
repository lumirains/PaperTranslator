"""便签项：白底、信纸式行线、高度贴合内容、可拖拽、可拖左右边改宽度。

设计要点（docs/reader-spec.md §7）：
- 字号按「页面 pt」解释（用 pixelSize 而不是 pointSize，否则 96 DPI 会把 10pt 放大成 13+）；
- 行高 = 字号 × note_line_height，每行文字下方一条灰线，线贯穿左右内边距；
- 高度永远按内容重算，不存储，所以改宽度/改字号都不会裁字；
- 坐标用页面局部坐标（左上原点），写盘时再转成 PDF 左下原点。
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QTextLayout, QTextOption
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject, QMenu

from ..config import UIConfig
from ..notes import Note
from ..ui_theme import FONT_FAMILY
from .page_item import PageItem

NOTE_BG = QColor("#FFFDF7")
NOTE_BORDER = QColor("#E8DFCC")
NOTE_BORDER_HOVER = QColor("#D6CBB4")
NOTE_BORDER_SELECTED = QColor("#A9701F")
NOTE_TEXT = QColor("#38312A")
NOTE_TEXT_DIM = QColor("#9A8F7B")
NOTE_TEXT_ERROR = QColor("#A8503F")
NOTE_BORDER_ERROR = QColor("#A8503F")

PAD_X = 8.0
PAD_Y = 7.0
RADIUS = 12.0
RETRY_W = 54.0
RETRY_H = 22.0
RETRY_GAP = 6.0

MIN_NOTE_WIDTH = 120.0
PAGE_MARGIN = 24.0
EDGE_GRAB = 6.0  # 左右边缘的可抓取宽度
SHADOW_PAD = 10.0  # boundingRect 向外扩，给投影留位置
# 用 4 倍字号排版再缩回 1/4 绘制：绕开 Windows 下 8px 小字号整数网格量化造成的英文字距错乱
TEXT_SCALE = 4.0
# 便签全部作为场景顶层项渲染（PDF 页面 z=0），跨页拖动永远压在所有 PDF 页面之上
NOTE_Z_BASE = 10000.0
NOTE_Z_DRAG = 1_000_000.0


class NoteItem(QGraphicsObject):
    """一条便签。所有尺寸单位都是 pt（场景单位）。"""

    moved = Signal(object)  # 拖动/改宽度结束
    edit_requested = Signal(object)
    copy_requested = Signal(object)
    copy_source_requested = Signal(object)
    bring_to_front_requested = Signal(object)
    send_to_back_requested = Signal(object)
    delete_requested = Signal(object)
    retry_requested = Signal(object)

    def __init__(self, note: Note, page: PageItem, ui: UIConfig) -> None:
        super().__init__(None)
        self._note = note
        self._page = page
        self._font_size = float(ui.note_font_size)
        self._line_ratio = float(ui.note_line_height)
        self._rule_gap = float(getattr(ui, "note_rule_gap", 5.0))
        self._rule_color = QColor(ui.note_rule_color)
        self._width = max(MIN_NOTE_WIDTH, float(note.width or MIN_NOTE_WIDTH))
        self._height = 40.0
        self._text = ""
        self._state = "ok"  # ok / loading / error
        self._retry_rect = QRectF()
        self._line_count = 1
        self._spacing = self._font_size * self._line_ratio
        self._glyph_height = self._font_size
        self._layouts: list[QTextLayout] = []
        self._layout = QTextLayout("", self._make_font())
        self._hovered = False
        self._dragging = False
        self._drag_offset = QPointF()
        self._resizing = ""
        self._resize_start_x = 0.0
        self._resize_start_width = 0.0
        self._resize_right = 0.0

        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self._apply_z()
        if page.scene() is not None:
            page.scene().addItem(self)

        self.rebuild("", "ok")

    # ---------------------------------------------------------- 几何
    def boundingRect(self) -> QRectF:  # noqa: N802
        return QRectF(
            -SHADOW_PAD,
            -SHADOW_PAD,
            self._width + 2 * SHADOW_PAD,
            self._height + 2 * SHADOW_PAD,
        )

    @property
    def note(self) -> Note:
        return self._note

    @property
    def note_width(self) -> float:
        return self._width

    @property
    def note_height(self) -> float:
        return self._height

    def page_pos(self) -> QPointF:
        """相对锚定页面左上角的局部坐标（pt）。"""
        return self.pos() - self._page.pos()

    def set_page_pos(self, pos_or_x: QPointF | float, y: float | None = None) -> None:
        local = QPointF(pos_or_x, y) if y is not None else QPointF(pos_or_x)
        self.setPos(self._page.pos() + local)

    def reanchor_page(self, page: PageItem) -> None:
        """拖到别的页面上时更新归属页，保持当前场景坐标不变。"""
        self._page = page
        self._note.page = page.page_index

    def _apply_z(self) -> None:
        self.setZValue(max(10.0, NOTE_Z_BASE + float(self._note.z_order)))

    def set_z_order(self, z_order: int) -> None:
        self._note.z_order = int(z_order)
        self._apply_z()

    def _make_font(self, scale: float = TEXT_SCALE) -> QFont:
        """用高倍率 pixelSize + 无网格微调排版，保证小字号英文字符间距均匀。"""
        font = QFont(FONT_FAMILY)
        font.setPixelSize(max(6, int(round(self._font_size * scale))))
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
        return font

    # ---------------------------------------------------------- 内容
    def set_text(self, text: str, state: str = "ok") -> None:
        self.rebuild(text, state)

    def set_error(self, message: str) -> None:
        self.rebuild(message, "error")

    def set_width(self, width: float) -> None:
        limit = max(MIN_NOTE_WIDTH, self._page.page_width - 2 * PAGE_MARGIN)
        self._width = max(MIN_NOTE_WIDTH, min(float(width), limit))
        self.rebuild(self._text, self._state)

    def rebuild(self, text: str, state: str) -> None:
        font = self._make_font(TEXT_SCALE)
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        # 译文启用两端对齐，段落末行自动保持左对齐；加载/报错短提示保持左对齐
        if state == "ok":
            option.setAlignment(Qt.AlignmentFlag.AlignJustify)
        else:
            option.setAlignment(Qt.AlignmentFlag.AlignLeft)

        content_width = max(20.0, self._width - 2 * PAD_X)
        metrics = QFontMetricsF(font)
        glyph_height = metrics.height() / TEXT_SCALE
        # 行距至少能塞下「文字 + 线距 + 一点余量」，否则线会贴到下一行
        spacing = max(
            self._font_size * self._line_ratio,
            glyph_height + self._rule_gap + 1.5,
        )

        # 按段落拆成多个 QTextLayout：硬换行处正常分段，段落末行不会被强行拉散
        paragraphs = (text or "").replace("\r\n", "\n").split("\n")
        layouts: list[QTextLayout] = []
        count = 0
        scaled_width = content_width * TEXT_SCALE
        scaled_x = PAD_X * TEXT_SCALE
        for paragraph in paragraphs:
            if not paragraph:
                count += 1
                continue
            layout = QTextLayout(paragraph, font)
            layout.setTextOption(option)
            layout.beginLayout()
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(scaled_width)
                line.setPosition(QPointF(scaled_x, (PAD_Y + count * spacing) * TEXT_SCALE))
                count += 1
            layout.endLayout()
            layouts.append(layout)

        extra = RETRY_GAP + RETRY_H if state == "error" else 0.0

        self.prepareGeometryChange()
        self._layouts = layouts
        self._layout = layouts[0] if layouts else QTextLayout("", font)
        self._line_count = max(1, count)
        self._spacing = spacing
        self._glyph_height = glyph_height
        self._height = PAD_Y * 2 + self._line_count * spacing + extra
        self._retry_rect = (
            QRectF(PAD_X, self._height - PAD_Y - RETRY_H, RETRY_W, RETRY_H)
            if state == "error"
            else QRectF()
        )
        self._text = text or ""
        self._state = state
        self.update()

    def sync_note(self) -> Note:
        """把当前几何写回数据模型。"""
        local_pos = self.page_pos()
        local = QRectF(local_pos.x(), local_pos.y(), self._width, self._height)
        self._note.page = self._page.page_index
        self._note.rect = self._page.to_pdf_rect(local)
        self._note.width = self._width
        return self._note

    # ---------------------------------------------------------- 绘制
    def _border_color(self) -> QColor:
        if self.isSelected():
            return NOTE_BORDER_SELECTED
        if self._state == "error":
            return NOTE_BORDER_ERROR
        if self._hovered:
            return NOTE_BORDER_HOVER
        return NOTE_BORDER

    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        rect = QRectF(0.0, 0.0, self._width, self._height)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # 柔和投影：几层圆角矩形叠出边缘，拖动/选中时略加深
        active = self._dragging or self._resizing
        base_alpha = 44 if active else 30
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, factor in ((6.0, 0.25), (3.0, 0.45), (1.0, 0.8), (0.0, 1.0)):
            painter.setBrush(QColor(56, 49, 42, int(base_alpha * factor)))
            painter.drawRoundedRect(
                rect.adjusted(-spread, -spread + 2.0, spread, spread + 2.5),
                RADIUS + spread,
                RADIUS + spread,
            )

        painter.setBrush(NOTE_BG)
        painter.setPen(QPen(self._border_color(), 1.0))
        painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)

        if self._state == "error":
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(NOTE_BORDER_ERROR)
            painter.drawRoundedRect(
                QRectF(12.0, 0.5, max(8.0, self._width - 24.0), 2.5), 1.2, 1.2
            )

        if self._state != "error" and self._line_count > 0:
            painter.setPen(QPen(self._rule_color, 0.8))
            offset = min(self._glyph_height + self._rule_gap, self._spacing - 1.0)
            left = PAD_X
            right = self._width - PAD_X
            for index in range(self._line_count):
                y = PAD_Y + index * self._spacing + offset
                painter.drawLine(QPointF(left, y), QPointF(right, y))

        if self._state == "ok":
            color = NOTE_TEXT
        elif self._state == "loading":
            color = NOTE_TEXT_DIM
        else:
            color = NOTE_TEXT_ERROR
        painter.setPen(color)
        if self._layouts:
            painter.save()
            painter.scale(1.0 / TEXT_SCALE, 1.0 / TEXT_SCALE)
            for layout in self._layouts:
                layout.draw(painter, QPointF(0.0, 0.0))
            painter.restore()

        if self._state == "error" and not self._retry_rect.isNull():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(NOTE_BORDER_ERROR, 1.0))
            painter.drawRoundedRect(self._retry_rect, 6.0, 6.0)
            painter.save()
            painter.scale(1.0 / TEXT_SCALE, 1.0 / TEXT_SCALE)
            font = self._make_font(TEXT_SCALE)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(NOTE_BORDER_ERROR)
            scaled_retry = QRectF(
                self._retry_rect.x() * TEXT_SCALE,
                self._retry_rect.y() * TEXT_SCALE,
                self._retry_rect.width() * TEXT_SCALE,
                self._retry_rect.height() * TEXT_SCALE,
            )
            painter.drawText(scaled_retry, Qt.AlignmentFlag.AlignCenter, "重试")
            painter.restore()

    # ---------------------------------------------------------- 交互
    def _edge_at(self, local: QPointF) -> str:
        if local.x() <= EDGE_GRAB:
            return "left"
        if local.x() >= self._width - EDGE_GRAB:
            return "right"
        return ""

    def _clamped_position(self, target: QPointF) -> QPointF:
        scene = self.scene()
        bounds = scene.sceneRect() if scene is not None else QRectF()
        if not bounds.isNull() and bounds.width() > 40.0 and bounds.height() > 24.0:
            max_x = max(bounds.left(), bounds.right() - 40.0)
            max_y = max(bounds.top(), bounds.bottom() - 24.0)
            return QPointF(
                min(max(target.x(), bounds.left()), max_x),
                min(max(target.y(), bounds.top()), max_y),
            )
        origin = self._page.pos()
        max_x = origin.x() + max(0.0, self._page.page_width - 40.0)
        max_y = origin.y() + max(0.0, self._page.page_height - 24.0)
        return QPointF(
            min(max(target.x(), origin.x()), max_x),
            min(max(target.y(), origin.y()), max_y),
        )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            if self._state == "error" and self._retry_rect.contains(event.pos()):
                self.retry_requested.emit(self)
                event.accept()
                return
            edge = self._edge_at(event.pos())
            if edge:
                self._resizing = edge
                self._resize_start_x = event.scenePos().x()
                self._resize_start_width = self._width
                self._resize_right = self.pos().x() + self._width
                self.setZValue(NOTE_Z_DRAG)
                event.accept()
                return
            self._dragging = True
            self._drag_offset = event.pos()
            self.setZValue(NOTE_Z_DRAG)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._resizing:
            delta = event.scenePos().x() - self._resize_start_x
            page_left = self._page.pos().x()
            if self._resizing == "right":
                limit = max(
                    MIN_NOTE_WIDTH,
                    page_left + self._page.page_width - PAGE_MARGIN - self.pos().x(),
                )
                self.set_width(min(max(self._resize_start_width + delta, MIN_NOTE_WIDTH), limit))
            else:
                limit = max(MIN_NOTE_WIDTH, self._resize_right - (page_left + PAGE_MARGIN))
                width = min(max(self._resize_start_width - delta, MIN_NOTE_WIDTH), limit)
                self.set_width(width)
                self.setPos(self._resize_right - self._width, self.pos().y())
            event.accept()
            return

        if self._dragging:
            target = self.mapToScene(event.pos()) - self._drag_offset
            self.setPos(self._clamped_position(target))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and (self._dragging or self._resizing):
            self._dragging = False
            self._resizing = ""
            self._apply_z()
            self.moved.emit(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def hoverEnterEvent(self, event) -> None:  # noqa: N802
        self._hovered = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:  # noqa: N802
        self._hovered = False
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        self.update()
        super().hoverLeaveEvent(event)

    def hoverMoveEvent(self, event) -> None:  # noqa: N802
        if self._state == "error" and self._retry_rect.contains(event.pos()):
            self.setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            edge = self._edge_at(event.pos())
            self.setCursor(
                Qt.CursorShape.SizeHorCursor if edge else Qt.CursorShape.SizeAllCursor
            )
        super().hoverMoveEvent(event)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        menu = QMenu()
        act_copy = menu.addAction("复制译文")
        act_copy.setEnabled(bool(self._note.translated_text.strip()))
        act_source = menu.addAction("复制原文")
        act_source.setEnabled(bool(self._note.source_text.strip()))
        menu.addSeparator()
        act_edit = menu.addAction("编辑文本")
        act_front = menu.addAction("置于顶层")
        act_back = menu.addAction("置于底层")
        menu.addSeparator()
        act_delete = menu.addAction("删除")

        chosen = menu.exec(event.screenPos())
        if chosen is act_edit:
            self.edit_requested.emit(self)
        elif chosen is act_copy:
            self.copy_requested.emit(self)
        elif chosen is act_source:
            self.copy_source_requested.emit(self)
        elif chosen is act_front:
            self.bring_to_front_requested.emit(self)
        elif chosen is act_back:
            self.send_to_back_requested.emit(self)
        elif chosen is act_delete:
            self.delete_requested.emit(self)


def default_note_origin(
    selection: QRectF,
    width: float,
    height: float,
    page_width: float,
    page_height: float,
) -> QPointF:
    """按 §6.4 的顺序给便签找落点：下方 → 上方 → 右侧 → 允许溢出。"""
    limit = max(MIN_NOTE_WIDTH, page_width - 2 * PAGE_MARGIN)
    note_width = min(width, limit)
    left = min(max(selection.x(), PAGE_MARGIN), max(PAGE_MARGIN, page_width - PAGE_MARGIN - note_width))

    below = selection.bottom() + 4.0
    if below + height <= page_height - PAGE_MARGIN:
        return QPointF(left, below)

    above = selection.top() - 4.0 - height
    if above >= PAGE_MARGIN:
        return QPointF(left, above)

    right = selection.right() + 8.0
    if right + note_width <= page_width - PAGE_MARGIN:
        top = min(max(selection.top(), PAGE_MARGIN), max(PAGE_MARGIN, page_height - PAGE_MARGIN - height))
        return QPointF(right, top)

    return QPointF(left, below)  # 都放不下就让它在下面溢出，用户自己拖
