"""主界面：论文库。

启动后先看到这里，双击进入阅读器；拖入 PDF 或点「打开 PDF」直接读。
支持搜索与「有便签」筛选。关闭窗口收进托盘，不退出程序。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QThread, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .config import AppConfig
from .library import PaperEntry, describe_time, scan_papers
from .notes import open_folder
from .ui_theme import COLORS, FONT_FAMILY, ICON_PNG, make_app_icon

log = logging.getLogger(__name__)

ITEM_HEIGHT = 74


class _ScanWorker(QThread):
    """后台扫盘：论文库变大后不再在主线程上逐个读 JSON。"""

    done = Signal(int, object)

    def __init__(
        self, generation: int, dirs: list[str], recent: list[str], hidden: list[str]
    ) -> None:
        super().__init__()
        self._generation = generation
        self._dirs = dirs
        self._recent = recent
        self._hidden = hidden

    def run(self) -> None:  # noqa: D401
        try:
            entries = scan_papers(self._dirs, self._recent, hidden=self._hidden)
        except Exception:
            log.exception("扫描论文库失败")
            entries = None
        self.done.emit(self._generation, entries)


def _title_of(entry: PaperEntry) -> str:
    name = entry.name
    return name[:-4] if name.lower().endswith(".pdf") else name


class PaperDelegate(QStyledItemDelegate):
    """论文卡片：纸页徽章 + 标题/元信息 + 便签数胶囊 + 悬停箭头。"""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, ITEM_HEIGHT)

    def paint(self, painter: QPainter, option, index) -> None:  # noqa: N802
        entry = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, PaperEntry):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        rect = QRectF(option.rect).adjusted(2.0, 4.0, -2.0, -4.0)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)

        if selected:
            background, border, width = QColor("#FAF2E4"), QColor(COLORS["accent"]), 1.5
        elif hovered:
            background, border, width = QColor("#FFFBF2"), QColor(COLORS["border_strong"]), 1.0
        else:
            background, border, width = QColor(COLORS["bg_alt"]), QColor(COLORS["border"]), 1.0

        path = QPainterPath()
        path.addRoundedRect(rect, 12.0, 12.0)
        painter.fillPath(path, background)
        painter.setPen(QPen(border, width))
        painter.drawPath(path)

        self._paint_badge(painter, rect, entry.note_count > 0)
        right_edge = self._paint_right(painter, rect, entry, hovered or selected)
        self._paint_text(painter, rect, entry, right_edge)
        painter.restore()

    def _paint_badge(self, painter: QPainter, rect: QRectF, has_notes: bool) -> None:
        """36×44 纸页徽章：右上折角 + PDF 字样；有便签时用陶橙强调。"""
        left = rect.left() + 16.0
        top = rect.center().y() - 22.0
        page = QRectF(left, top, 36.0, 44.0)
        fold = 10.0
        outline = QColor(COLORS["accent"] if has_notes else COLORS["border_strong"])
        fill = QColor("#FBF1DE" if has_notes else COLORS["bg"])

        shape = QPolygonF(
            [
                QPointF(page.left(), page.top()),
                QPointF(page.right() - fold, page.top()),
                QPointF(page.right(), page.top() + fold),
                QPointF(page.right(), page.bottom()),
                QPointF(page.left(), page.bottom()),
            ]
        )
        painter.setPen(QPen(outline, 1.2))
        painter.setBrush(fill)
        painter.drawPolygon(shape)
        painter.setBrush(outline if has_notes else QColor(COLORS["scroll"]))
        painter.drawPolygon(
            QPolygonF(
                [
                    QPointF(page.right() - fold, page.top()),
                    QPointF(page.right() - fold, page.top() + fold),
                    QPointF(page.right(), page.top() + fold),
                ]
            )
        )

        font = QFont(FONT_FAMILY)
        font.setPixelSize(10)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.setPen(QColor(COLORS["accent"] if has_notes else COLORS["text_faint"]))
        painter.drawText(
            QRectF(page.left(), page.top() + 16.0, page.width(), 22.0),
            Qt.AlignmentFlag.AlignCenter,
            "PDF",
        )

    def _paint_right(
        self, painter: QPainter, rect: QRectF, entry: PaperEntry, active: bool
    ) -> float:
        """右侧：便签数胶囊 + 悬停/选中箭头；返回文字区右边界。"""
        has_notes = entry.note_count > 0
        arrow_x = rect.right() - 26.0

        if active:
            painter.setPen(QPen(QColor(COLORS["accent"]), 1.8, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            cy = rect.center().y()
            painter.drawLine(QPointF(arrow_x, cy - 5.0), QPointF(arrow_x + 5.0, cy))
            painter.drawLine(QPointF(arrow_x + 5.0, cy), QPointF(arrow_x, cy + 5.0))

        font = QFont(FONT_FAMILY)
        font.setPointSizeF(8.5)
        font.setWeight(QFont.Weight.DemiBold if has_notes else QFont.Weight.Normal)
        text = f"{entry.note_count} 条便签"
        pill_w = QFontMetrics(font).horizontalAdvance(text) + 26.0
        pill = QRectF(arrow_x - 14.0 - pill_w, rect.center().y() - 12.0, pill_w, 24.0)

        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill, 12.0, 12.0)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if has_notes:
            painter.fillPath(pill_path, QColor(169, 112, 31, 30))
            painter.setPen(QPen(QColor(169, 112, 31, 90), 1.0))
            painter.drawPath(pill_path)
            painter.setPen(QColor(COLORS["accent"]))
        else:
            painter.setPen(QPen(QColor(COLORS["border"]), 1.0))
            painter.drawPath(pill_path)
            painter.setPen(QColor(COLORS["text_faint"]))
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)
        return pill.left() - 14.0

    def _paint_text(
        self, painter: QPainter, rect: QRectF, entry: PaperEntry, right_edge: float
    ) -> None:
        left = rect.left() + 16.0 + 36.0 + 16.0
        width = max(40.0, right_edge - left)

        title_font = QFont(FONT_FAMILY)
        title_font.setPointSizeF(10.5)
        title_font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(title_font)
        painter.setPen(QColor(COLORS["text"]))
        title = QFontMetrics(title_font).elidedText(
            _title_of(entry), Qt.TextElideMode.ElideRight, int(width)
        )
        painter.drawText(
            QRectF(left, rect.top() + 12.0, width, 22.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )

        meta_font = QFont(FONT_FAMILY)
        meta_font.setPointSizeF(8.5)
        painter.setFont(meta_font)
        painter.setPen(QColor(COLORS["text_dim"]))
        folder = entry.path.parent.name or str(entry.path.parent)
        meta = QFontMetrics(meta_font).elidedText(
            f"{folder} · {describe_time(entry)}", Qt.TextElideMode.ElideRight, int(width)
        )
        painter.drawText(
            QRectF(left, rect.top() + 36.0, width, 18.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            meta,
        )


class HomeWindow(QMainWindow):
    open_pdf_requested = Signal()
    settings_requested = Signal()
    paper_open_requested = Signal(str)
    paper_remove_requested = Signal(str)
    papers_dropped = Signal(list)

    def __init__(self, cfg: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cfg = cfg
        self._quitting = False
        self._all_entries: list[PaperEntry] = []
        self._filter_mode = "all"
        self._scan_gen = 0
        self._scan_workers: set[_ScanWorker] = set()
        self._build_ui()
        self.refresh()

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        self.setWindowTitle("PaperTranslator")
        self.setWindowIcon(make_app_icon())
        self.resize(820, 640)
        self.setMinimumSize(640, 460)
        self.setAcceptDrops(True)

        central = QWidget(self)
        central.setObjectName("Panel")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_header(central))

        body = QVBoxLayout()
        body.setContentsMargins(20, 14, 20, 12)
        body.setSpacing(10)
        body.addWidget(self._build_drop_banner(central))
        body.addLayout(self._build_filter_row(central))
        body.addWidget(self._build_list(central), 1)
        body.addWidget(self._build_empty(central), 1)
        root.addLayout(body, 1)

        root.addWidget(self._build_footer(central))

    def _build_header(self, parent: QWidget) -> QWidget:
        header = QFrame(parent)
        header.setObjectName("HomeHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(20, 12, 20, 12)
        row.setSpacing(10)

        emblem = QLabel(header)
        emblem.setFixedSize(34, 34)
        if ICON_PNG.is_file():
            pix = QPixmap(str(ICON_PNG)).scaled(
                34,
                34,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            emblem.setPixmap(pix)
        row.addWidget(emblem)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        brand = QLabel("PaperTranslator", header)
        brand.setObjectName("HomeBrand")
        tagline = QLabel("原文留在纸上，译文落在纸边", header)
        tagline.setObjectName("HomeTagline")
        titles.addWidget(brand)
        titles.addWidget(tagline)
        row.addLayout(titles)
        row.addStretch(1)

        self._search = QLineEdit(header)
        self._search.setObjectName("HomeSearch")
        self._search.setPlaceholderText("搜索论文…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(200)
        self._search.textChanged.connect(self._apply_filter)
        row.addWidget(self._search)

        self._btn_refresh = QPushButton("刷新", header)
        self._btn_refresh.setObjectName("Ghost")
        self._btn_refresh.clicked.connect(self.refresh_async)
        row.addWidget(self._btn_refresh)

        btn_settings = QPushButton("设置", header)
        btn_settings.setObjectName("Ghost")
        btn_settings.clicked.connect(self.settings_requested.emit)
        row.addWidget(btn_settings)

        btn_open = QPushButton("打开 PDF", header)
        btn_open.setObjectName("Primary")
        btn_open.clicked.connect(self.open_pdf_requested.emit)
        row.addWidget(btn_open)
        return header

    def _build_drop_banner(self, parent: QWidget) -> QWidget:
        self._drop_banner = QFrame(parent)
        self._drop_banner.setObjectName("DropBanner")
        lay = QHBoxLayout(self._drop_banner)
        lay.setContentsMargins(14, 10, 14, 10)
        text = QLabel("松开鼠标，立即打开论文 PDF", self._drop_banner)
        text.setObjectName("DropText")
        text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(text)
        self._drop_banner.hide()
        return self._drop_banner

    def _build_filter_row(self, parent: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(6)
        self._pill_group = QButtonGroup(self)
        self._pill_group.setExclusive(True)
        self._pill_all = QPushButton("全部", parent)
        self._pill_noted = QPushButton("有便签", parent)
        for index, pill in enumerate((self._pill_all, self._pill_noted)):
            pill.setObjectName("FilterPill")
            pill.setCheckable(True)
            pill.setCursor(Qt.CursorShape.PointingHandCursor)
            self._pill_group.addButton(pill, index)
            row.addWidget(pill)
        self._pill_all.setChecked(True)
        self._pill_group.idClicked.connect(self._on_pill_clicked)

        self._count = QLabel("", parent)
        self._count.setObjectName("HomeCount")
        row.addSpacing(6)
        row.addWidget(self._count)
        row.addStretch(1)

        hint = QLabel("拖入 PDF 即可阅读", parent)
        hint.setObjectName("Hint")
        row.addWidget(hint)
        return row

    def _build_list(self, parent: QWidget) -> QWidget:
        self._list = QListWidget(parent)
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
        return self._list

    def _build_empty(self, parent: QWidget) -> QWidget:
        self._empty = QFrame(parent)
        self._empty.setObjectName("EmptyCard")
        lay = QVBoxLayout(self._empty)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(8)
        lay.addStretch(1)

        self._empty_title = QLabel("", self._empty)
        self._empty_title.setObjectName("EmptyTitle")
        self._empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint = QLabel("", self._empty)
        self._empty_hint.setObjectName("EmptyHint")
        self._empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_hint.setWordWrap(True)
        lay.addWidget(self._empty_title)
        lay.addWidget(self._empty_hint)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        self._empty_open = QPushButton("打开 PDF", self._empty)
        self._empty_open.setObjectName("Primary")
        self._empty_open.clicked.connect(self.open_pdf_requested.emit)
        self._empty_cfg = QPushButton("配置论文目录", self._empty)
        self._empty_cfg.setObjectName("Secondary")
        self._empty_cfg.clicked.connect(self.settings_requested.emit)
        self._empty_clear = QPushButton("清除筛选", self._empty)
        self._empty_clear.setObjectName("Secondary")
        self._empty_clear.clicked.connect(self._clear_filters)
        for btn in (self._empty_open, self._empty_cfg, self._empty_clear):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        lay.addSpacing(8)
        lay.addLayout(buttons)
        lay.addStretch(1)
        return self._empty

    def _build_footer(self, parent: QWidget) -> QWidget:
        footer = QFrame(parent)
        footer.setObjectName("HomeFooter")
        row = QHBoxLayout(footer)
        row.setContentsMargins(20, 8, 20, 8)
        self._footer = QPushButton("", footer)
        self._footer.setObjectName("FooterLink")
        self._footer.setCursor(Qt.CursorShape.PointingHandCursor)
        self._footer.clicked.connect(self.settings_requested.emit)
        row.addWidget(self._footer, 1)
        keys = QLabel("双击打开 · 右键更多", footer)
        keys.setObjectName("Hint")
        row.addWidget(keys)
        return footer

    # ---------------------------------------------------------- 数据
    def set_config(self, cfg: AppConfig) -> None:
        self._cfg = cfg
        self.refresh()

    def refresh(self) -> None:
        """同步刷新（走侧边文件缓存，初始化和脚本使用）。"""
        self._scan_gen += 1  # 作废还在跑的异步扫描
        self._apply_entries(
            scan_papers(
                self._cfg.library.dirs,
                self._cfg.library.recent,
                hidden=self._cfg.library.hidden,
            )
        )

    def refresh_async(self) -> None:
        """后台扫盘再回主线程更新列表；连续触发只采用最新一次的结果。"""
        self._scan_gen += 1
        worker = _ScanWorker(
            self._scan_gen,
            list(self._cfg.library.dirs),
            list(self._cfg.library.recent),
            list(self._cfg.library.hidden),
        )
        worker.done.connect(self._on_scan_done)
        worker.finished.connect(lambda w=worker: self._scan_workers.discard(w))
        self._scan_workers.add(worker)
        worker.start()

    def _on_scan_done(self, generation: int, entries: object) -> None:
        if generation != self._scan_gen or entries is None:
            return
        self._apply_entries(entries)  # type: ignore[arg-type]

    def _apply_entries(self, entries: list[PaperEntry]) -> None:
        self._all_entries = entries

        dirs = self._cfg.library.dirs
        if dirs:
            text = "论文目录：" + "；".join(dirs)
            self._footer.setToolTip("点击打开设置")
        else:
            text = "未配置论文目录，只显示最近打开过的论文（点击添加）"
            self._footer.setToolTip("")
        metrics = QFontMetrics(self._footer.font())
        self._footer.setText(metrics.elidedText(text, Qt.TextElideMode.ElideMiddle, 520))
        self._apply_filter()

    def _on_pill_clicked(self, index: int) -> None:
        self._filter_mode = "annotated" if index == 1 else "all"
        self._apply_filter()

    def _clear_filters(self) -> None:
        self._search.clear()
        self._pill_all.setChecked(True)
        self._filter_mode = "all"
        self._apply_filter()

    def _apply_filter(self, *_args) -> None:
        keyword = self._search.text().strip().lower()
        shown: list[PaperEntry] = []
        for entry in self._all_entries:
            if self._filter_mode == "annotated" and entry.note_count <= 0:
                continue
            if keyword and keyword not in entry.name.lower() and (
                keyword not in entry.path.parent.name.lower()
            ):
                continue
            shown.append(entry)

        self._list.clear()
        for entry in shown:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setSizeHint(QSize(0, ITEM_HEIGHT))
            item.setToolTip(str(entry.path))
            self._list.addItem(item)

        total = len(self._all_entries)
        noted = sum(1 for e in self._all_entries if e.note_count > 0)
        self._count.setText(f"共 {total} 篇 · {noted} 篇含便签" if total else "")
        self._show_state(shown, filtered=bool(keyword) or self._filter_mode != "all")

    def _show_state(self, shown: list[PaperEntry], filtered: bool) -> None:
        has = bool(shown)
        self._list.setVisible(has)
        self._empty.setVisible(not has)
        if has:
            return
        no_match = filtered and bool(self._all_entries)
        if no_match:
            self._empty_title.setText("没有匹配的论文")
            self._empty_hint.setText("换个关键词，或清除筛选条件再试试")
        else:
            self._empty_title.setText("还没有论文")
            self._empty_hint.setText("把 PDF 拖进来，或在设置里配置论文目录")
        self._empty_open.setVisible(not no_match)
        self._empty_cfg.setVisible(not no_match)
        self._empty_clear.setVisible(no_match)

    def show_home(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.refresh_async()

    def set_quitting(self) -> None:
        self._quitting = True
        self._scan_gen += 1
        for worker in list(self._scan_workers):
            worker.wait(2000)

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
        menu.addSeparator()
        act_remove = menu.addAction("删除（移除并清除便签）")
        chosen = menu.exec(self._list.viewport().mapToGlobal(pos))
        if chosen is act_open:
            self.paper_open_requested.emit(str(entry.path))
        elif chosen is act_folder:
            try:
                open_folder(entry.path.parent)
            except Exception as exc:
                log.error("打开目录失败：%s", exc)
        elif chosen is act_remove:
            self._confirm_remove(entry)

    def _confirm_remove(self, entry: PaperEntry) -> None:
        detail = (
            f"确定从列表移除《{entry.name}》吗？\n\n"
            "将同时删除该论文的便签、荧光笔与摘要文件，不会删除原 PDF 文件。"
        )
        answer = QMessageBox.question(
            self,
            "移除论文",
            detail,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.paper_remove_requested.emit(str(entry.path))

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
            self._drop_banner.show()
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragLeaveEvent(self, event) -> None:  # noqa: N802
        self._drop_banner.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        self._drop_banner.hide()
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
