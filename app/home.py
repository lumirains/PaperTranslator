"""主界面：论文列表。

启动后先看到这里，双击进入阅读器；拖入 PDF 或点「打开 PDF」直接读。
关闭窗口收进托盘，不退出程序。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .config import AppConfig
from .library import PaperEntry, describe_time, scan_papers
from .notes import open_folder
from .ui_theme import COLORS, FONT_FAMILY, make_app_icon

log = logging.getLogger(__name__)

ITEM_HEIGHT = 62


class PaperDelegate(QStyledItemDelegate):
    """两行卡片：文件名 + 「几条便签 · 什么时候看过」。"""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, ITEM_HEIGHT)

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802
        entry = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, PaperEntry):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(option.rect).adjusted(10.0, 4.0, -10.0, -4.0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if selected:
            background = QColor(COLORS["bg_hover"])
            border = QColor(COLORS["accent"])
        elif hovered:
            background = QColor(COLORS["bg_hover"])
            border = QColor(COLORS["border_strong"])
        else:
            background = QColor(COLORS["bg_alt"])
            border = QColor(COLORS["border"])

        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        painter.fillPath(path, background)
        painter.setPen(QPen(border, 1.0))
        painter.drawPath(path)

        inner_width = rect.width() - 28.0

        name_font = QFont(FONT_FAMILY)
        name_font.setPointSizeF(10.5)
        name_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor(COLORS["text"]))
        name_rect = QRectF(rect.left() + 14.0, rect.top() + 9.0, inner_width, 20.0)
        name = QFontMetrics(name_font).elidedText(
            entry.name, Qt.TextElideMode.ElideRight, int(inner_width)
        )
        painter.drawText(
            name_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name
        )

        meta_font = QFont(FONT_FAMILY)
        meta_font.setPointSizeF(8.5)
        painter.setFont(meta_font)
        painter.setPen(QColor(COLORS["text_dim"]))
        meta_rect = QRectF(rect.left() + 14.0, rect.top() + 31.0, inner_width, 18.0)
        meta = f"{entry.note_count} 条便签 · {describe_time(entry)}"
        painter.drawText(
            meta_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, meta
        )
        painter.restore()


class HomeWindow(QMainWindow):
    open_pdf_requested = Signal()
    settings_requested = Signal()
    paper_open_requested = Signal(str)
    papers_dropped = Signal(list)

    def __init__(self, cfg: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._quitting = False
        self._build_ui()
        self.refresh()

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        self.setWindowTitle("PaperTranslator")
        self.setWindowIcon(make_app_icon())
        self.resize(760, 620)
        self.setAcceptDrops(True)

        central = QWidget(self)
        central.setObjectName("Panel")
        self.setCentralWidget(central)

        layout = QVBoxLayout(central)
        layout.setContentsMargins(20, 16, 20, 14)
        layout.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(8)

        title = QLabel("论文", central)
        title.setObjectName("H1")
        header.addWidget(title)

        subtitle = QLabel("双击打开，也可以把 PDF 拖进来", central)
        subtitle.setObjectName("Hint")
        header.addWidget(subtitle)
        header.addStretch(1)

        self._btn_refresh = QPushButton("刷新", central)
        self._btn_refresh.setObjectName("Ghost")
        self._btn_refresh.clicked.connect(self.refresh)
        header.addWidget(self._btn_refresh)

        btn_settings = QPushButton("设置", central)
        btn_settings.setObjectName("Ghost")
        btn_settings.clicked.connect(self.settings_requested.emit)
        header.addWidget(btn_settings)

        btn_open = QPushButton("打开 PDF", central)
        btn_open.setObjectName("Primary")
        btn_open.clicked.connect(self.open_pdf_requested.emit)
        header.addWidget(btn_open)

        layout.addLayout(header)

        self._list = QListWidget(central)
        self._list.setObjectName("Papers")
        self._list.setItemDelegate(PaperDelegate(self._list))
        self._list.setMouseTracking(True)
        self._list.setUniformItemSizes(True)
        self._list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self._list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self._list.setFrameShape(QListWidget.Shape.NoFrame)
        self._list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self._list.customContextMenuRequested.connect(self._on_context_menu)
        self._list.itemActivated.connect(self._on_item_activated)
        layout.addWidget(self._list, 1)

        self._empty = QLabel(
            "还没有论文\n\n把 PDF 拖进来，或在设置里配置论文目录", central
        )
        self._empty.setObjectName("Empty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty, 1)

        self._footer = QLabel("", central)
        self._footer.setObjectName("Hint")
        layout.addWidget(self._footer)

    # ---------------------------------------------------------- 数据
    def set_config(self, cfg: AppConfig) -> None:
        self._cfg = cfg
        self.refresh()

    def refresh(self) -> None:
        entries = scan_papers(self._cfg.library.dirs, self._cfg.library.recent)
        self._list.clear()
        for entry in entries:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setSizeHint(QSize(0, ITEM_HEIGHT))
            item.setToolTip(str(entry.path))
            self._list.addItem(item)

        has_papers = bool(entries)
        self._list.setVisible(has_papers)
        self._empty.setVisible(not has_papers)

        dirs = self._cfg.library.dirs
        if dirs:
            self._footer.setText("论文目录：" + "；".join(dirs))
        else:
            self._footer.setText("未配置论文目录，只显示最近打开过的论文（可在设置里添加）")

    def show_home(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.refresh()

    def set_quitting(self) -> None:
        self._quitting = True

    # ---------------------------------------------------------- 交互
    def _on_item_activated(self, item: QListWidgetItem) -> None:
        entry = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(entry, PaperEntry):
            self.paper_open_requested.emit(str(entry.path))

    def _on_context_menu(self, pos) -> None:
        item = self._list.itemAt(pos)
        if item is None:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, PaperEntry):
            return

        menu = QMenu(self)
        act_open = menu.addAction("打开")
        act_folder = menu.addAction("在资源管理器中显示")
        chosen = menu.exec(self._list.viewport().mapToGlobal(pos))
        if chosen is act_open:
            self.paper_open_requested.emit(str(entry.path))
        elif chosen is act_folder:
            try:
                open_folder(entry.path.parent)
            except Exception as exc:
                log.error("打开目录失败：%s", exc)

    # ---------------------------------------------------------- 拖放
    def _pdf_paths(self, event) -> list[str]:
        paths: list[str] = []
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() == ".pdf" and path.is_file():
                paths.append(str(path))
        return paths

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if self._pdf_paths(event):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        paths = self._pdf_paths(event)
        if paths:
            event.acceptProposedAction()
            self.papers_dropped.emit(paths)
            return
        super().dropEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting:
            super().closeEvent(event)
            return
        event.ignore()
        self.hide()
