"""大号多行文本对话框：编辑便签译文 / 论文摘要。

正文默认 13pt，窗口 720×520，长段落编辑时不用挤在小框里。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..ui_theme import COLORS, make_app_icon


class TextEditDialog(QDialog):
    def __init__(
        self,
        title: str,
        hint: str,
        text: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowIcon(make_app_icon())
        self.setModal(True)
        self.resize(720, 520)
        self.setMinimumSize(560, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        heading = QLabel(title, self)
        heading.setObjectName("Title")
        layout.addWidget(heading)

        if hint:
            note = QLabel(hint, self)
            note.setObjectName("Hint")
            note.setWordWrap(True)
            layout.addWidget(note)

        self._edit = QPlainTextEdit(self)
        self._edit.setPlainText(text)
        self._edit.setTabChangesFocus(False)
        self._edit.setStyleSheet(
            f"""
            QPlainTextEdit {{
                background: {COLORS["bg_alt"]};
                border: 1px solid {COLORS["border"]};
                border-radius: 8px;
                color: {COLORS["text"]};
                font-size: 13pt;
                padding: 10px;
                selection-background-color: {COLORS["accent"]};
                selection-color: #FFFDF7;
            }}
            """
        )
        layout.addWidget(self._edit, 1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        btn_cancel = QPushButton("取消", self)
        btn_cancel.setObjectName("Ghost")
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)

        btn_save = QPushButton("保存", self)
        btn_save.setObjectName("Primary")
        btn_save.clicked.connect(self.accept)
        footer.addWidget(btn_save)
        layout.addLayout(footer)

        self._edit.setFocus(Qt.FocusReason.OtherFocusReason)

    def text(self) -> str:
        return self._edit.toPlainText()

    @classmethod
    def get_text(
        cls,
        parent: QWidget | None,
        title: str,
        hint: str,
        text: str,
    ) -> tuple[str, bool]:
        dialog = cls(title, hint, text, parent)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return dialog.text(), accepted
