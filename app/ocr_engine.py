"""本地 OCR：RapidOCR 常驻线程 + 行序重排。

线程模型：模型只加载一次，任务经队列串行执行，结果用 Signal 回主线程。
这样既避免每次截图重建引擎，也保证 UI 不阻塞。
"""

from __future__ import annotations

import logging
import os
import queue
import re
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QObject, QThread, Signal

log = logging.getLogger(__name__)

# os.add_dll_directory 返回的句柄必须一直持有，否则目录会立刻失效
_DLL_HANDLES: list = []


def add_nvidia_dll_dirs() -> int:
    """把 pip 安装的 cuBLAS / cuDNN DLL 目录加入搜索路径。

    onnxruntime-gpu 1.32 + CUDA 13 的依赖来自 nvidia-* wheel，DLL 落在
    site-packages/nvidia/<lib>/bin 下，不在 PATH 里，需要手动加。
    """
    if sys.platform != "win32":
        return 0

    try:
        import site
    except Exception:
        return 0

    roots: list[Path] = []
    try:
        for base in list(site.getsitepackages()) + [site.getusersitepackages()]:
            roots.append(Path(base) / "nvidia")
    except Exception:
        return 0

    added = 0
    for root in roots:
        if not root.is_dir():
            continue
        for pattern in ("*/bin/x86_64", "*/bin", "*/lib/x86_64"):
            for directory in root.glob(pattern):
                if not directory.is_dir():
                    continue
                try:
                    _DLL_HANDLES.append(os.add_dll_directory(str(directory)))
                    os.environ["PATH"] = str(directory) + os.pathsep + os.environ.get("PATH", "")
                    added += 1
                except OSError:
                    continue
    if added:
        log.info("已加入 %d 个 NVIDIA DLL 目录", added)
    return added

STATUS_LOADING = "loading"
STATUS_GPU = "gpu"
STATUS_CPU = "cpu"
STATUS_ERROR = "error"

_STATUS_TEXT = {
    STATUS_LOADING: "加载中…",
    STATUS_GPU: "GPU 就绪",
    STATUS_CPU: "CPU 就绪",
    STATUS_ERROR: "不可用",
}


@dataclass
class OcrLine:
    text: str
    score: float
    x1: float
    y1: float
    x2: float
    y2: float

    @property
    def width(self) -> float:
        return self.x2 - self.x1

    @property
    def height(self) -> float:
        return self.y2 - self.y1

    @property
    def x_center(self) -> float:
        return (self.x1 + self.x2) / 2

    @property
    def y_center(self) -> float:
        return (self.y1 + self.y2) / 2


def _to_lines(raw: Any, min_score: float = 0.45) -> list[OcrLine]:
    txts = getattr(raw, "txts", None)
    boxes = getattr(raw, "boxes", None)
    scores = getattr(raw, "scores", None)
    if txts is None or boxes is None:
        return []

    lines: list[OcrLine] = []
    for index, text in enumerate(txts):
        text = (text or "").strip()
        if not text:
            continue
        score = float(scores[index]) if scores is not None and index < len(scores) else 1.0
        if score < min_score:
            continue
        box = np.asarray(boxes[index], dtype=float).reshape(-1, 2)
        if box.shape[0] < 4:
            continue
        lines.append(
            OcrLine(
                text=text,
                score=score,
                x1=float(box[:, 0].min()),
                y1=float(box[:, 1].min()),
                x2=float(box[:, 0].max()),
                y2=float(box[:, 1].max()),
            )
        )
    return lines


def sort_lines(lines: list[OcrLine], image_width: int) -> list[OcrLine]:
    """按阅读顺序排列。

    单栏：按行分组后从左到右。
    双栏：先左栏整体，再右栏整体，避免左右两栏的同一视觉行被拼在一起。
    """
    if not lines:
        return []

    mid = image_width / 2.0
    tolerance = max(4.0, image_width * 0.02)
    crossing = [
        line for line in lines if line.x1 < mid - tolerance and line.x2 > mid + tolerance
    ]
    is_two_column = len(lines) >= 8 and len(crossing) <= max(2, int(len(lines) * 0.15))

    if is_two_column:
        left = sorted(
            [line for line in lines if line.x_center < mid], key=lambda l: (l.y_center, l.x1)
        )
        right = sorted(
            [line for line in lines if line.x_center >= mid], key=lambda l: (l.y_center, l.x1)
        )
        return left + right

    return sorted(lines, key=lambda l: (l.y_center, l.x1))


def join_lines(lines: list[OcrLine]) -> str:
    """同一视觉行用空格连接，不同行用换行。"""
    if not lines:
        return ""
    heights = [l.height for l in lines if l.height > 0]
    median_height = float(np.median(heights)) if heights else 12.0
    y_tolerance = max(4.0, median_height * 0.6)

    parts: list[str] = []
    previous: OcrLine | None = None
    for line in lines:
        if previous is not None and abs(line.y_center - previous.y_center) <= y_tolerance:
            parts.append(" ")
        elif previous is not None:
            parts.append("\n")
        parts.append(line.text)
        previous = line
    return "".join(parts).strip()


def build_text(lines: list[OcrLine], image_width: int) -> str:
    return join_lines(sort_lines(lines, image_width))


_SOFT_HYPHEN = "\u00ad"
_HYPHEN_BREAK = re.compile(r"(?<=\w)-\s*\n\s*(?=\w)")
_ANY_BREAK = re.compile(r"\s*\n\s*")
_MULTI_SPACE = re.compile(r"[ \t]{2,}")


def flatten_text(text: str) -> str:
    """把 OCR 的多行文本拼成一行，方便复制到别处。

    - 行尾连字符 + 换行（informa-\\ntion）直接接上并去掉连字符；
    - 其余换行换成空格；
    - 连续空格压成一个。
    """
    if not text:
        return ""
    joined = text.replace(_SOFT_HYPHEN, "")
    joined = _HYPHEN_BREAK.sub("", joined)
    joined = _ANY_BREAK.sub(" ", joined)
    joined = _MULTI_SPACE.sub(" ", joined)
    return joined.strip()


class _OcrWorker(QThread):
    status_changed = Signal(str, str)
    recognized = Signal(int, object)
    failed = Signal(int, str)

    def __init__(self, use_gpu: bool, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._prefer_gpu = use_gpu
        self._queue: queue.Queue = queue.Queue()
        self._engine: Any = None
        self._active_status = STATUS_LOADING
        self._stop = threading.Event()

    # ---------------------------------------------------------- 对外
    def submit(self, request_id: int, image_rgb: np.ndarray) -> None:
        self._queue.put((request_id, image_rgb))

    def shutdown(self) -> None:
        # 模型加载中无法打断，先记标记，让线程加载完就退出，不再做预热
        self._stop.set()
        self._queue.put(None)

    @property
    def active_status(self) -> str:
        return self._active_status

    # ---------------------------------------------------------- 线程体
    def run(self) -> None:  # noqa: D401
        self._emit_status(STATUS_LOADING, "正在加载 OCR 模型…")
        if not self._load_engine():
            return
        if self._stop.is_set():
            return

        self._warmup()

        while True:
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break

            request_id, image_rgb = item
            started = time.perf_counter()
            try:
                lines = self._infer(image_rgb)
                elapsed = int((time.perf_counter() - started) * 1000)
                log.info("OCR 完成：%d 行，%dms", len(lines), elapsed)
                self.recognized.emit(request_id, lines)
            except Exception as exc:  # 单次识别失败不应杀死线程
                log.exception("OCR 识别失败")
                self.failed.emit(request_id, f"文字识别失败：{exc}")

    # ---------------------------------------------------------- 内部
    def _emit_status(self, status: str, detail: str) -> None:
        self._active_status = status
        self.status_changed.emit(status, detail)

    def _make_engine(self, use_cuda: bool):
        from rapidocr import RapidOCR

        params = {
            "Global.use_cls": False,  # 论文几乎不会倒置，省 20~40ms
            "Global.log_level": "error",
            "EngineConfig.onnxruntime.use_cuda": use_cuda,
        }
        return RapidOCR(params=params)

    def _load_engine(self) -> bool:
        add_nvidia_dll_dirs()  # 必须在 import onnxruntime 之前
        try:
            import onnxruntime as ort

            # 只保留 ERROR 级日志：ORT 1.32 会为每个 provider 探测「插件 EP」，
            # 探测不到就打一条 No registered plugin EP device 的 warning，
            # 属于噪音，CUDA 实际是生效的。
            ort.set_default_logger_severity(3)
            available = ort.get_available_providers()
        except Exception as exc:
            log.error("onnxruntime 不可用：%s", exc)
            available = []

        has_cuda = "CUDAExecutionProvider" in available
        target_gpu = self._prefer_gpu and has_cuda

        if target_gpu:
            try:
                self._engine = self._make_engine(True)
                self._emit_status(STATUS_GPU, "GPU 就绪")
                log.info("OCR 使用 GPU")
                return True
            except Exception as exc:
                log.warning("GPU 初始化失败，降级 CPU：%s", exc)
                self._emit_status(STATUS_LOADING, "GPU 初始化失败，切换到 CPU…")

        try:
            self._engine = self._make_engine(False)
        except Exception as exc:
            log.exception("OCR 引擎加载失败")
            self._emit_status(STATUS_ERROR, f"模型加载失败：{exc}")
            return False

        detail = "CPU 就绪"
        if self._prefer_gpu and not has_cuda:
            detail = "CPU 就绪（未检测到 CUDA）"
        self._emit_status(STATUS_CPU, detail)
        log.info("OCR 使用 CPU（%s）", detail)
        return True

    def _warmup(self) -> None:
        """跑一张小图，确保 onnx 会话真正建立，避免首次框选卡顿。"""
        try:
            canvas = np.full((96, 320, 3), 255, dtype=np.uint8)
            self._engine(canvas)
            log.info("OCR 预热完成")
        except Exception as exc:
            log.warning("OCR 预热失败：%s", exc)

    def _infer(self, image_rgb: np.ndarray) -> list[OcrLine]:
        if image_rgb.ndim == 3 and image_rgb.shape[2] == 4:
            image_rgb = image_rgb[:, :, :3]

        # 屏幕上的小字直接识别容易错，短边放大一次收益明显
        scale = 1.0
        height, width = image_rgb.shape[:2]
        if 0 < max(height, width) < 700:
            try:
                import cv2

                scale = 2.0
                image_rgb = cv2.resize(
                    image_rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC
                )
            except Exception as exc:
                log.warning("预处理放大失败，按原尺寸识别：%s", exc)
                scale = 1.0

        # RapidOCR 内部按 OpenCV 习惯处理 BGR
        bgr = np.ascontiguousarray(image_rgb[:, :, ::-1])
        raw = self._engine(bgr)
        lines = _to_lines(raw)

        if scale != 1.0:
            for line in lines:
                line.x1 /= scale
                line.x2 /= scale
                line.y1 /= scale
                line.y2 /= scale
        return lines


class OcrEngine(QObject):
    """对外门面：状态、提交任务、结果信号。"""

    status_changed = Signal(str, str)  # status, 中文描述
    recognized = Signal(int, object, str)  # request_id, list[OcrLine], 合并后的文本
    failed = Signal(int, str)

    def __init__(self, use_gpu: bool = True, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._next_id = 0
        self._pending: dict[int, int] = {}  # request_id -> 图像宽度
        self._worker = _OcrWorker(use_gpu=use_gpu, parent=self)
        self._worker.status_changed.connect(self.status_changed.emit)
        self._worker.recognized.connect(self._on_recognized)
        self._worker.failed.connect(self.failed.emit)

    @property
    def status(self) -> str:
        return self._worker.active_status

    @property
    def status_text(self) -> str:
        return _STATUS_TEXT.get(self._worker.active_status, "未知")

    def start(self) -> None:
        if not self._worker.isRunning():
            self._worker.start()

    def request(self, image_rgb: np.ndarray) -> int:
        request_id = self._next_id
        self._next_id += 1
        width = int(image_rgb.shape[1]) if image_rgb.ndim >= 2 else 0
        self._pending[request_id] = width
        self._worker.submit(request_id, image_rgb)
        return request_id

    def _on_recognized(self, request_id: int, lines: list[OcrLine]) -> None:
        width = self._pending.pop(request_id, 0)
        text = build_text(lines, width)
        self.recognized.emit(request_id, lines, text)

    def shutdown(self) -> None:
        self._worker.shutdown()
        if not self._worker.wait(6000):
            log.warning("OCR 线程未能正常结束")
