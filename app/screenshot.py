"""全屏框选遮罩与高分屏精确裁剪。

混合 DPI 下的正确性来自「按屏独立闭环」：
- Win32 取每块显示器的物理矩形与设备名；
- mss 按物理矩形逐屏抓图，此刻画面冻结，作为遮罩背景；
- 每屏一个遮罩窗口，几何用 Qt 逻辑坐标；
- 拖拽得到的是该屏内的逻辑矩形，乘该屏 devicePixelRatio 后，
  直接切已经抓好的物理图像。

任何「全局坐标线性换算」在混合缩放（例如 150% + 100%）下都会错位，所以这里不做。
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass

import mss
import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen, QScreen
from PySide6.QtWidgets import QApplication, QWidget

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- Win32 显示器枚举


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", ctypes.c_ulong),
        ("szDevice", ctypes.c_wchar * 32),
    ]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_RECT), ctypes.c_ssize_t
)


@dataclass(frozen=True)
class MonitorInfo:
    device: str
    left: int
    top: int
    width: int
    height: int

    @property
    def size(self) -> tuple[int, int]:
        return self.width, self.height


def _norm_device(name: str) -> str:
    return (name or "").replace("\\", "").replace(".", "").strip().upper()


def enumerate_monitors() -> list[MonitorInfo]:
    """枚举物理显示器。进程为 per-monitor DPI aware 时得到的是物理像素。"""
    monitors: list[MonitorInfo] = []
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.EnumDisplayMonitors.argtypes = [
            wintypes.HDC,
            ctypes.POINTER(_RECT),
            _MONITORENUMPROC,
            ctypes.c_ssize_t,
        ]
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFOEXW)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL

        def _callback(hmonitor, hdc, lprect, lparam):  # noqa: ANN001
            info = _MONITORINFOEXW()
            info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
            if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
                r = info.rcMonitor
                monitors.append(
                    MonitorInfo(
                        device=info.szDevice,
                        left=int(r.left),
                        top=int(r.top),
                        width=int(r.right - r.left),
                        height=int(r.bottom - r.top),
                    )
                )
            return 1

        user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(_callback), 0)
    except Exception as exc:
        log.error("枚举显示器失败：%s", exc)
    return monitors


def get_foreground_window_title() -> str:
    """截图发起瞬间的前台窗口标题，用于猜 PDF 来源。必须在遮罩抢焦点前调用。"""
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = int(user32.GetWindowTextLengthW(hwnd))
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value.strip()
    except Exception as exc:
        log.warning("读取前台窗口标题失败：%s", exc)
        return ""


def grab_monitors(monitors: list[MonitorInfo]) -> dict[str, np.ndarray]:
    """按物理矩形抓图，返回 {设备名: RGB ndarray}。"""
    shots: dict[str, np.ndarray] = {}
    try:
        with mss.mss() as sct:
            for mon in monitors:
                if mon.width <= 0 or mon.height <= 0:
                    continue
                raw = sct.grab(
                    {
                        "left": mon.left,
                        "top": mon.top,
                        "width": mon.width,
                        "height": mon.height,
                    }
                )
                arr = np.frombuffer(raw.rgb, dtype=np.uint8).reshape(
                    raw.height, raw.width, 3
                )
                shots[mon.device] = arr.copy()
    except Exception as exc:
        log.error("抓屏失败：%s", exc)
    return shots


# ---------------------------------------------------------------- 结果对象


@dataclass
class SelectionResult:
    image: np.ndarray  # RGB，物理像素
    monitor: MonitorInfo
    logical_rect: tuple[int, int, int, int]  # 该屏内逻辑坐标 (x, y, w, h)
    physical_rect: tuple[int, int, int, int]  # 虚拟桌面物理坐标
    screen_name: str
    source_window: str = ""


# ---------------------------------------------------------------- 遮罩窗口


class _OverlayWindow(QWidget):
    def __init__(
        self,
        controller: "SelectionController",
        screen: QScreen,
        monitor: MonitorInfo,
        frozen: np.ndarray,
    ) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._controller = controller
        self._screen = screen
        self._monitor = monitor
        self._frozen = frozen
        self._origin: QPoint | None = None
        self._current: QPoint | None = None

        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(False)
        self.setGeometry(screen.geometry())

        # 用 tobytes() 而不是 memoryview：PySide6 对 memoryview 的构造不可靠，
        # 一旦 QImage 为空，drawImage 会静默失败，遮罩就只剩窗口默认的白底。
        data = frozen.tobytes()
        image = QImage(
            data,
            frozen.shape[1],
            frozen.shape[0],
            frozen.shape[1] * 3,
            QImage.Format.Format_RGB888,
        )
        # 必须 copy：Python bytes 的生命周期不归 Qt 管
        self._qimage = image.copy()
        if self._qimage.isNull():
            log.error("冻结画面转换失败，遮罩将退化为纯色")

    # ---------------------------------------------------------- 绘制
    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        target = self.rect()
        if self._qimage.isNull():
            # 图像异常时至少给一个可见的暗色遮罩，不要变成刺眼的白屏
            painter.fillRect(target, QColor(0, 0, 0, 200))
            painter.end()
            return

        painter.drawImage(target, self._qimage)
        painter.fillRect(target, QColor(0, 0, 0, 173))

        selection = self._selection_rect()
        if selection.isValid() and selection.width() > 0 and selection.height() > 0:
            painter.save()
            painter.setClipRect(selection)
            painter.drawImage(target, self._qimage)
            painter.restore()

            painter.setPen(QPen(QColor(0, 0, 0, 140), 1))
            painter.drawRect(selection.adjusted(-1, -1, 1, 1))
            painter.setPen(QPen(QColor("#5B8CFF"), 1))
            painter.drawRect(selection)

            self._draw_badge(painter, selection)

        painter.end()

    def _draw_badge(self, painter: QPainter, selection: QRect) -> None:
        dpr = self._dpr()
        width = round(selection.width() * dpr)
        height = round(selection.height() * dpr)
        text = f"{width} × {height}"

        font = QFont("Consolas", 9)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        badge_w = metrics.horizontalAdvance(text) + 14
        badge_h = metrics.height() + 6

        x = selection.x() + 6
        y = selection.y() + 6
        if y + badge_h > self.height():
            y = max(0, selection.bottom() - badge_h - 6)
        if x + badge_w > self.width():
            x = max(0, selection.right() - badge_w - 6)

        badge = QRect(int(x), int(y), int(badge_w), int(badge_h))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(10, 12, 16, 224))
        painter.drawRoundedRect(badge, 4, 4)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, text)

    def _selection_rect(self) -> QRect:
        if self._origin is None or self._current is None:
            return QRect()
        return QRect(self._origin, self._current).normalized()

    def _dpr(self) -> float:
        try:
            ratio = float(self._screen.devicePixelRatio())
        except Exception:
            ratio = 1.0
        return ratio if ratio > 0 else 1.0

    # ---------------------------------------------------------- 鼠标
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._controller.cancel()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._origin is None:
            return
        point = event.position().toPoint()
        point.setX(max(0, min(point.x(), self.width() - 1)))
        point.setY(max(0, min(point.y(), self.height() - 1)))
        self._current = point
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        self.mouseMoveEvent(event)
        self._finish()

    # ---------------------------------------------------------- 判定
    def _finish(self) -> None:
        selection = self._selection_rect()
        if selection.width() < 4 or selection.height() < 4:
            self._controller.cancel()
            return

        dpr = self._dpr()
        frozen_h, frozen_w = self._frozen.shape[:2]

        x0 = max(0, min(round(selection.x() * dpr), frozen_w - 1))
        y0 = max(0, min(round(selection.y() * dpr), frozen_h - 1))
        x1 = max(x0 + 1, min(round((selection.x() + selection.width()) * dpr), frozen_w))
        y1 = max(y0 + 1, min(round((selection.y() + selection.height()) * dpr), frozen_h))

        crop = self._frozen[y0:y1, x0:x1].copy()
        if crop.size == 0:
            self._controller.cancel()
            return

        result = SelectionResult(
            image=crop,
            monitor=self._monitor,
            logical_rect=(selection.x(), selection.y(), selection.width(), selection.height()),
            physical_rect=(
                self._monitor.left + x0,
                self._monitor.top + y0,
                x1 - x0,
                y1 - y0,
            ),
            screen_name=self._screen.name(),
        )
        self._controller.finish(result)


# ---------------------------------------------------------------- 控制器


class SelectionController(QObject):
    """管理所有屏幕上的遮罩窗口，保证同一时刻只存在一组。"""

    finished = Signal(object)  # SelectionResult | None

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._windows: list[_OverlayWindow] = []
        self._active = False
        self._source_window = ""
        self._filter_installed = False

    @property
    def active(self) -> bool:
        return self._active

    @property
    def source_window(self) -> str:
        return self._source_window

    # ---------------------------------------------------------- 生命周期
    def start(self) -> bool:
        if self._active:
            return False

        # 必须在遮罩抢焦点之前记录来源窗口
        self._source_window = get_foreground_window_title()

        screens = list(QGuiApplication.screens())
        monitors = enumerate_monitors()
        if not screens or not monitors:
            log.error("没有可用显示器")
            return False

        pairs = self._match(screens, monitors)
        if not pairs:
            log.error("显示器匹配失败")
            return False

        frozen_map = grab_monitors([mon for _, mon in pairs])
        if not frozen_map:
            log.error("抓屏结果为空")
            return False

        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)
            self._filter_installed = True

        self._active = True
        for screen, monitor in pairs:
            frozen = frozen_map.get(monitor.device)
            if frozen is None:
                continue
            window = _OverlayWindow(self, screen, monitor, frozen)
            window.show()
            window.raise_()
            window.activateWindow()
            self._windows.append(window)

        if self._windows:
            self._windows[-1].setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self._cleanup()
            return False

        log.info("遮罩已启动，共 %d 屏", len(self._windows))
        return True

    def _match(
        self, screens: list[QScreen], monitors: list[MonitorInfo]
    ) -> list[tuple[QScreen, MonitorInfo]]:
        """把 Qt 的 QScreen 与 Win32 显示器配对，优先按设备名。"""
        by_device = {_norm_device(m.device): m for m in monitors}
        pairs: list[tuple[QScreen, MonitorInfo]] = []
        used: set[str] = set()

        for screen in screens:
            monitor = by_device.get(_norm_device(screen.name()))
            if monitor is not None and monitor.device not in used:
                pairs.append((screen, monitor))
                used.add(monitor.device)

        # 设备名对不上时按物理尺寸兜底
        remaining = [m for m in monitors if m.device not in used]
        for screen in screens:
            if any(s is screen for s, _ in pairs):
                continue
            geometry = screen.geometry()
            dpr = float(screen.devicePixelRatio() or 1.0)
            expected = (round(geometry.width() * dpr), round(geometry.height() * dpr))
            for monitor in remaining:
                if monitor.size == expected:
                    pairs.append((screen, monitor))
                    remaining.remove(monitor)
                    used.add(monitor.device)
                    log.warning("显示器按尺寸兜底匹配：%s", screen.name())
                    break

        # 仍剩余的（例如虚拟显示器），用逻辑坐标乘 dpr 构造一个
        for screen in screens:
            if any(s is screen for s, _ in pairs):
                continue
            geometry = screen.geometry()
            dpr = float(screen.devicePixelRatio() or 1.0)
            pairs.append(
                (
                    screen,
                    MonitorInfo(
                        device=screen.name(),
                        left=round(geometry.x() * dpr),
                        top=round(geometry.y() * dpr),
                        width=round(geometry.width() * dpr),
                        height=round(geometry.height() * dpr),
                    ),
                )
            )
            log.warning("显示器使用推算矩形：%s", screen.name())

        return pairs

    # ---------------------------------------------------------- 结束
    def finish(self, result: SelectionResult) -> None:
        if not self._active:
            return
        result.source_window = self._source_window
        self._cleanup()
        log.info(
            "框选完成：%s %dx%d",
            result.screen_name,
            result.physical_rect[2],
            result.physical_rect[3],
        )
        self.finished.emit(result)

    def cancel(self) -> None:
        if not self._active:
            return
        self._cleanup()
        log.info("框选已取消")
        self.finished.emit(None)

    def _cleanup(self) -> None:
        self._active = False
        if self._filter_installed:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._filter_installed = False
        for window in self._windows:
            window.hide()
            window.deleteLater()
        self._windows.clear()

    # ---------------------------------------------------------- Esc
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if (
            self._active
            and event.type() == QEvent.Type.KeyPress
            and event.key() == Qt.Key.Key_Escape
        ):
            self.cancel()
            return True
        return False
