"""便签管理：列出某份 PDF 上的全部便签，可隐藏、恢复、删除，然后一键重建。

便签数据在 sidecar 里，PDF 只是渲染结果，所以这里的任何改动都是可逆的。
"""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .notes import Note, get_store
from .pdf_patch import build_annotated_pdf
from .ui_theme import apply_shadow

log = logging.getLogger(__name__)


class _NoteRow(QWidget):
    def __init__(self, note: Note, on_delete) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(8)

        self.checkbox = QCheckBox(f"第 {note.page + 1} 页")
        self.checkbox.setChecked(note.visible)
        self.checkbox.setFixedWidth(86)
        layout.addWidget(self.checkbox)

        label = QLabel(note.preview(36))
        label.setObjectName("Meta")
        label.setToolTip(note.text[:400])
        layout.addWidget(label, 1)

        delete_btn = QPushButton("删除")
        delete_btn.setObjectName("Ghost")
        delete_btn.setFixedWidth(44)
        delete_btn.clicked.connect(lambda: on_delete(self))
        layout.addWidget(delete_btn)

    @property
    def visible(self) -> bool:
        return self.checkbox.isChecked()


class NotesDialog(QDialog):
    def __init__(self, pdf_path: str | Path, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(500)

        self._pdf_path = Path(pdf_path)
        self._store = get_store()
        self._notes: list[Note] = self._store.load(self._pdf_path)
        self._rows: list[_NoteRow] = []
        self._removed: list[Note] = []
        self._drag_offset = None
        self.result_path: Path | None = None

        self._build_ui()
        self._populate()

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 16)

        card = QFrame(self)
        card.setObjectName("Card")
        apply_shadow(card)
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(8)

        header = QHBoxLayout()
        title = QLabel("便签管理", card)
        title.setObjectName("Title")
        header.addWidget(title)
        name = QLabel(self._pdf_path.name, card)
        name.setObjectName("Meta")
        name.setToolTip(str(self._pdf_path))
        header.addWidget(name, 1)
        close_btn = QPushButton("✕", card)
        close_btn.setObjectName("Ghost")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("font-family: 'Segoe UI Symbol'; font-size: 13px; padding: 0;")
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        layout.addLayout(header)

        hint = QLabel(
            "取消勾选可隐藏便签，随时能再勾回来；隐藏只影响 PDF 显示，便签数据一直保留。",
            card,
        )
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        scroll = QScrollArea(card)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setMinimumHeight(280)
        self._list_host = QWidget()
        self._list_layout = QVBoxLayout(self._list_host)
        self._list_layout.setContentsMargins(0, 0, 0, 0)
        self._list_layout.setSpacing(2)
        self._list_layout.addStretch(1)
        scroll.setWidget(self._list_host)
        layout.addWidget(scroll, 1)

        self._empty = QLabel("这份 PDF 还没有便签。", card)
        self._empty.setObjectName("Hint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty)

        footer = QHBoxLayout()
        self._summary = QLabel("", card)
        self._summary.setObjectName("Meta")
        footer.addWidget(self._summary)
        footer.addStretch(1)

        cancel_btn = QPushButton("取消", card)
        cancel_btn.setObjectName("Ghost")
        cancel_btn.clicked.connect(self.reject)
        footer.addWidget(cancel_btn)

        self._apply_btn = QPushButton("应用并重建", card)
        self._apply_btn.setObjectName("Primary")
        self._apply_btn.clicked.connect(self._apply)
        footer.addWidget(self._apply_btn)

        layout.addLayout(footer)

    def _populate(self) -> None:
        for note in self._notes:
            row = _NoteRow(note, self._delete_row)
            self._rows.append(row)
            self._list_layout.insertWidget(self._list_layout.count() - 1, row)
        self._refresh_state()

    def _delete_row(self, row: _NoteRow) -> None:
        index = self._rows.index(row)
        note = self._notes[index]
        self._rows.pop(index)
        self._notes.pop(index)
        self._removed.append(note)
        row.setParent(None)
        row.deleteLater()
        self._refresh_state()

    def _refresh_state(self) -> None:
        total = len(self._notes)
        visible = sum(1 for row in self._rows if row.visible)
        self._summary.setText(f"共 {total} 条，可见 {visible} 条")
        self._empty.setVisible(total == 0)
        self._apply_btn.setEnabled(total > 0 or bool(self._removed))

    # ---------------------------------------------------------- 应用
    def _apply(self) -> None:
        for note, row in zip(self._notes, self._rows):
            note.visible = row.visible

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._store.save(self._pdf_path, self._notes)
            for note in self._removed:
                try:
                    Path(note.image).unlink(missing_ok=True)
                except Exception:
                    log.warning("删除便签图片失败：%s", note.image)
            target = build_annotated_pdf(self._pdf_path, self._notes)
        except Exception as exc:
            log.exception("重建 PDF 失败")
            self._summary.setText(f"重建失败：{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()

        self.result_path = target
        self.accept()

    # ---------------------------------------------------------- 窗口拖拽
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().toPoint().y() < 56:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def open_notes_manager(pdf_path: str | Path, parent: QWidget | None = None) -> Path | None:
    dialog = NotesDialog(pdf_path, parent)
    if dialog.exec():
        return dialog.result_path
    return None
