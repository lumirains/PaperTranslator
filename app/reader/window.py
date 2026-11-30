"""阅读器窗口：工具栏、翻页、缩放、位置记忆、框选翻译出便签。

P2 的主流程：
    框选 -> 局部 200 DPI 渲染 -> OCR -> 翻译（注入 abstract）-> 便签落到选区下方
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QIntValidator, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QSizePolicy,
    QToolBar,
    QToolButton,
    QWidget,
)

from ..config import AppConfig
from ..highlights import HighlightStore, Stroke
from ..notes import Note, NoteStore, load_meta, new_note_id, save_meta
from ..ocr_engine import STATUS_ERROR, STATUS_LOADING, OcrEngine, flatten_text
from ..translator import TranslationService
from ..ui_theme import make_app_icon
from .editor import TextEditDialog
from .note_item import NoteItem, default_note_origin
from .page_item import read_page_sizes, render_region
from .selection import Selection
from .view import ReaderView

log = logging.getLogger(__name__)

ZOOM_STEPS = ("25%", "50%", "75%", "100%", "125%", "150%", "200%", "300%", "400%")
FIT_NAMES = ("fit_width", "fit", "width", "适合宽度")

TOAST_QSS = """
background: rgba(255, 253, 247, 246);
color: #38312A;
border: 1px solid #E8DFCC;
border-radius: 8px;
padding: 6px 14px;
font-size: 12px;
"""


@dataclass
class _Job:
    """一次「框选 → 便签」的中间状态。"""

    job_id: int
    page_index: int
    rect_local: QRectF
    rect_pdf: tuple[float, float, float, float]
    note_item: NoteItem | None = None
    source_text: str = ""
    service: TranslationService | None = None


class PageNumberEdit(QLineEdit):
    """页码输入框。

    不用 QSpinBox：QSS 一旦给它加 border，Qt 内部把编辑区压成 1px，
    页码就完全看不见了。QLineEdit + 校验器更可控。
    """

    submitted = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._max_page = 1
        self._page = 1
        self._validator = QIntValidator(1, 9999, self)
        self.setObjectName("PageInput")
        self.setFixedSize(30, 26)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setValidator(self._validator)
        self.editingFinished.connect(self._on_finished)
        self.returnPressed.connect(self._on_finished)
        self.setPage(1)

    @property
    def max_page(self) -> int:
        return self._max_page

    @property
    def page(self) -> int:
        return self._page

    def setMaxPage(self, maximum: int) -> None:  # noqa: N802
        self._max_page = max(1, int(maximum))
        self._validator.setTop(self._max_page)
        self.setPage(min(self._page, self._max_page))

    def setPage(self, value: int) -> None:  # noqa: N802
        value = max(1, min(self._max_page, int(value)))
        self._page = value
        if self.text() != str(value):
            self.setText(str(value))

    def _on_finished(self) -> None:
        text = self.text().strip()
        try:
            value = int(text)
        except ValueError:
            self.setPage(self._page)
            return
        value = max(1, min(self._max_page, value))
        self.setText(str(value))
        if value != self._page:
            self._page = value
            self.submitted.emit(value)


class NoWheelComboBox(QComboBox):
    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


class ReaderWindow(QMainWindow):
    closed = Signal(str)  # 关闭时回传 PDF 路径

    def __init__(
        self,
        pdf_path: str | Path,
        cfg: AppConfig,
        ocr: OcrEngine | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._path = Path(pdf_path)
        self._cfg = cfg
        self._ocr = ocr
        self._store = NoteStore(self._path)
        self._highlight_store = HighlightStore(self._path)
        self._jobs: dict[int, _Job] = {}
        self._ocr_jobs: dict[int, int] = {}
        self._job_seq = 0
        self._notes: list[NoteItem] = []
        self._saved_ids: set[str] = set()

        self._syncing = False
        self._restored = False
        self._page_index = 0
        self._shortcuts: list[QShortcut] = []
        self._meta = load_meta(self._path)

        try:
            sizes = read_page_sizes(self._path)
        except Exception as exc:
            raise RuntimeError(f"无法解析这个 PDF：{exc}") from exc
        if not sizes:
            raise RuntimeError("这个 PDF 没有任何页面")

        self._page_count = len(sizes)
        self._build_ui()
        self._view.open_document(
            self._path,
            sizes,
            gap=float(cfg.reader.page_gap),
            prefetch=int(cfg.reader.prefetch_pages),
            render_dpi=float(cfg.reader.render_dpi),
        )
        self._page_input.setMaxPage(self._page_count)
        self._total.setText(f"/ {self._page_count}")
        self.setWindowTitle(f"{self._path.name} — PaperTranslator")
        self._sync_page(0)
        self._load_notes()
        self._load_highlights()
        self.statusBar().showMessage(
            "框选一段即可翻译 · Q 框选翻译 / W 荧光笔（右键整笔擦除）· Ctrl+滚轮缩放 · 中键平移",
            8000,
        )

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        self.setWindowIcon(make_app_icon())
        self.resize(1100, 900)

        self._view = ReaderView(self)
        self.setCentralWidget(self._view)
        self._view.zoom_changed.connect(self._on_zoom_changed)
        self._view.page_changed.connect(self._on_page_changed)
        self._view.render_failed.connect(self._on_render_failed)
        self._view.selection_finished.connect(self._on_selection)
        self._view.mode_changed.connect(self._on_mode_changed)
        self._view.highlights_changed.connect(self._on_highlights_changed)
        self._view.set_highlight_style(
            self._cfg.ui.highlight_color, self._cfg.ui.highlight_width
        )

        toolbar = QToolBar("阅读", self)
        toolbar.setObjectName("ReaderBar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        toolbar.setFixedHeight(50)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        def add_group() -> tuple[QFrame, QHBoxLayout]:
            frame = QFrame(toolbar)
            frame.setObjectName("Group")
            frame.setFixedHeight(32)
            frame.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            layout = QHBoxLayout(frame)
            layout.setContentsMargins(3, 3, 3, 3)
            layout.setSpacing(0)
            toolbar.addWidget(frame)
            return frame, layout

        # 页码组：[‹] [12] / 44 [›]
        page_group, page_layout = add_group()
        btn_prev = QToolButton(page_group)
        btn_prev.setText("‹")
        btn_prev.setFixedSize(24, 26)
        btn_prev.setToolTip("上一页（PageUp）")
        btn_prev.clicked.connect(lambda: self._step_page(-1))
        page_layout.addWidget(btn_prev)

        self._page_input = PageNumberEdit(page_group)
        self._page_input.submitted.connect(self._on_page_submitted)
        page_layout.addWidget(self._page_input)

        self._total = QLabel("/ 0", page_group)
        self._total.setObjectName("Meta")
        self._total.setContentsMargins(1, 0, 5, 0)
        page_layout.addWidget(self._total)

        btn_next = QToolButton(page_group)
        btn_next.setText("›")
        btn_next.setFixedSize(24, 26)
        btn_next.setToolTip("下一页（PageDown）")
        btn_next.clicked.connect(lambda: self._step_page(1))
        page_layout.addWidget(btn_next)

        # 缩放组：[−] [134%] [＋]
        zoom_group, zoom_layout = add_group()
        btn_out = QToolButton(zoom_group)
        btn_out.setText("−")
        btn_out.setFixedSize(24, 26)
        btn_out.setToolTip("缩小（Ctrl+-）")
        btn_out.clicked.connect(self._view.zoom_out)
        zoom_layout.addWidget(btn_out)

        self._zoom = NoWheelComboBox(zoom_group)
        self._zoom.setObjectName("Zoom")
        self._zoom.setEditable(True)
        self._zoom.addItems(ZOOM_STEPS)
        self._zoom.setCurrentText("100%")
        self._zoom.setFixedSize(58, 26)
        self._zoom.currentTextChanged.connect(self._on_zoom_text)
        zoom_layout.addWidget(self._zoom)

        btn_in = QToolButton(zoom_group)
        btn_in.setText("＋")
        btn_in.setFixedSize(24, 26)
        btn_in.setToolTip("放大（Ctrl+=）")
        btn_in.clicked.connect(self._view.zoom_in)
        zoom_layout.addWidget(btn_in)

        self._act_fit = QToolButton(self)
        self._act_fit.setText("适合宽度")
        self._act_fit.setObjectName("Ghost")
        self._act_fit.setFixedHeight(26)
        self._act_fit.setCheckable(True)
        self._act_fit.setToolTip(
            "缩放到适配窗口宽度；窗口大小变化时自动跟随，直到手动缩放（Ctrl+0）"
        )
        self._act_fit.clicked.connect(self._view.fit_width)
        toolbar.addWidget(self._act_fit)

        # 模式组：[框选翻译] [荧光笔]
        mode_group, mode_layout = add_group()
        self._act_select = QToolButton(mode_group)
        self._act_select.setText("框选翻译")
        self._act_select.setCheckable(True)
        self._act_select.setChecked(True)
        self._act_select.setFixedHeight(26)
        self._act_select.setMinimumWidth(76)
        self._act_select.setToolTip("框选一段英文，识别后生成中文便签（快捷键 Q）")
        self._act_select.clicked.connect(lambda: self._set_mode("select"))
        mode_layout.addWidget(self._act_select)

        self._act_highlight = QToolButton(mode_group)
        self._act_highlight.setText("荧光笔")
        self._act_highlight.setCheckable(True)
        self._act_highlight.setFixedHeight(26)
        self._act_highlight.setMinimumWidth(62)
        self._act_highlight.setToolTip("左键按住勾画，右键按住整笔擦除（快捷键 W）")
        self._act_highlight.clicked.connect(lambda: self._set_mode("highlight"))
        mode_layout.addWidget(self._act_highlight)

        self._mode_group = QButtonGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_group.addButton(self._act_select)
        self._mode_group.addButton(self._act_highlight)

        spacer = QWidget(self)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        toolbar.addWidget(spacer)

        btn_abstract = QToolButton(self)
        btn_abstract.setText("摘要")
        btn_abstract.setObjectName("Ghost")
        btn_abstract.setToolTip("编辑论文摘要，翻译时注入提示词")
        btn_abstract.clicked.connect(self._edit_abstract)
        toolbar.addWidget(btn_abstract)

        self.statusBar().setSizeGripEnabled(False)

        self._add_shortcut(QKeySequence("Ctrl+0"), self._view.fit_width)
        self._add_shortcut(QKeySequence("PgDown"), lambda: self._step_page(1))
        self._add_shortcut(QKeySequence("PgUp"), lambda: self._step_page(-1))
        self._add_shortcut(QKeySequence("Ctrl+Home"), lambda: self._view.go_to_page(0))
        self._add_shortcut(
            QKeySequence("Ctrl+End"),
            lambda: self._view.go_to_page(self._page_count - 1),
        )
        self._add_shortcut(QKeySequence("Ctrl+="), self._view.zoom_in)
        self._add_shortcut(QKeySequence("Ctrl+-"), self._view.zoom_out)
        self._add_shortcut(QKeySequence("Ctrl+Z"), self._view.cancel_current)
        self._add_shortcut(QKeySequence("W"), self._toggle_highlighter)
        self._add_shortcut(QKeySequence("Q"), lambda: self._set_mode("select"))

        # 页面顶部浮一条提示，2 秒后自动消失
        self._toast_label = QLabel(self._view.viewport())
        self._toast_label.setStyleSheet(TOAST_QSS)
        self._toast_label.setWordWrap(True)
        self._toast_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._toast_label.hide()
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._toast_label.hide)

        if self._ocr is not None:
            self._ocr.recognized.connect(self._on_ocr_recognized)
            self._ocr.failed.connect(self._on_ocr_failed)

    def _add_shortcut(self, sequence: QKeySequence, slot) -> None:
        shortcut = QShortcut(sequence, self)
        shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        shortcut.activated.connect(slot)
        self._shortcuts.append(shortcut)

    # ---------------------------------------------------------- 对外
    @property
    def pdf_path(self) -> Path:
        return self._path

    def apply_config(self, cfg: AppConfig) -> None:
        self._cfg = cfg
        self._view.set_render_dpi(float(cfg.reader.render_dpi))
        self._view.set_highlight_style(cfg.ui.highlight_color, cfg.ui.highlight_width)
        if self._view.is_fit_width:
            self._view.fit_width()

    # ---------------------------------------------------------- 同步
    def _sync_page(self, index: int) -> None:
        self._page_index = index
        self._page_input.setPage(index + 1)

    def _on_page_submitted(self, value: int) -> None:
        self._view.go_to_page(value - 1)

    def _on_page_changed(self, index: int) -> None:
        self._sync_page(index)

    def _on_zoom_changed(self, scale: float) -> None:
        self._syncing = True
        self._zoom.setCurrentText(f"{int(round(scale * 100))}%")
        self._syncing = False
        # 自适应模式的状态指示：处于「适合宽度」时按钮呈按下态，手动缩放后弹起
        self._act_fit.setChecked(self._view.is_fit_width)

    def _on_zoom_text(self, text: str) -> None:
        if self._syncing:
            return
        raw = text.strip().rstrip("%").strip()
        try:
            value = float(raw)
        except ValueError:
            return
        scale = value / 100.0 if value > 4 else value
        self._view.set_zoom(scale)

    def _on_render_failed(self, message: str) -> None:
        self.statusBar().showMessage(message, 5000)

    # ---------------------------------------------------------- 模式
    def _set_mode(self, mode: str) -> None:
        self._view.set_mode(mode)
        self._sync_mode_actions(mode)

    def _toggle_highlighter(self) -> None:
        self._set_mode("select" if self._view.mode == "highlight" else "highlight")

    def _on_mode_changed(self, mode: str) -> None:
        self._sync_mode_actions(mode)
        if mode == "highlight":
            self.statusBar().showMessage(
                "荧光笔：左键勾画，右键按住整笔擦除（Ctrl+Z 取消当前笔画）", 3000
            )
        else:
            self.statusBar().showMessage("框选翻译：拖出一个矩形，松手开始识别", 3000)

    def _sync_mode_actions(self, mode: str) -> None:
        self._act_select.setChecked(mode == "select")
        self._act_highlight.setChecked(mode == "highlight")

    def _step_page(self, delta: int) -> None:
        target = self._view.current_page() + delta
        if 0 <= target < self._page_count:
            self._view.go_to_page(target)

    # ---------------------------------------------------------- 框选 → 便签
    def _on_selection(self, selection: Selection) -> None:
        if self._ocr is None:
            self._toast("文字识别未就绪，请重启程序")
            self._view.clear_selection()
            return
        if self._ocr.status == STATUS_ERROR:
            self._toast("文字识别引擎加载失败，详见日志")
            self._view.clear_selection()
            return
        if self._ocr.status == STATUS_LOADING:
            self._toast("文字识别引擎加载中，请稍候再试")
            self._view.clear_selection()
            return

        self._job_seq += 1
        job = _Job(
            job_id=self._job_seq,
            page_index=selection.page_index,
            rect_local=QRectF(selection.rect_local),
            rect_pdf=selection.rect_pdf,
        )
        self._jobs[job.job_id] = job

        item = self._create_note_item(job, "识别中…", "loading")
        if item is None:
            self._jobs.pop(job.job_id, None)
            self._view.clear_selection()
            return
        job.note_item = item

        try:
            image = render_region(
                self._path, selection.page_index, selection.rect_pdf, dpi=200.0
            )
        except Exception as exc:
            log.warning("选区渲染失败：%s", exc)
            self._fail_job(job, "选区渲染失败，请重新框选")
            return

        request_id = self._ocr.request(image)
        self._ocr_jobs[request_id] = job.job_id
        self.statusBar().showMessage("识别中…", 1500)

    def _create_note_item(self, job: _Job, text: str, state: str) -> NoteItem | None:
        page = self._view.page_item(job.page_index)
        if page is None:
            return None

        margin = 24.0
        limit = max(80.0, page.page_width - 2 * margin)
        width = min(max(160.0, job.rect_local.width()), limit)

        note = Note(
            id=new_note_id(),
            page=job.page_index,
            rect=(0.0, 0.0, 0.0, 0.0),
            width=width,
        )
        item = NoteItem(note, page, self._cfg.ui)
        item.set_text(text, state)
        origin = default_note_origin(
            job.rect_local,
            item.note_width,
            item.note_height,
            page.page_width,
            page.page_height,
        )
        item.setPos(origin)
        self._wire_note_item(item)
        self._notes.append(item)
        return item

    def _wire_note_item(self, item: NoteItem) -> None:
        item.moved.connect(self._on_note_moved)
        item.edit_requested.connect(self._edit_note)
        item.copy_requested.connect(self._copy_note)
        item.copy_source_requested.connect(self._copy_source)
        item.delete_requested.connect(self._delete_note)
        item.retry_requested.connect(self._retry_note)

    def _on_note_moved(self, item: NoteItem) -> None:
        note = item.sync_note()
        if note.id in self._saved_ids:
            self._persist(note)

    def _edit_note(self, item: NoteItem) -> None:
        text, accepted = TextEditDialog.get_text(
            self,
            "编辑便签",
            "改完点保存，便签高度会自动贴合内容。",
            item.note.translated_text,
        )
        if not accepted:
            return
        item.set_text(text, "ok")
        note = item.sync_note()
        note.translated_text = text
        self._persist(note)
        self._toast("便签已更新", 1200)

    def _edit_abstract(self) -> None:
        meta = load_meta(self._path)
        text, accepted = TextEditDialog.get_text(
            self,
            "论文摘要",
            "摘要会随每次翻译注入提示词，帮助模型理解研究背景。只存在论文同名文件夹的 meta.json 里。",
            meta.abstract,
        )
        if not accepted:
            return
        meta.abstract = text
        try:
            save_meta(meta)
        except Exception:
            log.warning("保存摘要失败", exc_info=True)
            self._toast("摘要保存失败，请检查论文目录是否可写")
            return
        self._meta.abstract = text
        self._toast("摘要已保存", 1500)

    def _copy_note(self, item: NoteItem) -> None:
        text = item.note.translated_text or item.note.source_text
        if not text:
            return
        QApplication.clipboard().setText(text)
        self._toast("已复制译文", 1200)

    def _copy_source(self, item: NoteItem) -> None:
        text = flatten_text(item.note.source_text)
        if not text:
            self._toast("这条便签没有保存原文")
            return
        QApplication.clipboard().setText(text)
        self._toast("已复制原文（已去掉换行）", 1400)

    def _delete_note(self, item: NoteItem) -> None:
        note = item.note
        try:
            self._store.remove(note.id)
        except Exception:
            log.warning("删除便签失败", exc_info=True)
        self._saved_ids.discard(note.id)
        try:
            self._notes.remove(item)
        except ValueError:
            pass
        item.setParentItem(None)
        scene = item.scene()
        if scene is not None:
            scene.removeItem(item)
        item.deleteLater()
        self._toast("便签已删除", 1200)

    def _persist(self, note: Note) -> None:
        try:
            if note.id in self._saved_ids:
                self._store.update(note)
            else:
                self._store.add(note)
                self._saved_ids.add(note.id)
        except Exception:
            log.warning("保存便签失败", exc_info=True)
            self._toast("便签保存失败，请检查论文目录是否可写")

    def _on_ocr_recognized(self, request_id: int, _lines: list, text: str) -> None:
        job_id = self._ocr_jobs.pop(request_id, None)
        if job_id is None:
            return
        job = self._jobs.get(job_id)
        if job is None:
            return

        if not text.strip():
            self._fail_job(job, "未识别到文字，换个选区试试")
            return

        job.source_text = text
        if job.note_item is not None:
            job.note_item.set_text("翻译中…", "loading")
        self._start_translation(job)

    def _start_translation(self, job: _Job) -> None:
        abstract = load_meta(self._path).abstract  # 每次取最新，方便手改 meta.json
        service = TranslationService(self)
        service.finished.connect(
            lambda _rid, translated, current=job: self._on_translated(current, translated)
        )
        service.failed.connect(
            lambda _rid, message, _retryable, current=job: self._on_translate_failed(
                current, message
            )
        )
        job.service = service
        service.translate(job.source_text, self._cfg, abstract=abstract)

    def _on_ocr_failed(self, request_id: int, message: str) -> None:
        job_id = self._ocr_jobs.pop(request_id, None)
        if job_id is None:
            return
        job = self._jobs.get(job_id)
        if job is not None:
            self._fail_job(job, f"识别失败：{message}")

    def _on_translated(self, job: _Job, text: str) -> None:
        if job.job_id not in self._jobs:
            return
        self._jobs.pop(job.job_id, None)

        item = job.note_item
        if item is not None:
            item.set_text(text, "ok")
            note = item.sync_note()
            note.source_text = job.source_text
            note.translated_text = text
            self._persist(note)

        self._dispose_service(job)
        self._view.clear_selection()
        self.statusBar().showMessage("已生成便签", 1500)

    def _on_translate_failed(self, job: _Job, message: str) -> None:
        """翻译失败保留红色便签，带上「重试」按钮；原文留着才能重试。"""
        log.warning("翻译失败：%s", message)
        if job.job_id not in self._jobs:
            return
        self._jobs.pop(job.job_id, None)
        self._dispose_service(job)
        self._view.clear_selection()

        item = job.note_item
        if item is None:
            self._toast(message)
            return

        item.set_error(message)
        note = item.sync_note()
        note.source_text = job.source_text
        note.translated_text = ""
        self._persist(note)

    def _retry_note(self, item: NoteItem) -> None:
        source = item.note.source_text.strip()
        if not source:
            self._toast("这条便签没有保存原文，无法重试")
            return

        self._job_seq += 1
        job = _Job(
            job_id=self._job_seq,
            page_index=item.note.page,
            rect_local=QRectF(
                item.pos().x(), item.pos().y(), item.note_width, item.note_height
            ),
            rect_pdf=item.note.rect,
        )
        job.note_item = item
        job.source_text = source
        self._jobs[job.job_id] = job
        item.set_text("翻译中…", "loading")
        self._start_translation(job)

    def _fail_job(self, job: _Job, message: str) -> None:
        """识别阶段失败：不生成便签，只留一条 2 秒提示。"""
        if job.job_id not in self._jobs:
            return
        self._jobs.pop(job.job_id, None)

        item = job.note_item
        job.note_item = None
        if item is not None:
            try:
                self._notes.remove(item)
            except ValueError:
                pass
            item.setParentItem(None)
            scene = item.scene()
            if scene is not None:
                scene.removeItem(item)
            item.deleteLater()

        self._dispose_service(job)
        self._view.clear_selection()
        self._toast(message)

    def _dispose_service(self, job: _Job) -> None:
        service = job.service
        job.service = None
        if service is not None:
            service.shutdown()
            service.deleteLater()

    def _abort_jobs(self) -> None:
        for job in list(self._jobs.values()):
            self._dispose_service(job)
        self._jobs.clear()
        self._ocr_jobs.clear()

    # ---------------------------------------------------------- 便签读取
    def _load_notes(self) -> None:
        try:
            notes = self._store.load()
        except Exception:
            log.warning("读取便签失败", exc_info=True)
            return

        for note in notes:
            page = self._view.page_item(note.page)
            if page is None:
                continue
            item = NoteItem(note, page, self._cfg.ui)
            if note.translated_text.strip():
                item.set_text(note.translated_text, "ok")
            elif note.source_text.strip():
                item.set_error("上次翻译失败，点「重试」重新翻译")
            else:
                item.set_text("", "ok")
            item.setPos(note.rect[0], page.page_height - note.rect[3])
            item.sync_note()
            self._wire_note_item(item)
            self._notes.append(item)
            self._saved_ids.add(note.id)

    # ---------------------------------------------------------- 荧光笔
    def _load_highlights(self) -> None:
        try:
            strokes = self._highlight_store.load()
        except Exception:
            log.warning("读取荧光笔失败", exc_info=True)
            return

        for stroke in strokes:
            page = self._view.page_item(stroke.page)
            if page is None:
                continue
            page.highlights.add_stroke(stroke)

    def _on_highlights_changed(self, _page_index: int) -> None:
        self._save_highlights()

    def _save_highlights(self) -> None:
        strokes: list[Stroke] = []
        for index in range(self._view.page_count):
            page = self._view.page_item(index)
            if page is None:
                continue
            layer = page.highlights_or_none
            if layer is not None:
                strokes.extend(layer.strokes())

        try:
            self._highlight_store.save(strokes)
        except Exception:
            log.warning("保存荧光笔失败", exc_info=True)
            self._toast("荧光笔保存失败，请检查论文目录是否可写")

    # ---------------------------------------------------------- 提示
    def _toast(self, message: str, ms: int = 2200) -> None:
        viewport = self._view.viewport()
        width = min(520, max(160, viewport.width() - 40))
        self._toast_label.setFixedWidth(width)
        self._toast_label.setText(message)
        self._toast_label.adjustSize()
        height = max(28, self._toast_label.height())
        self._toast_label.resize(width, height)
        self._toast_label.move(max(8, (viewport.width() - width) // 2), 14)
        self._toast_label.show()
        self._toast_label.raise_()
        self._toast_timer.start(ms)

    # ---------------------------------------------------------- 位置记忆
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._restored:
            self._restored = True
            QTimer.singleShot(0, self._restore_position)

    def _restore_position(self) -> None:
        zoom = (self._cfg.reader.default_zoom or "fit_width").strip().lower()
        if zoom in FIT_NAMES:
            self._view.fit_width()
        else:
            raw = zoom.rstrip("%").strip()
            try:
                value = float(raw)
            except ValueError:
                value = 100.0
            self._view.set_zoom(value / 100.0 if value > 4 else value)

        if self._meta.last_scroll > 0.001:
            self._view.set_scroll_fraction(self._meta.last_scroll)
        elif self._meta.last_page > 0:
            self._view.go_to_page(min(self._meta.last_page, self._page_count - 1))

    def _save_meta(self) -> None:
        self._meta.pdf = str(self._path)
        self._meta.last_page = self._view.current_page()
        self._meta.last_scroll = self._view.scroll_fraction()
        try:
            save_meta(self._meta)
        except Exception:
            log.warning("保存阅读位置失败", exc_info=True)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._abort_jobs()
        self._save_meta()
        self._view.close_document()
        self.closed.emit(str(self._path))
        super().closeEvent(event)
