"""无边框置顶结果窗：加载态、译文、错误态三合一。

只 hide 不销毁，保证下一次触发能立刻出现。
"""

from __future__ import annotations

import logging
import re

from PySide6.QtCore import QEvent, QPoint, QTimer, Qt, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QMouseEvent, QTextCursor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .ui_theme import apply_shadow

log = logging.getLogger(__name__)

_MD_PATTERN = re.compile(r"(\*\*|^#{1,6}\s|^\s*[-*+]\s|`|\|.*\|)", re.MULTILINE)


class ResultPopup(QWidget):
    copy_requested = Signal()
    cancel_requested = Signal()
    retry_requested = Signal()
    sticky_requested = Signal()
    closed = Signal()

    def __init__(self, width: int = 460, max_height: int = 620, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setFixedWidth(width)
        self._max_body_height = max(160, max_height - 140)
        self._pinned = False
        self._drag_offset: QPoint | None = None
        self._draft = ""
        self._state = "idle"
        self._dots = 0

        self._timer = QTimer(self)
        self._timer.setInterval(420)
        self._timer.timeout.connect(self._tick_loading)

        self._build_ui()

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 16)  # 给阴影留空间
        outer.setSpacing(0)

        self._card = QFrame(self)
        self._card.setObjectName("Card")
        apply_shadow(self._card)
        outer.addWidget(self._card)

        card_layout = QVBoxLayout(self._card)
        card_layout.setContentsMargins(14, 10, 10, 12)
        card_layout.setSpacing(6)

        # ---- 顶栏（拖拽区）
        header = QHBoxLayout()
        header.setSpacing(2)
        self._model_label = QLabel("", self._card)
        self._model_label.setObjectName("Meta")
        header.addWidget(self._model_label)
        header.addStretch(1)

        self._btn_sticky = self._ghost_button("▤", "贴到 PDF 上（手动放置便签）")
        self._btn_sticky.clicked.connect(self.sticky_requested.emit)
        self._btn_sticky.setEnabled(False)
        header.addWidget(self._btn_sticky)

        self._btn_pin = self._ghost_button("⌖", "固定窗口（不自动隐藏）", checkable=True)
        self._btn_pin.toggled.connect(self._on_pin_toggled)
        header.addWidget(self._btn_pin)

        self._btn_copy = self._ghost_button("⧉", "复制译文")
        self._btn_copy.clicked.connect(self.copy_requested.emit)
        header.addWidget(self._btn_copy)

        self._btn_close = self._ghost_button("✕", "关闭")
        self._btn_close.clicked.connect(self._on_close)
        header.addWidget(self._btn_close)

        card_layout.addLayout(header)

        # ---- 正文
        self._browser = QTextBrowser(self._card)
        self._browser.setObjectName("Body")
        self._browser.setOpenExternalLinks(True)
        self._browser.setFrameShape(QFrame.Shape.NoFrame)
        self._browser.setMinimumHeight(56)
        self._browser.setFixedHeight(96)
        self._browser.document().setDocumentMargin(0)
        card_layout.addWidget(self._browser)

        # ---- 错误提示
        self._error = QLabel("", self._card)
        self._error.setObjectName("Error")
        self._error.setWordWrap(True)
        self._error.hide()
        card_layout.addWidget(self._error)

        # ---- 底部操作
        footer = QHBoxLayout()
        footer.setSpacing(6)
        footer.addStretch(1)

        self._btn_cancel = self._ghost_button("取消", "取消本次翻译")
        self._btn_cancel.clicked.connect(self.cancel_requested.emit)
        self._btn_cancel.hide()
        footer.addWidget(self._btn_cancel)

        self._btn_retry = self._ghost_button("重试", "重新发起翻译")
        self._btn_retry.clicked.connect(self.retry_requested.emit)
        self._btn_retry.hide()
        footer.addWidget(self._btn_retry)

        card_layout.addLayout(footer)

    def _ghost_button(self, text: str, tooltip: str, checkable: bool = False) -> QPushButton:
        button = QPushButton(text, self._card)
        button.setObjectName("Ghost")
        button.setToolTip(tooltip)
        button.setCheckable(checkable)
        button.setFixedSize(24, 24)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setStyleSheet("font-family: 'Segoe UI Symbol'; font-size: 13px; padding: 0;")
        return button

    # ---------------------------------------------------------- 状态切换
    def show_loading(self, model_text: str) -> None:
        self._state = "loading"
        self._model_label.setText(model_text)
        self._error.hide()
        self._btn_cancel.show()
        self._btn_retry.hide()
        self._btn_copy.setEnabled(False)
        self._btn_sticky.setEnabled(False)
        self._dots = 0
        self._browser.setPlainText("正在翻译…")
        self._set_body_height(72)
        self._timer.start()
        self._present()

    def show_pending_ocr(self) -> None:
        """OCR 识别中：此时还不知道模型名。"""
        self._state = "ocr"
        self._model_label.setText("识别中")
        self._error.hide()
        self._btn_cancel.show()
        self._btn_retry.hide()
        self._btn_copy.setEnabled(False)
        self._btn_sticky.setEnabled(False)
        self._dots = 0
        self._browser.setPlainText("正在识别文字…")
        self._set_body_height(72)
        self._timer.start()
        self._present()

    def show_result(self, text: str, model_text: str) -> None:
        self._timer.stop()
        self._state = "result"
        self._draft = text or ""
        self._model_label.setText(model_text)
        self._error.hide()
        self._btn_cancel.hide()
        self._btn_retry.hide()
        self._btn_copy.setEnabled(bool(self._draft))
        self._btn_sticky.setEnabled(bool(self._draft))

        if _MD_PATTERN.search(self._draft):
            try:
                self._browser.setMarkdown(self._draft)
            except Exception:
                self._browser.setPlainText(self._draft)
        else:
            self._browser.setPlainText(self._draft)

        self._browser.moveCursor(QTextCursor.MoveOperation.Start)
        QTimer.singleShot(0, self._fit_content)

    def show_error(self, message: str, retryable: bool = True, model_text: str = "") -> None:
        self._timer.stop()
        self._state = "error"
        self._model_label.setText(model_text or "出错了")
        self._browser.setPlainText("")
        self._set_body_height(56)
        self._error.setText(message)
        self._error.show()
        self._btn_cancel.hide()
        self._btn_retry.setVisible(bool(retryable))
        self._btn_copy.setEnabled(False)
        self._btn_sticky.setEnabled(False)
        self._present()

    def _tick_loading(self) -> None:
        self._dots = (self._dots + 1) % 4
        prefix = "正在识别文字" if self._state == "ocr" else "正在翻译"
        self._browser.setPlainText(prefix + "…" if self._dots == 0 else prefix + "." * self._dots)

    # ---------------------------------------------------------- 尺寸与定位
    def _set_body_height(self, height: int) -> None:
        self._browser.setFixedHeight(int(max(56, min(height, self._max_body_height))))
        self.adjustSize()

    def _fit_content(self) -> None:
        viewport_width = max(120, self._browser.viewport().width())
        document = self._browser.document()
        document.setTextWidth(viewport_width)
        height = int(document.size().height()) + 8
        self._set_body_height(height)
        self._browser.verticalScrollBar().setValue(0)

    def _present(self) -> None:
        self._place_near_cursor()
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def _place_near_cursor(self) -> None:
        self.adjustSize()
        cursor = QCursor.pos()
        screen = QGuiApplication.screenAt(cursor) or QGuiApplication.primaryScreen()
        if screen is None:
            return
        available = screen.availableGeometry()
        width = self.width()
        height = self.height()

        x = cursor.x() + 18
        y = cursor.y() + 18
        if x + width > available.right():
            x = cursor.x() - width - 18
        if y + height > available.bottom():
            y = cursor.y() - height - 18
        x = max(available.left(), min(x, available.right() - width))
        y = max(available.top(), min(y, available.bottom() - height))
        self.move(int(x), int(y))

    # ---------------------------------------------------------- 交互
    def _on_pin_toggled(self, checked: bool) -> None:
        self._pinned = checked

    def _on_close(self) -> None:
        self.hide()
        self.closed.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.closed.emit()
            return
        super().keyPressEvent(event)

    def event(self, event) -> bool:  # noqa: N802
        # 未固定时，失去激活即隐藏（点击窗口外部会触发）
        if (
            event.type() == QEvent.Type.WindowDeactivate
            and not self._pinned
            and self._state != "idle"
            and self.isVisible()
        ):
            self.hide()
            self.closed.emit()
        return super().event(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            y = event.position().toPoint().y()
            if y <= 46:  # 顶栏区域才可拖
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

    # ---------------------------------------------------------- 对外
    @property
    def current_text(self) -> str:
        return self._draft

    def copy_to_clipboard(self) -> bool:
        if not self._draft:
            return False
        clipboard = QGuiApplication.clipboard()
        if clipboard is None:
            return False
        clipboard.setText(self._draft)
        return True

    def reset(self) -> None:
        self._timer.stop()
        self._state = "idle"
        self._draft = ""
        self._browser.clear()
        self._error.hide()
        self._btn_cancel.hide()
        self._btn_retry.hide()
        self._btn_copy.setEnabled(False)
