"""系统托盘：常驻入口，无主窗口。"""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import __app_name__, __version__
from .paths import APP_DIR, SHOTS_DIR, ensure_dirs
from .ui_theme import make_app_icon

log = logging.getLogger(__name__)


class Tray(QObject):
    translate_requested = Signal()
    settings_requested = Signal()
    notes_requested = Signal()
    open_records_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._icon = QSystemTrayIcon(make_app_icon(), self)
        self._icon.setToolTip(f"{__app_name__} {__version__} — 初始化中")

        menu = QMenu()

        self._act_translate = QAction("框选翻译\tAlt+Q", menu)
        self._act_translate.triggered.connect(self.translate_requested.emit)
        menu.addAction(self._act_translate)

        menu.addSeparator()

        act_settings = QAction("设置…", menu)
        act_settings.triggered.connect(self.settings_requested.emit)
        menu.addAction(act_settings)

        self._act_hotkey = QAction("修改快捷键…", menu)
        self._act_hotkey.triggered.connect(self.settings_requested.emit)
        menu.addAction(self._act_hotkey)

        act_notes = QAction("便签管理…", menu)
        act_notes.triggered.connect(self.notes_requested.emit)
        menu.addAction(act_notes)

        menu.addSeparator()

        self._act_ocr = QAction("OCR：初始化中…", menu)
        self._act_ocr.setEnabled(False)
        menu.addAction(self._act_ocr)

        act_records = QAction("打开记录目录", menu)
        act_records.triggered.connect(self._open_records)
        menu.addAction(act_records)

        act_shot_dir = QAction("打开截图目录", menu)
        act_shot_dir.triggered.connect(self._open_shots)
        menu.addAction(act_shot_dir)

        menu.addSeparator()

        act_quit = QAction("退出", menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)

        self._menu = menu
        self._icon.setContextMenu(menu)
        self._icon.activated.connect(self._on_activated)

    # ---------------------------------------------------------- 对外接口
    def show(self) -> None:
        self._icon.show()

    def set_hotkey_text(self, text: str) -> None:
        self._act_translate.setText(f"框选翻译\t{text}")

    def set_ocr_status(self, text: str, ok: bool = True) -> None:
        prefix = "OCR" if ok else "OCR（异常）"
        self._act_ocr.setText(f"{prefix}：{text}")
        self._icon.setToolTip(f"{__app_name__} {__version__} — {text}")

    def notify(self, title: str, message: str, error: bool = False) -> None:
        icon = QSystemTrayIcon.MessageIcon.Critical if error else QSystemTrayIcon.MessageIcon.Information
        try:
            self._icon.showMessage(title, message, icon, 4000)
        except Exception as exc:
            log.error("托盘气泡失败：%s", exc)

    # ---------------------------------------------------------- 内部
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.translate_requested.emit()

    def _open_records(self) -> None:
        ensure_dirs()
        try:
            os.startfile(str(APP_DIR))  # noqa: S606
        except Exception as exc:
            log.error("打开目录失败：%s", exc)
            self.notify("打开失败", str(exc), error=True)

    def _open_shots(self) -> None:
        ensure_dirs()
        try:
            os.startfile(str(SHOTS_DIR))  # noqa: S606
        except Exception as exc:
            log.error("打开截图目录失败：%s", exc)
