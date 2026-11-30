"""页面项：占位、渲染、缓存与释放。

坐标约定（很重要，见 docs/reader-spec.md §11）：
- 场景坐标 = PDF 点（1pt = 1/72 inch），每个 PageItem 的局部原点在**页面左上角**，
  与 Qt 一致，所以这里可以放心用 `x()/y()/width()/height()`。
- 只有写进 notes.json 的矩形才用 PDF 左下原点，转换集中在 `to_pdf_rect()` / `pdf_rect_to_local()`。
"""

from __future__ import annotations

import logging
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsItem, QGraphicsObject

from .highlight_item import HighlightLayer

log = logging.getLogger(__name__)

PAGE_BG = QColor("#FFFFFF")
PAGE_BORDER = QColor(0, 0, 0, 38)
PAGE_HINT = QColor("#B4B4B4")

# 渲染上限：高倍率只渲染可见页（见 ReaderView._update_pages），
# 6x 时 Letter 页面约 3672×4752（约 70MB），单页可接受
MAX_RENDER_SCALE = 6.0
MIN_RENDER_SCALE = 0.4

# pdfium 不是可以随便多线程并发的库：主线程读页尺寸、后台线程渲染、
# 选区渲染三处会撞车，实测会 FPDF_LoadPage 越界崩溃，所以统一串行。
PDFIUM_LOCK = threading.Lock()


def read_page_sizes(pdf_path: str | Path) -> list[tuple[float, float]]:
    """一次性读出每页尺寸（pt），已包含 /Rotate 的影响。"""
    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            sizes: list[tuple[float, float]] = []
            for index in range(len(document)):
                width, height = document[index].get_size()
                sizes.append((float(width), float(height)))
            return sizes
        finally:
            document.close()


REGION_DPI = 200.0
REGION_PAD = 2.0  # 选区向外扩一点，避免裁掉字头字尾


def render_region(
    pdf_path: str | Path,
    page_index: int,
    rect_pdf: tuple[float, float, float, float],
    dpi: float = REGION_DPI,
    pad: float = REGION_PAD,
):
    """按 PDF 坐标渲染一块区域，返回 RGB ndarray。

    rect_pdf 用左下原点（left, bottom, right, top）。区域小的时候整页渲染再裁切
    仍然是几十毫秒，换来的是不依赖屏幕 DPI、不受窗口遮挡影响。
    """
    import numpy as np
    import pypdfium2 as pdfium

    scale = max(0.5, float(dpi) / 72.0)
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            page = document[page_index]
            page_width, page_height = page.get_size()
            bitmap = page.render(scale=scale)
            try:
                raw = bitmap.to_numpy()
                if raw.ndim != 3 or raw.shape[2] < 3:
                    raise ValueError("位图格式不受支持")
                pixels = np.array(raw[:, :, :3], copy=True)  # 位图关闭后仍要能用
            finally:
                bitmap.close()
        finally:
            document.close()

    left, bottom, right, top = rect_pdf
    left = max(0.0, left - pad)
    right = min(float(page_width), right + pad)
    bottom = max(0.0, bottom - pad)
    top = min(float(page_height), top + pad)
    if right <= left or top <= bottom:
        raise ValueError("选区为空")

    x0 = max(0, int(round(left * scale)))
    x1 = min(pixels.shape[1], int(round(right * scale)))
    y0 = max(0, int(round((page_height - top) * scale)))
    y1 = min(pixels.shape[0], int(round((page_height - bottom) * scale)))
    if x1 <= x0 or y1 <= y0:
        raise ValueError("选区太小")

    return np.ascontiguousarray(pixels[y0:y1, x0:x1])


class _RenderSignals(QObject):
    done = Signal(int, int, object, float)  # request_id, page_index, QImage, scale
    failed = Signal(int, int, str)


class _RenderTask(QRunnable):
    """在后台线程渲染单页。每个任务自己开一份文档句柄，避免共享状态。"""

    def __init__(self, pdf_path: Path, page_index: int, request_id: int, scale: float) -> None:
        super().__init__()
        self.signals = _RenderSignals()
        self._path = pdf_path
        self._page_index = page_index
        self._request_id = request_id
        self._scale = scale
        self._cancelled = False

    def cancel(self) -> None:
        """排队中的任务作废（正在跑的拦不住，渲完会被请求号判旧丢弃）。"""
        self._cancelled = True

    def run(self) -> None:  # noqa: D401
        if self._cancelled:
            return
        try:
            if not self._path.exists():
                raise FileNotFoundError(f"文件已不存在：{self._path.name}")

            import numpy as np
            import pypdfium2 as pdfium

            with PDFIUM_LOCK:
                document = pdfium.PdfDocument(str(self._path))
                try:
                    bitmap = document[self._page_index].render(scale=self._scale)
                    try:
                        # to_numpy() 返回的数组引用位图缓冲区，必须在 bitmap.close() 之前
                        # 就把像素拷贝进 QImage，否则是 use-after-free。
                        array = bitmap.to_numpy()
                        if array.ndim != 3 or array.shape[2] < 3:
                            raise ValueError("位图格式不受支持")
                        if not array.flags.c_contiguous:
                            array = np.ascontiguousarray(array)
                        height, width = array.shape[:2]
                        image = QImage(
                            array.data,
                            width,
                            height,
                            int(array.strides[0]),
                            QImage.Format.Format_RGB888,
                        ).copy()
                    finally:
                        bitmap.close()
                finally:
                    document.close()

            self._emit(self.signals.done, self._request_id, self._page_index, image, self._scale)
        except Exception as exc:  # 单页失败不应该拖垮整个阅读器
            log.warning("页面渲染失败：第 %d 页：%s", self._page_index + 1, exc)
            self._emit(self.signals.failed, self._request_id, self._page_index, str(exc))

    @staticmethod
    def _emit(signal, *args) -> None:
        """窗口已经关掉时信号可能已失效，这里只吞掉这一种情况。"""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass


class PageRenderer(QObject):
    """串行渲染队列：同一时刻只有一个任务，旧结果由请求号丢弃。"""

    rendered = Signal(int, int, object, float)  # request_id, page_index, QImage, scale
    failed = Signal(int, str)

    def __init__(self, pdf_path: str | Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = Path(pdf_path)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._seq = 0
        self._closed = False
        self._inflight: dict[int, tuple[int, float]] = {}
        self._tasks: dict[int, _RenderTask] = {}

    def request(self, page_index: int, scale: float) -> int:
        if self._closed:
            return -1
        scale = max(MIN_RENDER_SCALE, min(MAX_RENDER_SCALE, scale))
        existing = self._inflight.get(page_index)
        if existing is not None:
            rid, running_scale = existing
            if abs(running_scale - scale) <= max(0.05, running_scale * 0.12):
                return rid

        self._seq += 1
        request_id = self._seq
        task = _RenderTask(self._path, page_index, request_id, scale)
        task.setAutoDelete(False)  # Python 侧持有引用，任务结束再释放
        task.signals.done.connect(self._on_done)
        task.signals.failed.connect(self._on_failed)
        # 同一页排队的旧任务直接作废：串行队列始终优先渲最新倍率；
        # 正在跑的那个拦不住（已过启动检查），渲完会被请求号判旧丢弃。
        for old_rid, old_task in list(self._tasks.items()):
            if old_task._page_index == page_index:
                old_task.cancel()
                self._tasks.pop(old_rid, None)
        self._inflight[page_index] = (request_id, scale)
        self._tasks[request_id] = task
        self._pool.start(task)
        return request_id

    def shutdown(self) -> None:
        """先等正在跑的任务结束，再放掉引用；否则任务线程会用到已销毁的信号对象。"""
        if self._closed:
            return
        self._closed = True
        self._pool.clear()
        self._pool.waitForDone(3000)
        self._inflight.clear()
        self._tasks.clear()

    # ---------------------------------------------------------- 内部
    def _on_done(self, request_id: int, page_index: int, image: object, scale: float) -> None:
        self._finish(request_id, page_index)
        self.rendered.emit(request_id, page_index, image, scale)

    def _on_failed(self, request_id: int, page_index: int, message: str) -> None:
        self._finish(request_id, page_index)
        self.failed.emit(page_index, message)

    def _finish(self, request_id: int, page_index: int) -> None:
        self._tasks.pop(request_id, None)
        current = self._inflight.get(page_index)
        if current is not None and current[0] == request_id:
            self._inflight.pop(page_index, None)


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
    def paint(self, painter: QPainter, option, widget=None) -> None:  # noqa: N802
        rect = self.boundingRect()
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self._pixmap is not None and not self._pixmap.isNull():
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
