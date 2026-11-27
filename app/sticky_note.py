"""便签放置器：在一页 PDF 预览上自由拖动、缩放一个矩形，再把译文贴上去。

与自动定位的区别是「你说了算」——位置、大小、宽高比全部手动控制，
像在纸上贴一张便利贴。也正好补上自动定位失败时的兜底。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .notes import Note, get_store, new_note_id
from .pdf_locator import page_count
from .pdf_patch import (
    NOTE_STYLES,
    build_annotated_pdf,
    render_page,
    render_translation_image,
)
from .ui_theme import apply_shadow

log = logging.getLogger(__name__)

HANDLE_SIZE = 9.0
MIN_WIDTH_PT = 40.0
MIN_HEIGHT_PT = 30.0
_PAGE_DPI = 120.0

_HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")


class _PageCanvas(QWidget):
    """显示页面位图，并维护一个用 PDF 坐标表达的便签矩形。"""

    rect_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(360, 420)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self._pixmap: QPixmap | None = None
        self._page_size: tuple[float, float] = (612.0, 792.0)
        self._display = QRectF()
        self._rect = QRectF()  # PDF 坐标：left/bottom 小，right/top 大
        self._mode: str | None = None
        self._drag_origin = QPointF()
        self._rect_origin = QRectF()

    # ---------------------------------------------------------- 数据
    def set_page(self, pixmap: QPixmap, page_size: tuple[float, float]) -> None:
        self._pixmap = pixmap
        self._page_size = page_size
        self._recalc_display()
        self.update()

    def set_note_rect(self, rect: QRectF) -> None:
        self._rect = self._clamp(rect.normalized())
        self.update()
        self.rect_changed.emit()

    def note_rect(self) -> QRectF:
        return QRectF(self._rect)

    @property
    def page_size(self) -> tuple[float, float]:
        return self._page_size

    # ---------------------------------------------------------- 坐标换算
    def _recalc_display(self) -> None:
        if self._pixmap is None:
            self._display = QRectF()
            return
        area = QRectF(self.rect()).adjusted(8, 8, -8, -8)
        pw, ph = self._page_size
        if pw <= 0 or ph <= 0:
            self._display = area
            return
        scale = min(area.width() / pw, area.height() / ph)
        width = pw * scale
        height = ph * scale
        self._display = QRectF(
            area.x() + (area.width() - width) / 2,
            area.y() + (area.height() - height) / 2,
            width,
            height,
        )

    def _pt_to_px(self, x_pt: float, y_pt: float) -> QPointF:
        pw, ph = self._page_size
        sx = self._display.width() / pw if pw else 1.0
        sy = self._display.height() / ph if ph else 1.0
        return QPointF(
            self._display.x() + x_pt * sx,
            self._display.y() + (ph - y_pt) * sy,
        )

    def _px_to_pt(self, pos: QPointF) -> QPointF:
        pw, ph = self._page_size
        sx = self._display.width() / pw if pw else 1.0
        sy = self._display.height() / ph if ph else 1.0
        if sx <= 0 or sy <= 0:
            return QPointF(0, 0)
        return QPointF(
            (pos.x() - self._display.x()) / sx,
            ph - (pos.y() - self._display.y()) / sy,
        )

    # 约定：_rect 的 x() 是 PDF 的 left，y() 是 PDF 的 bottom，宽高照常。
    # 不使用 QRectF.top() / bottom()，因为它们是屏幕语义（左上原点），混用必错。
    def _screen_rect(self) -> QRectF:
        left = self._rect.x()
        bottom = self._rect.y()
        right = left + self._rect.width()
        top = bottom + self._rect.height()
        top_left = self._pt_to_px(left, top)
        bottom_right = self._pt_to_px(right, bottom)
        return QRectF(top_left, bottom_right).normalized()

    def _clamp(self, rect: QRectF) -> QRectF:
        pw, ph = self._page_size
        width = max(MIN_WIDTH_PT, min(rect.width(), pw))
        height = max(MIN_HEIGHT_PT, min(rect.height(), ph))
        left = max(0.0, min(rect.x(), pw - width))
        bottom = max(0.0, min(rect.y(), ph - height))
        return QRectF(left, bottom, width, height)

    # ---------------------------------------------------------- 绘制
    def resizeEvent(self, event) -> None:  # noqa: N802
        self._recalc_display()
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#0A0C10"))

        if self._pixmap is not None:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawPixmap(self._display, self._pixmap, QRectF(self._pixmap.rect()))
            painter.setPen(QPen(QColor("#3A3F4A"), 1))
            painter.drawRect(self._display)

        if self._rect.width() > 0 and self._rect.height() > 0:
            screen = self._screen_rect()
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 248, 222, 190))
            painter.drawRoundedRect(screen, 4, 4)

            pen = QPen(QColor("#5B8CFF"), 1.4, Qt.PenStyle.DashLine)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(pen)
            painter.drawRoundedRect(screen, 4, 4)

            painter.setPen(QPen(QColor("#5B8CFF"), 1))
            painter.setBrush(QColor("#FFFFFF"))
            for point in self._handle_points():
                painter.drawRect(
                    QRectF(
                        point.x() - HANDLE_SIZE / 2,
                        point.y() - HANDLE_SIZE / 2,
                        HANDLE_SIZE,
                        HANDLE_SIZE,
                    )
                )

            self._draw_size_badge(painter, screen)

        painter.end()

    def _draw_size_badge(self, painter: QPainter, screen: QRectF) -> None:
        text = f"{round(self._rect.width())} × {round(self._rect.height())} pt"
        font = QFont("Consolas", 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        width = metrics.horizontalAdvance(text) + 14
        height = metrics.height() + 6

        x = screen.left()
        y = screen.bottom() + 6
        if y + height > self.height() - 4:
            y = screen.top() - height - 6
        x = max(4.0, min(x, self.width() - width - 4))

        badge = QRectF(x, y, width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(10, 12, 16, 224))
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _handle_points(self) -> list[QPointF]:
        screen = self._screen_rect()
        return [
            QPointF(screen.left(), screen.top()),
            QPointF(screen.center().x(), screen.top()),
            QPointF(screen.right(), screen.top()),
            QPointF(screen.right(), screen.center().y()),
            QPointF(screen.right(), screen.bottom()),
            QPointF(screen.center().x(), screen.bottom()),
            QPointF(screen.left(), screen.bottom()),
            QPointF(screen.left(), screen.center().y()),
        ]

    # ---------------------------------------------------------- 交互
    def _hit_handle(self, pos: QPointF) -> str | None:
        for name, point in zip(_HANDLES, self._handle_points()):
            if abs(pos.x() - point.x()) <= HANDLE_SIZE and abs(pos.y() - point.y()) <= HANDLE_SIZE:
                return name
        return None

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._pixmap is None:
            return
        pos = event.position()
        pt = self._px_to_pt(pos)

        handle = self._hit_handle(pos)
        if handle is not None:
            self._mode = handle
            self._drag_origin = pt
            self._rect_origin = QRectF(self._rect)
            return

        if self._screen_rect().contains(pos):
            self._mode = "move"
            self._drag_origin = pt
            self._rect_origin = QRectF(self._rect)
            return

        # 空白处按下 = 新建一个便签
        self._mode = "new"
        self._drag_origin = pt
        self._rect_origin = QRectF(pt.x(), pt.y(), 0, 0)
        self._rect = self._clamp(QRectF(pt.x(), pt.y(), MIN_WIDTH_PT, MIN_HEIGHT_PT))
        self.update()
        self.rect_changed.emit()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        if self._mode is None:
            self.setCursor(self._cursor_for(pos))
            return

        pt = self._px_to_pt(pos)
        dx = pt.x() - self._drag_origin.x()
        dy = pt.y() - self._drag_origin.y()

        if self._mode == "move":
            self._rect = self._clamp(
                QRectF(
                    self._rect_origin.x() + dx,
                    self._rect_origin.y() + dy,
                    self._rect_origin.width(),
                    self._rect_origin.height(),
                )
            )
        elif self._mode == "new":
            left = min(self._drag_origin.x(), pt.x())
            bottom = min(self._drag_origin.y(), pt.y())
            width = max(MIN_WIDTH_PT, abs(pt.x() - self._drag_origin.x()))
            height = max(MIN_HEIGHT_PT, abs(pt.y() - self._drag_origin.y()))
            self._rect = self._clamp(QRectF(left, bottom, width, height))
        else:
            left = self._rect_origin.x()
            bottom = self._rect_origin.y()
            right = left + self._rect_origin.width()
            top = bottom + self._rect_origin.height()

            if "w" in self._mode:
                left += dx
            if "e" in self._mode:
                right += dx
            if "s" in self._mode:
                bottom += dy
            if "n" in self._mode:
                top += dy

            if right - left < MIN_WIDTH_PT or top - bottom < MIN_HEIGHT_PT:
                return
            self._rect = self._clamp(
                QRectF(min(left, right), min(bottom, top), abs(right - left), abs(top - bottom))
            )

        self.update()
        self.rect_changed.emit()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._mode = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _cursor_for(self, pos: QPointF) -> Qt.CursorShape:
        handle = self._hit_handle(pos)
        mapping = {
            "nw": Qt.CursorShape.SizeFDiagCursor,
            "se": Qt.CursorShape.SizeFDiagCursor,
            "ne": Qt.CursorShape.SizeBDiagCursor,
            "sw": Qt.CursorShape.SizeBDiagCursor,
            "n": Qt.CursorShape.SizeVerCursor,
            "s": Qt.CursorShape.SizeVerCursor,
            "e": Qt.CursorShape.SizeHorCursor,
            "w": Qt.CursorShape.SizeHorCursor,
        }
        if handle:
            return mapping[handle]
        if self._screen_rect().contains(pos):
            return Qt.CursorShape.SizeAllCursor
        return Qt.CursorShape.CrossCursor


class StickyNoteDialog(QDialog):
    """选页 -> 拖便签 -> 贴上去。"""

    def __init__(
        self,
        pdf_path: str | Path,
        text: str,
        page_index: int = 0,
        initial_rect: tuple[float, float, float, float] | None = None,
        style: str = "note",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)

        self._pdf_path = Path(pdf_path)
        self._text = text
        self._pages = max(1, page_count(str(self._pdf_path)))
        self._page_size: tuple[float, float] = (612.0, 792.0)
        self._initial_rect = initial_rect
        self._initial_applied = False
        self._drag_offset = None
        self.result_path: Path | None = None
        self.result_font_pt: float = 0.0

        self._build_ui(style)
        self._load_page(min(page_index, self._pages - 1))

    # ---------------------------------------------------------- 构建
    def _build_ui(self, style: str) -> None:
        self.setFixedWidth(560)
        self.resize(560, 760)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 14)

        card = QFrame(self)
        card.setObjectName("Card")
        apply_shadow(card)
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("贴便签", card)
        title.setObjectName("Title")
        header.addWidget(title)
        subtitle = QLabel(self._pdf_path.name, card)
        subtitle.setObjectName("Meta")
        subtitle.setToolTip(str(self._pdf_path))
        header.addWidget(subtitle, 1)
        close_btn = QPushButton("✕", card)
        close_btn.setObjectName("Ghost")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("font-family: 'Segoe UI Symbol'; font-size: 13px; padding: 0;")
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        layout.addLayout(header)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(6)

        self._page_spin = QSpinBox(card)
        self._page_spin.setRange(1, self._pages)
        self._page_spin.setFixedWidth(64)
        self._page_spin.valueChanged.connect(self._on_page_changed)
        toolbar.addWidget(QLabel("页码", card))
        toolbar.addWidget(self._page_spin)
        toolbar.addWidget(QLabel(f"/ {self._pages}", card))

        toolbar.addSpacing(10)
        toolbar.addWidget(QLabel("样式", card))
        self._style_box = QComboBox(card)
        for key, preset in NOTE_STYLES.items():
            self._style_box.addItem(preset.label, key)
        index = self._style_box.findData(style)
        self._style_box.setCurrentIndex(max(0, index))
        toolbar.addWidget(self._style_box)

        toolbar.addStretch(1)

        fit_btn = QPushButton("适应内容", card)
        fit_btn.setObjectName("Ghost")
        fit_btn.clicked.connect(self._fit_content)
        toolbar.addWidget(fit_btn)

        layout.addLayout(toolbar)

        self._canvas = _PageCanvas(card)
        self._canvas.rect_changed.connect(self._on_rect_changed)
        layout.addWidget(self._canvas, 1)

        hint = QLabel("拖动便签移动位置，拖四角或边调整大小，在空白处拖拽可新建", card)
        hint.setObjectName("Hint")
        layout.addWidget(hint)

        self._error = QLabel("", card)
        self._error.setObjectName("Error")
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)

        footer = QHBoxLayout()
        self._size_label = QLabel("", card)
        self._size_label.setObjectName("Meta")
        footer.addWidget(self._size_label)

        self._fresh_check = QCheckBox("清空已有便签", card)
        self._fresh_check.setToolTip("勾选后先删除这份 PDF 上已有的全部便签，再贴这一条")
        existing = len(get_store().load(self._pdf_path))
        self._fresh_check.setVisible(existing > 0)
        footer.addWidget(self._fresh_check)

        footer.addStretch(1)

        cancel_btn = QPushButton("取消", card)
        cancel_btn.setObjectName("Ghost")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        self._apply_btn = QPushButton("贴上去", card)
        self._apply_btn.setObjectName("Primary")
        self._apply_btn.clicked.connect(self._apply)
        footer.addWidget(self._apply_btn)

        layout.addLayout(footer)

    # ---------------------------------------------------------- 页面
    def _load_page(self, page_index: int) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            image = render_page(self._pdf_path, page_index, dpi=_PAGE_DPI)
            self._page_size = (
                image.width * 72.0 / _PAGE_DPI,
                image.height * 72.0 / _PAGE_DPI,
            )
            data = image.tobytes("raw", "RGB")
            qimage = QImage(
                data,
                image.width,
                image.height,
                image.width * 3,
                QImage.Format.Format_RGB888,
            ).copy()
            self._canvas.set_page(QPixmap.fromImage(qimage), self._page_size)

            if self._initial_rect is not None and not self._initial_applied:
                self._initial_applied = True
                left, bottom, right, top = self._initial_rect
                self._canvas.set_note_rect(QRectF(left, bottom, right - left, top - bottom))
            else:
                self._canvas.set_note_rect(self._default_rect())

            self._page_spin.blockSignals(True)
            self._page_spin.setValue(page_index + 1)
            self._page_spin.blockSignals(False)
        except Exception as exc:
            log.exception("渲染页面失败")
            self._show_error(f"渲染页面失败：{exc}")
        finally:
            QApplication.restoreOverrideCursor()

    def _default_rect(self) -> QRectF:
        pw, ph = self._page_size
        width = min(240.0, pw * 0.55)
        height = min(170.0, ph * 0.28)
        return QRectF(pw - width - 28, 28, width, height)

    def _on_page_changed(self, value: int) -> None:
        self._load_page(value - 1)

    def _on_rect_changed(self) -> None:
        rect = self._canvas.note_rect()
        self._size_label.setText(f"{rect.width():.0f} × {rect.height():.0f} pt")

    # ---------------------------------------------------------- 操作
    def _fit_content(self) -> None:
        """按当前宽度重排一遍，把高度收到刚好放下的程度。"""
        from PIL import Image, ImageDraw, ImageFont

        from .pdf_patch import _wrap_text, find_chinese_font

        rect = self._canvas.note_rect()
        target_pt = 10.0
        try:
            scale = 300.0 / 72.0
            font = ImageFont.truetype(
                find_chinese_font(), max(8, int(round(target_pt * scale))), index=0
            )
            canvas = Image.new("RGB", (8, 8), (255, 255, 255))
            draw = ImageDraw.Draw(canvas)
            inner = max(10, (rect.width() - 12) * scale)
            lines = _wrap_text(self._text, font, inner, draw)
            needed = len(lines) * target_pt * 1.42 + 14
        except Exception as exc:
            self._show_error(f"计算内容高度失败：{exc}")
            return

        self._canvas.set_note_rect(
            QRectF(rect.x(), rect.y(), rect.width(), max(MIN_HEIGHT_PT, needed))
        )

    def _apply(self) -> None:
        rect = self._canvas.note_rect()
        if rect.width() < MIN_WIDTH_PT or rect.height() < MIN_HEIGHT_PT:
            self._show_error("便签太小了，请拖大一些")
            return

        style = str(self._style_box.currentData() or "note")
        page_index = self._page_spin.value() - 1
        rect_tuple = (
            rect.x(),
            rect.y(),
            rect.x() + rect.width(),
            rect.y() + rect.height(),
        )

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        font_size = 0.0
        try:
            store = get_store()
            note_id = new_note_id()
            image, font_size, _lines = render_translation_image(
                self._text,
                rect.width(),
                rect.height(),
                dpi=300,
                style=style,
            )
            png_path = store.image_path(note_id)
            image.save(png_path)

            if self._fresh_check.isChecked():
                for old in store.load(self._pdf_path):
                    store.remove(self._pdf_path, old.note_id)

            note = Note(
                note_id=note_id,
                page=page_index,
                rect=rect_tuple,
                image=str(png_path),
                text=self._text,
                style=style,
                visible=True,
            )
            notes = store.add(self._pdf_path, note)
            target = build_annotated_pdf(self._pdf_path, notes)
        except Exception as exc:
            log.exception("贴便签失败")
            self._show_error(f"写入失败：{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.result_path = target
        self.result_font_pt = font_size
        log.info("便签已写入：%s 第 %d 页", target, page_index + 1)
        self.accept()

    def _show_error(self, message: str) -> None:
        self._error.setText(message)
        self._error.show()

    # ---------------------------------------------------------- 窗口拖拽与快捷键
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().toPoint().y() < 56:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
