"""PDF 渲染后端：持久文档句柄的单线程渲染器 + 选区局部渲染。

pdfium 不是可以随便多线程并发的库：主线程读页尺寸、后台线程渲染、
选区渲染几处会撞车（实测会 FPDF_LoadPage 越界崩溃），所以所有 pdfium 调用
统一串行（PDFIUM_LOCK）。后台线程整个生命周期只打开一次文档，
不再每页 open/close 一遍。

清晰度要点：
- `rev_byteorder=True`：pypdfium2 默认输出 BGR，直接当 RGB 用会红蓝互换；
- `optimize_mode="lcd"`：开启 PDFium 的 LCD 子像素文字渲染，和 Chrome 内置阅读器一致。
"""

from __future__ import annotations

import logging
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtGui import QImage

log = logging.getLogger(__name__)

# 渲染上限：高倍率只渲染可见页（见 ReaderView._update_pages），
# 6x 时 Letter 页面约 3672×4752（约 70MB），单页可接受
MAX_RENDER_SCALE = 6.0
MIN_RENDER_SCALE = 0.4

PDFIUM_LOCK = threading.Lock()

REGION_DPI = 200.0
REGION_PAD = 2.0  # 选区向外扩一点，避免裁掉字头字尾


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


def _render_bitmap(page, scale: float):
    """优先 LCD 子像素渲染；个别环境不支持时退回普通渲染。"""
    try:
        return page.render(scale=scale, rev_byteorder=True, optimize_mode="lcd")
    except Exception:
        log.debug("LCD 渲染不可用，退回普通渲染", exc_info=True)
        return page.render(scale=scale, rev_byteorder=True)


def _page_to_array(document, page_index: int, scale: float, lcd: bool):
    """渲染一页并把像素拷成独立 ndarray（位图关闭后仍可用）。调用方必须已持有 PDFIUM_LOCK。"""
    import numpy as np

    page = document[page_index]
    try:
        page_width, page_height = page.get_size()
        if lcd:
            bitmap = _render_bitmap(page, scale)
        else:
            bitmap = page.render(scale=scale, rev_byteorder=True)
        try:
            raw = bitmap.to_numpy()
            if raw.ndim != 3 or raw.shape[2] < 3:
                raise ValueError("位图格式不受支持")
            pixels = np.array(raw[:, :, :3], copy=True)
        finally:
            bitmap.close()
    finally:
        try:
            page.close()
        except Exception:
            pass
    return pixels, float(page_width), float(page_height)


def _crop_region(pixels, page_width, page_height, rect_pdf, scale, pad):
    import numpy as np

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


def render_region(
    pdf_path: str | Path,
    page_index: int,
    rect_pdf: tuple[float, float, float, float],
    dpi: float = REGION_DPI,
    pad: float = REGION_PAD,
):
    """按 PDF 坐标渲染一块区域，返回 RGB ndarray（同步版，供脚本/回退使用）。

    rect_pdf 用左下原点（left, bottom, right, top）。区域小的时候整页渲染再裁切
    仍然是几十毫秒，换来的是不依赖屏幕 DPI、不受窗口遮挡影响。
    """
    import pypdfium2 as pdfium

    scale = max(0.5, float(dpi) / 72.0)
    with PDFIUM_LOCK:
        document = pdfium.PdfDocument(str(pdf_path))
        try:
            pixels, page_width, page_height = _page_to_array(
                document, page_index, scale, lcd=False
            )
        finally:
            document.close()
    return _crop_region(pixels, page_width, page_height, rect_pdf, scale, pad)


class _RenderWorker(QThread):
    """常驻渲染线程：文档只打开一次；选区渲染优先于整页渲染。"""

    page_done = Signal(int, int, object, float)  # request_id, page_index, QImage, scale
    page_failed = Signal(int, int, str)
    region_done = Signal(int, object)  # region_id, ndarray
    region_failed = Signal(int, str)

    def __init__(self, pdf_path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = Path(pdf_path)
        self._cond = threading.Condition()
        self._pages: dict[int, tuple[int, float]] = {}
        self._regions: deque = deque()
        self._stop = False

    # ---------------------------------------------------------- 对外
    def submit_page(self, page_index: int, request_id: int, scale: float) -> None:
        with self._cond:
            # 同一页排队中的旧请求直接被新的取代：队列里始终是最新倍率
            self._pages.pop(page_index, None)
            self._pages[page_index] = (request_id, scale)
            self._cond.notify()

    def submit_region(
        self, region_id: int, page_index: int, rect_pdf: tuple, dpi: float, pad: float
    ) -> None:
        with self._cond:
            self._regions.append((region_id, page_index, rect_pdf, dpi, pad))
            self._cond.notify()

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._pages.clear()
            self._regions.clear()
            self._cond.notify_all()

    # ---------------------------------------------------------- 线程体
    def _next_job(self):
        with self._cond:
            while not self._stop and not self._regions and not self._pages:
                self._cond.wait()
            if self._stop:
                return None
            if self._regions:
                return ("region", self._regions.popleft())
            page_index = next(iter(self._pages))
            request_id, scale = self._pages.pop(page_index)
            return ("page", (request_id, page_index, scale))

    def run(self) -> None:  # noqa: D401
        import pypdfium2 as pdfium

        document = None
        open_error = ""
        try:
            if not self._path.exists():
                raise FileNotFoundError(f"文件已不存在：{self._path.name}")
            with PDFIUM_LOCK:
                document = pdfium.PdfDocument(str(self._path))
        except Exception as exc:
            log.warning("无法打开 PDF 渲染：%s", exc)
            open_error = str(exc)

        try:
            while True:
                job = self._next_job()
                if job is None:
                    break
                kind, payload = job
                if kind == "region":
                    self._do_region(document, open_error, *payload)
                else:
                    self._do_page(document, open_error, *payload)
        finally:
            if document is not None:
                with PDFIUM_LOCK:
                    try:
                        document.close()
                    except Exception:
                        log.debug("关闭文档失败", exc_info=True)

    def _emit(self, signal, *args) -> None:
        """窗口已经关掉时信号可能已失效，这里只吞掉这一种情况。"""
        try:
            signal.emit(*args)
        except RuntimeError:
            pass

    def _do_page(self, document, open_error, request_id, page_index, scale) -> None:
        try:
            if document is None:
                raise RuntimeError(open_error or "文档未打开")
            with PDFIUM_LOCK:
                array, _w, _h = _page_to_array(document, page_index, scale, lcd=True)
            height, width = array.shape[:2]
            image = QImage(
                array.data, width, height, int(array.strides[0]), QImage.Format.Format_RGB888
            ).copy()  # 拷出独立内存，array 随后即可释放
            self._emit(self.page_done, request_id, page_index, image, scale)
        except Exception as exc:  # 单页失败不应该拖垮整个阅读器
            log.warning("页面渲染失败：第 %d 页：%s", page_index + 1, exc)
            self._emit(self.page_failed, request_id, page_index, str(exc))

    def _do_region(self, document, open_error, region_id, page_index, rect_pdf, dpi, pad) -> None:
        try:
            if document is None:
                raise RuntimeError(open_error or "文档未打开")
            scale = max(0.5, float(dpi) / 72.0)
            with PDFIUM_LOCK:
                pixels, page_w, page_h = _page_to_array(document, page_index, scale, lcd=False)
            region = _crop_region(pixels, page_w, page_h, rect_pdf, scale, pad)
            self._emit(self.region_done, region_id, region)
        except Exception as exc:
            log.warning("选区渲染失败：%s", exc)
            self._emit(self.region_failed, region_id, str(exc))


class PageRenderer(QObject):
    """渲染队列门面：同一时刻只有一个渲染在跑，旧结果由请求号丢弃。"""

    rendered = Signal(int, int, object, float)  # request_id, page_index, QImage, scale
    failed = Signal(int, str)
    region_rendered = Signal(int, object)  # region_id, RGB ndarray
    region_failed = Signal(int, str)

    def __init__(self, pdf_path: str | Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._path = Path(pdf_path)
        self._seq = 0
        self._region_seq = 0
        self._closed = False
        self._inflight: dict[int, tuple[int, float]] = {}

        self._worker = _RenderWorker(self._path, self)
        self._worker.page_done.connect(self._on_done)
        self._worker.page_failed.connect(self._on_failed)
        self._worker.region_done.connect(self.region_rendered.emit)
        self._worker.region_failed.connect(self.region_failed.emit)
        self._worker.start()

    def request(self, page_index: int, scale: float) -> int:
        if self._closed:
            return -1
        scale = max(MIN_RENDER_SCALE, min(MAX_RENDER_SCALE, scale))
        existing = self._inflight.get(page_index)
        if existing is not None:
            rid, running_scale = existing
            if abs(running_scale - scale) <= max(0.005, running_scale * 0.005):
                return rid

        self._seq += 1
        request_id = self._seq
        self._inflight[page_index] = (request_id, scale)
        self._worker.submit_page(page_index, request_id, scale)
        return request_id

    def request_region(
        self,
        page_index: int,
        rect_pdf: tuple[float, float, float, float],
        dpi: float = REGION_DPI,
    ) -> int:
        """异步渲染选区（优先于整页渲染），结果走 region_rendered / region_failed。"""
        if self._closed:
            return -1
        self._region_seq += 1
        self._worker.submit_region(self._region_seq, page_index, rect_pdf, dpi, REGION_PAD)
        return self._region_seq

    def shutdown(self) -> None:
        """通知线程退出并等它关掉文档；否则线程会用到已销毁的信号对象。"""
        if self._closed:
            return
        self._closed = True
        self._worker.stop()
        if not self._worker.wait(3000):
            log.warning("渲染线程未在超时内退出")
        self._inflight.clear()

    # ---------------------------------------------------------- 内部
    def _on_done(self, request_id: int, page_index: int, image: object, scale: float) -> None:
        self._finish(request_id, page_index)
        self.rendered.emit(request_id, page_index, image, scale)

    def _on_failed(self, request_id: int, page_index: int, message: str) -> None:
        self._finish(request_id, page_index)
        self.failed.emit(page_index, message)

    def _finish(self, request_id: int, page_index: int) -> None:
        current = self._inflight.get(page_index)
        if current is not None and current[0] == request_id:
            self._inflight.pop(page_index, None)
