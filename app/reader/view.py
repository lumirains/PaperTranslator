"""阅读视图：连续滚动、缩放、翻页、页面虚拟化。

滚动/缩放的单位：场景坐标是 PDF 点，视图变换只决定屏幕大小。
框选（P2）会在本类里加，坐标换算用 `mapToScene` + PageItem 的局部坐标。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QPainter, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView

from ..ui_theme import COLORS
from .note_item import NoteItem
from .page_item import MAX_RENDER_SCALE, MIN_RENDER_SCALE, PageItem, PageRenderer
from .selection import Selection, SelectionOverlay, clamp_point

log = logging.getLogger(__name__)

VIEW_BG = QColor(COLORS["bg"])

MODE_SELECT = "select"
MODE_HIGHLIGHT = "highlight"


class ReaderView(QGraphicsView):
    zoom_changed = Signal(float)  # 1.0 = 100%
    page_changed = Signal(int)  # 0 基
    render_failed = Signal(str)
    selection_finished = Signal(object)  # Selection
    mode_changed = Signal(str)  # select / highlight
    highlights_changed = Signal(int)  # 笔画增删后回传页码，调用方负责落盘
    stroke_added = Signal(object)  # 刚画完的 Stroke（供撤销栈）
    strokes_erased = Signal(list)  # 一次右键拖动擦掉的所有 Stroke
    staged_changed = Signal(int)  # 多段连选已暂存的选区数
    multi_mode_changed = Signal(bool)
    region_rendered = Signal(int, object)  # region_id, RGB ndarray
    region_failed = Signal(int, str)

    MIN_SCALE = 0.25
    MAX_SCALE = 4.0
    MARGIN = 24.0  # 页面四周留白（pt）
    SCROLL_LERP = 0.35  # 滚轮缓动系数，1.0 为跟手无缓动

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setBackgroundBrush(VIEW_BG)
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.TextAntialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self._items: list[PageItem] = []
        self._renderer: PageRenderer | None = None
        self._page_index = -1
        self._gap = 16.0
        self._prefetch = 2
        self._dpi_scale = 110.0 / 72.0
        self._fit_mode = True
        self._wheel_residual = 0.0
        self._panning = False
        self._pan_origin = QPoint()
        self._scroll_target: float | None = None

        self._selecting = False
        self._sel_page: PageItem | None = None
        self._sel_origin = QPointF()
        self._sel_overlay: SelectionOverlay | None = None
        self._multi_mode = False
        self._staged: list[tuple[Selection, SelectionOverlay]] = []
        self._job_overlays: dict[int, list[SelectionOverlay]] = {}
        self._erased: list = []

        self._mode = MODE_SELECT
        self._hl_color = "#F2C94C"
        self._hl_width = 12.0
        self._stroke_page: PageItem | None = None
        self._erasing = False
        self._erase_pages: set[int] = set()
        self._pen_cursor = self._make_ring_cursor(filled=True)
        self._eraser_cursor = self._make_ring_cursor(filled=False)
        self._apply_cursor()

        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.timeout.connect(self._update_pages)
        self.verticalScrollBar().valueChanged.connect(lambda _value: self._schedule_update(40))

        # 清晰化补渲：needs_render 的 1.25 阈值只保证"位图不落后 25%"，停在阈值内时
        # 位图与屏幕像素 1:1 有偏差，文字会发糊。缩放一变化就安排补渲（同帧事件合并），
        # 每次渲染完成后若仍有偏差会自动再来一轮，直到像素 1:1。
        self._sharpen_timer = QTimer(self)
        self._sharpen_timer.setSingleShot(True)
        self._sharpen_timer.setInterval(180)
        self._sharpen_timer.timeout.connect(self._sharpen_pass)

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setInterval(16)
        self._scroll_timer.timeout.connect(self._step_scroll)

    # ---------------------------------------------------------- 文档
    @property
    def page_count(self) -> int:
        return len(self._items)

    @property
    def is_fit_width(self) -> bool:
        return self._fit_mode

    def page_item(self, index: int) -> PageItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        """select = 框选翻译；highlight = 左键勾画、右键整笔擦除。"""
        if mode not in (MODE_SELECT, MODE_HIGHLIGHT) or mode == self._mode:
            return
        self.cancel_current()
        self._mode = mode
        self._apply_cursor()
        self.mode_changed.emit(mode)

    def set_highlight_style(self, color: str, width: float) -> None:
        self._hl_color = str(color or "").strip() or "#F2C94C"
        self._hl_width = max(1.0, float(width))

    def _make_ring_cursor(self, filled: bool) -> QCursor:
        """荧光笔用的小圆点光标，橡皮用空心圆，一眼能分清当前在做什么。"""
        size = 24
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        accent = QColor(COLORS["accent"])
        if filled:
            accent.setAlpha(200)
            painter.setPen(QPen(QColor("#FFFDF7"), 1.2))
            painter.setBrush(accent)
            painter.drawEllipse(QRectF(8.0, 8.0, 8.0, 8.0))
        else:
            painter.setPen(QPen(accent, 1.6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QRectF(3.5, 3.5, 17.0, 17.0))
        painter.end()
        return QCursor(pixmap, size // 2, size // 2)

    def _apply_cursor(self) -> None:
        if self._panning:
            cursor = Qt.CursorShape.ClosedHandCursor
        elif self._erasing:
            cursor = self._eraser_cursor
        elif self._mode == MODE_HIGHLIGHT:
            cursor = self._pen_cursor
        else:
            cursor = Qt.CursorShape.CrossCursor
        self.viewport().setCursor(cursor)

    def open_document(
        self,
        pdf_path: str | Path,
        page_sizes: list[tuple[float, float]],
        gap: float = 16.0,
        prefetch: int = 2,
        render_dpi: float = 110.0,
    ) -> None:
        self._clear_document()
        if not page_sizes:
            return

        self._gap = max(0.0, float(gap))
        self._prefetch = max(0, int(prefetch))
        self._dpi_scale = max(0.5, min(MAX_RENDER_SCALE, float(render_dpi) / 72.0))
        self._renderer = PageRenderer(pdf_path, self)
        self._renderer.rendered.connect(self._on_rendered)
        self._renderer.failed.connect(self._on_render_failed)
        self._renderer.region_rendered.connect(self.region_rendered)
        self._renderer.region_failed.connect(self.region_failed)

        max_width = max(width for width, _height in page_sizes)
        scene_width = max_width + 2 * self.MARGIN
        y = self.MARGIN
        for index, (width, height) in enumerate(page_sizes):
            item = PageItem(index, width, height)
            item.setPos((scene_width - width) / 2.0, y)
            self._scene.addItem(item)
            self._items.append(item)
            y += height + self._gap

        total_height = y - self._gap + self.MARGIN
        self._scene.setSceneRect(0.0, 0.0, scene_width, total_height)

        self.resetTransform()
        self._fit_mode = True
        self._page_index = -1
        self._schedule_update(0)

    def request_region(
        self, page_index: int, rect_pdf: tuple[float, float, float, float], dpi: float = 200.0
    ) -> int:
        """异步渲染选区（不卡主线程），没有渲染器时返回 -1。"""
        if self._renderer is None:
            return -1
        return self._renderer.request_region(page_index, rect_pdf, dpi)

    def set_render_dpi(self, dpi: float) -> None:
        self._dpi_scale = max(0.5, min(MAX_RENDER_SCALE, float(dpi) / 72.0))
        self._schedule_update(0)

    def close_document(self) -> None:
        """关闭文档时停掉渲染队列，避免窗口销毁后后台线程还在跑。"""
        self._clear_document()

    def _clear_document(self) -> None:
        self._update_timer.stop()
        self._sharpen_timer.stop()
        self._stop_scroll()
        self._selecting = False
        self._sel_page = None
        self._sel_overlay = None
        self._staged.clear()
        self._job_overlays.clear()
        self._multi_mode = False
        self._stroke_page = None
        self._erasing = False
        self._erase_pages.clear()
        if self._renderer is not None:
            self._renderer.shutdown()
            self._renderer.deleteLater()
            self._renderer = None
        self._items.clear()
        self._scene.clear()
        self._page_index = -1

    # ---------------------------------------------------------- 缩放
    def scale_factor(self) -> float:
        return abs(self.transform().m11())

    def set_zoom(self, scale: float, anchor: QPoint | None = None) -> None:
        self._fit_mode = False
        self._apply_scale(scale, anchor)

    def zoom_in(self) -> None:
        self.set_zoom(self.scale_factor() * 1.2)

    def zoom_out(self) -> None:
        self.set_zoom(self.scale_factor() / 1.2)

    def zoom_at(self, view_pos: QPoint, factor: float) -> None:
        self.set_zoom(self.scale_factor() * factor, view_pos)

    def fit_width(self) -> None:
        self._fit_mode = True
        self._apply_fit_width()

    def _apply_fit_width(self) -> None:
        if not self._items:
            return
        # 预留竖向滚动条宽度：否则「适合宽度」后内容刚好超宽，会多出一条横向滚动条
        available = max(80.0, float(self.width()) - self.verticalScrollBar().sizeHint().width() - 6.0)
        scene_width = max(1.0, self._scene.sceneRect().width())
        self._apply_scale(available / scene_width)

    def _apply_scale(self, scale: float, anchor: QPoint | None = None) -> None:
        if not self._items:
            return
        scale = max(self.MIN_SCALE, min(self.MAX_SCALE, scale))

        if anchor is None:
            # 程序化缩放（适合宽度、工具栏、快捷键）：保持阅读位置，不做锚点平移，
            # 否则在滚动边界上会被夹住，内容整体往下错位。
            fraction = self.scroll_fraction()
            self.setTransform(QTransform.fromScale(scale, scale))
            self.set_scroll_fraction(fraction)
        else:
            # 以鼠标为中心：把锚点下的场景坐标换算回来
            before = self.mapToScene(anchor)
            self.setTransform(QTransform.fromScale(scale, scale))
            after = self.mapToScene(anchor)
            delta = after - before
            self.translate(delta.x(), delta.y())

        self.zoom_changed.emit(scale)
        self._schedule_update(120)
        # 只要动了缩放就重渲：同一帧内的多个缩放事件合并成一次，
        # 队列里过期的渲染请求会被取消，串行队列始终渲最新倍率
        self._schedule_sharpen(0)

    # ---------------------------------------------------------- 滚动
    def scroll_fraction(self) -> float:
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            return 0.0
        return max(0.0, min(1.0, bar.value() / bar.maximum()))

    def set_scroll_fraction(self, fraction: float) -> None:
        self._stop_scroll()
        bar = self.verticalScrollBar()
        if bar.maximum() <= 0:
            return
        value = int(round(bar.maximum() * max(0.0, min(1.0, fraction))))
        bar.setValue(value)

    def _scroll_by(self, pixels: float) -> None:
        """滚轮位移先记入目标值，再由定时器缓动逼近，避免一格一跳的生硬感。"""
        bar = self.verticalScrollBar()
        base = self._scroll_target if self._scroll_target is not None else float(bar.value())
        target = base + pixels
        self._scroll_target = max(float(bar.minimum()), min(float(bar.maximum()), target))
        if not self._scroll_timer.isActive():
            self._scroll_timer.start()

    def _step_scroll(self) -> None:
        bar = self.verticalScrollBar()
        if self._scroll_target is None:
            self._scroll_timer.stop()
            return

        target = max(float(bar.minimum()), min(float(bar.maximum()), self._scroll_target))
        self._scroll_target = target
        value = float(bar.value())
        diff = target - value

        if abs(diff) <= 0.8:
            bar.setValue(int(round(target)))
            self._scroll_target = None
            self._scroll_timer.stop()
            return

        step = diff * self.SCROLL_LERP
        if abs(step) < 1.0:
            step = 1.0 if diff > 0 else -1.0
        bar.setValue(int(round(value + step)))

    def _stop_scroll(self) -> None:
        self._scroll_target = None
        self._scroll_timer.stop()

    # ---------------------------------------------------------- 页码
    def current_page(self) -> int:
        if not self._items:
            return 0
        viewport = self.mapToScene(self.viewport().rect()).boundingRect()
        center_y = viewport.center().y()
        for index, item in enumerate(self._items):
            top = item.pos().y()
            if top <= center_y <= top + item.page_height:
                return index
        # 落在页间空隙或视口比页面还高时，取最近的一页
        best_index = 0
        best_distance = float("inf")
        for index, item in enumerate(self._items):
            middle = item.pos().y() + item.page_height / 2.0
            distance = abs(middle - center_y)
            if distance < best_distance:
                best_distance = distance
                best_index = index
        return best_index

    def go_to_page(self, index: int) -> None:
        if not 0 <= index < len(self._items):
            return
        self._stop_scroll()
        item = self._items[index]
        visible = self.mapToScene(self.viewport().rect()).boundingRect()
        target = QPointF(
            item.pos().x() + item.page_width / 2.0,
            item.pos().y() - 6.0 + visible.height() / 2.0,
        )
        self.centerOn(target)
        self._schedule_update(0)

    def page_top(self, index: int) -> float:
        if 0 <= index < len(self._items):
            return self._items[index].pos().y()
        return 0.0

    # ---------------------------------------------------------- 虚拟化
    def _render_scale_target(self) -> float:
        """目标渲染倍率。

        - 全部倍率都按屏幕物理像素 1:1 渲染（300% 就是 3 倍），配合 PageItem 的整数像素贴图
          和 PDFium LCD 子像素文字，文字不再被插值抹糊；
        - 不再在缩小时额外超采样（那会造成 99% 比 101% 更清晰的断层）。
        """
        dpr = max(1.0, float(self.devicePixelRatioF()))
        target = self.scale_factor() * dpr
        return max(MIN_RENDER_SCALE, min(MAX_RENDER_SCALE, target))

    def _schedule_update(self, delay_ms: int = 40) -> None:
        self._update_timer.start(max(0, int(delay_ms)))

    def _schedule_sharpen(self, delay_ms: int = 0) -> None:
        """安排一次清晰化补渲；delay 0 表示下一轮事件循环立即执行。"""
        self._sharpen_timer.start(max(0, int(delay_ms)))

    def _update_pages(self) -> None:
        if not self._items or self._renderer is None:
            return

        viewport = self.mapToScene(self.viewport().rect()).boundingRect()
        scale = self._render_scale_target()
        # 高倍率下一页位图很占内存，只留可见页，不预取邻页
        prefetch = 0 if scale >= 2.5 else self._prefetch

        first = last = -1
        for index, item in enumerate(self._items):
            rect = item.sceneBoundingRect()
            if rect.bottom() >= viewport.top() and rect.top() <= viewport.bottom():
                if first < 0:
                    first = index
                last = index

        if first < 0:
            first = last = self.current_page()

        low = max(0, first - prefetch)
        high = min(len(self._items) - 1, last + prefetch)

        for index, item in enumerate(self._items):
            if low <= index <= high:
                if item.needs_render(scale):
                    request_id = self._renderer.request(index, scale)
                    item.begin_render(request_id, scale)
            else:
                item.release()

        current = self.current_page()
        if current != self._page_index:
            self._page_index = current
            self.page_changed.emit(current)

        # 停稳后自愈：滚动/缩放结束片刻，把可见页补到与屏幕像素 1:1
        if not self._sharpen_timer.isActive():
            self._schedule_sharpen(150)

    def _sharpen_pass(self) -> None:
        """清晰化补渲：绕过 needs_render 的 1.25 阈值，把可见页补到目标倍率（偏差 >2% 才触发）。"""
        if not self._items or self._renderer is None:
            return
        scale = self._render_scale_target()
        viewport = self.mapToScene(self.viewport().rect()).boundingRect()
        for item in self._items:
            rect = item.sceneBoundingRect()
            if rect.bottom() < viewport.top() or rect.top() > viewport.bottom():
                continue
            if not item.has_bitmap:
                continue
            if abs(item.render_scale - scale) > max(0.005, scale * 0.005):
                request_id = self._renderer.request(item.page_index, scale)
                item.begin_render(request_id, scale)

    def _on_rendered(self, request_id: int, page_index: int, image: object, scale: float) -> None:
        if not (0 <= page_index < len(self._items)):
            return
        item = self._items[page_index]
        item.accept_image(request_id, image, scale)
        # 渲完仍与目标倍率有偏差（连续缩放期间目标已变，或请求被合并）→ 立即再来一轮，
        # 直到可见页与屏幕像素 1:1。每轮都会走 begin_render 登记新请求号，结果不会被丢弃。
        target = self._render_scale_target()
        if item.has_bitmap and abs(item.render_scale - target) > max(0.005, target * 0.005):
            viewport = self.mapToScene(self.viewport().rect()).boundingRect()
            rect = item.sceneBoundingRect()
            if rect.bottom() >= viewport.top() and rect.top() <= viewport.bottom():
                self._schedule_sharpen(0)

    def _on_render_failed(self, page_index: int, message: str) -> None:
        if 0 <= page_index < len(self._items):
            self._items[page_index].set_message("渲染失败")
        self.render_failed.emit(f"第 {page_index + 1} 页渲染失败：{message}")

    # ---------------------------------------------------------- 框选
    def nearest_page_at(self, scene_pos: QPointF) -> PageItem | None:
        """返回包含该场景点的页面；落在页间空隙时返回纵向最近的一页。"""
        hit = self._page_at(scene_pos)
        if hit is not None:
            return hit
        if not self._items:
            return None
        y = scene_pos.y()
        return min(
            self._items,
            key=lambda item: abs((item.pos().y() + item.page_height / 2.0) - y),
        )

    def _page_at(self, scene_pos: QPointF) -> PageItem | None:
        for item in self._items:
            if item.sceneBoundingRect().contains(scene_pos):
                return item
        return None

    @staticmethod
    def _is_note(item) -> bool:
        node = item
        while node is not None:
            if isinstance(node, NoteItem):
                return True
            node = node.parentItem()
        return False

    def _discard_overlay(self, overlay: SelectionOverlay | None) -> None:
        if overlay is None:
            return
        overlay.setParentItem(None)
        if overlay.scene() is not None:
            overlay.scene().removeItem(overlay)

    def _start_selection(self, page: PageItem, scene_pos: QPointF) -> None:
        self._stop_scroll()
        self._scene.clearSelection()  # 点页面空白处取消便签选中
        self._selecting = True
        self._sel_page = page
        self._sel_origin = clamp_point(page.sceneBoundingRect(), scene_pos)

        # 每次拖选都用独立的选区框：多段暂存和并发翻译任务各自持有自己的框，互不清除
        self._discard_overlay(self._sel_overlay)
        self._sel_overlay = SelectionOverlay(page)
        self._sel_overlay.clear()

    def _update_selection(self, scene_pos: QPointF) -> None:
        page = self._sel_page
        overlay = self._sel_overlay
        if page is None or overlay is None:
            return
        end = clamp_point(page.sceneBoundingRect(), scene_pos)
        rect = QRectF(self._sel_origin, end).normalized()
        local = QRectF(
            rect.x() - page.pos().x(),
            rect.y() - page.pos().y(),
            rect.width(),
            rect.height(),
        )
        overlay.set_rect(local)

    def _finish_selection(self) -> None:
        page = self._sel_page
        overlay = self._sel_overlay
        self._selecting = False
        self._sel_page = None
        if page is None or overlay is None:
            return

        local = overlay.rect()
        scale = max(0.0001, self.scale_factor())
        if local.width() * scale < 12.0 or local.height() * scale < 12.0:
            self._discard_overlay(overlay)
            self._sel_overlay = None
            return

        selection = Selection(
            page_index=page.page_index,
            rect_local=QRectF(local),
            rect_pdf=page.to_pdf_rect(local),
        )
        if self._multi_mode:
            # 连选：暂存并编号，之后不用继续按 Shift，可翻页/跨栏再框
            overlay.set_badge(str(len(self._staged) + 1))
            self._staged.append((selection, overlay))
            self._sel_overlay = None
            self.staged_changed.emit(len(self._staged))
            return
        self.selection_finished.emit(selection)

    def clear_selection(self) -> None:
        """清掉当前还没交给任务的选区框（已交给任务的用 clear_job_selection）。"""
        self._discard_overlay(self._sel_overlay)
        self._sel_overlay = None

    def cancel_selection(self) -> None:
        self._selecting = False
        self._sel_page = None
        self.clear_selection()

    # ---------------------------------------------------------- 多段连选
    @property
    def is_multi_mode(self) -> bool:
        return self._multi_mode

    @property
    def staged_count(self) -> int:
        return len(self._staged)

    def staged_selections(self) -> list[Selection]:
        return [selection for selection, _overlay in self._staged]

    def set_multi_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._multi_mode:
            return
        self._multi_mode = enabled
        if not enabled:
            self.clear_staged()
        self.multi_mode_changed.emit(enabled)

    def pop_staged(self) -> bool:
        """撤销最后一次暂存的框。"""
        if not self._staged:
            return False
        _selection, overlay = self._staged.pop()
        self._discard_overlay(overlay)
        self.staged_changed.emit(len(self._staged))
        return True

    def clear_staged(self) -> None:
        """丢弃所有暂存选区（不改变连选开关）。"""
        had = bool(self._staged)
        for _selection, overlay in self._staged:
            self._discard_overlay(overlay)
        self._staged = []
        if had:
            self.staged_changed.emit(0)

    def take_staged_for_job(self, job_id: int) -> list[Selection]:
        """把暂存选区连同它们的框交给一个任务，并退出连选态。"""
        selections = [selection for selection, _overlay in self._staged]
        overlays = [overlay for _selection, overlay in self._staged]
        self._staged = []
        if overlays:
            self._job_overlays.setdefault(job_id, []).extend(overlays)
        self.staged_changed.emit(0)
        self.set_multi_mode(False)
        return selections

    def attach_selection_to_job(self, job_id: int) -> None:
        """单段框选：把刚画好的框交给任务，后续框选不会把它清掉。"""
        if self._sel_overlay is not None:
            self._job_overlays.setdefault(job_id, []).append(self._sel_overlay)
            self._sel_overlay = None

    def clear_job_selection(self, job_id: int) -> None:
        for overlay in self._job_overlays.pop(job_id, []):
            self._discard_overlay(overlay)

    # ---------------------------------------------------------- 荧光笔
    def _local_point(self, page: PageItem, scene_pos: QPointF) -> QPointF:
        return QPointF(
            min(max(scene_pos.x() - page.pos().x(), 0.0), page.page_width),
            min(max(scene_pos.y() - page.pos().y(), 0.0), page.page_height),
        )

    def _begin_stroke(self, page: PageItem, scene_pos: QPointF) -> None:
        self._stop_scroll()
        self._scene.clearSelection()  # 落笔时顺便取消便签选中
        self._stroke_page = page
        page.highlights.begin_stroke(
            self._local_point(page, scene_pos), self._hl_color, self._hl_width
        )

    def _extend_stroke(self, scene_pos: QPointF) -> None:
        page = self._stroke_page
        if page is None:
            return
        page.highlights.extend_stroke(self._local_point(page, scene_pos))

    def _finish_stroke(self) -> None:
        page = self._stroke_page
        self._stroke_page = None
        if page is None:
            return
        stroke = page.highlights.finish_stroke()
        self.highlights_changed.emit(page.page_index)
        if stroke is not None:
            self.stroke_added.emit(stroke)

    def _cancel_stroke(self) -> None:
        page = self._stroke_page
        self._stroke_page = None
        if page is not None:
            page.highlights.cancel_stroke()

    def _begin_erase(self, page: PageItem, scene_pos: QPointF) -> None:
        self._erasing = True
        self._apply_cursor()
        self._erase_at(page, scene_pos)

    def _erase_at(self, page: PageItem, scene_pos: QPointF) -> bool:
        """命中即整笔删除；同一位置可能叠了多笔，循环删到不再命中。"""
        local = self._local_point(page, scene_pos)
        # 缩放越小，屏幕上的命中范围相对越大，否则 25% 时根本点不中
        radius = max(3.0, 8.0 / max(0.25, self.scale_factor()))
        removed = False
        while True:
            stroke = page.highlights.erase_at(local, radius)
            if stroke is None:
                break
            removed = True
            self._erased.append(stroke)
        if removed:
            self._erase_pages.add(page.page_index)
        return removed

    def _end_erase(self) -> None:
        pages = sorted(self._erase_pages)
        erased = list(self._erased)
        self._erased.clear()
        self._erase_pages.clear()
        self._erasing = False
        self._apply_cursor()
        for index in pages:
            self.highlights_changed.emit(index)
        if erased:
            self.strokes_erased.emit(erased)

    @property
    def has_active_gesture(self) -> bool:
        return self._selecting or self._stroke_page is not None or self._erasing

    def cancel_current(self) -> None:
        """Ctrl+Z：取消正在画的笔画 / 正在擦的动作 / 正在拖的框选。"""
        if self._stroke_page is not None:
            self._cancel_stroke()
        if self._erasing:
            self._end_erase()
        if self._selecting:
            self._selecting = False
            self._sel_page = None
            self.clear_selection()
        self._apply_cursor()

    # ---------------------------------------------------------- 事件
    def wheelEvent(self, event) -> None:  # noqa: N802
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta == 0:
                delta = event.pixelDelta().y() * 4
            if delta:
                self.zoom_at(event.position().toPoint(), 1.0016**delta)
            event.accept()
            return

        dy = float(event.pixelDelta().y())
        if dy == 0.0:
            dy = event.angleDelta().y() / 120.0 * 96.0
        if dy:
            self._scroll_by(-dy)
        event.accept()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton:
            self._stop_scroll()
            self._panning = True
            self._pan_origin = event.position().toPoint()
            self._apply_cursor()
            event.accept()
            return

        view_pos = event.position().toPoint()

        if self._mode == MODE_HIGHLIGHT:
            if self._is_note(self.itemAt(view_pos)):
                super().mousePressEvent(event)  # 便签照常拖拽 / 右键菜单
                return
            scene_pos = self.mapToScene(view_pos)
            page = self._page_at(scene_pos)
            if page is None:
                super().mousePressEvent(event)
                return
            if event.button() == Qt.MouseButton.LeftButton:
                self._begin_stroke(page, scene_pos)
                event.accept()
                return
            if event.button() == Qt.MouseButton.RightButton:
                self._begin_erase(page, scene_pos)
                event.accept()
                return
            super().mousePressEvent(event)
            return

        if event.button() == Qt.MouseButton.LeftButton:
            if not self._is_note(self.itemAt(view_pos)):
                scene_pos = self.mapToScene(view_pos)
                page = self._page_at(scene_pos)
                if page is not None:
                    if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                        self.set_multi_mode(True)  # Shift+框选 = 进入连选
                    self._start_selection(page, scene_pos)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._stroke_page is not None:
            self._extend_stroke(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        if self._erasing:
            scene_pos = self.mapToScene(event.position().toPoint())
            page = self._page_at(scene_pos)
            if page is not None:
                self._erase_at(page, scene_pos)
            event.accept()
            return
        if self._selecting:
            self._update_selection(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        if self._panning:
            current = event.position().toPoint()
            delta = current - self._pan_origin
            self._pan_origin = current
            bar = self.verticalScrollBar()
            bar.setValue(bar.value() - delta.y())
            hbar = self.horizontalScrollBar()
            hbar.setValue(hbar.value() - delta.x())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._stroke_page is not None:
            self._extend_stroke(self.mapToScene(event.position().toPoint()))
            self._finish_stroke()
            event.accept()
            return
        if event.button() == Qt.MouseButton.RightButton and self._erasing:
            self._end_erase()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._update_selection(self.mapToScene(event.position().toPoint()))
            self._finish_selection()
            event.accept()
            return
        if event.button() == Qt.MouseButton.MiddleButton and self._panning:
            self._panning = False
            self._apply_cursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if (
            event.key() == Qt.Key.Key_Z
            and event.modifiers() & Qt.KeyboardModifier.ControlModifier
            and (self._selecting or self._stroke_page is not None or self._erasing)
        ):
            self.cancel_current()
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._fit_mode:
            self._apply_fit_width()
        else:
            self._schedule_update(0)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._schedule_update(0)

    def closeEvent(self, event) -> None:  # noqa: N802
        # 独立使用 ReaderView 关闭时也能停掉后台渲染线程，避免退出时触发 QThread 销毁报错
        self.close_document()
        super().closeEvent(event)
