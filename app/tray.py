"""系统托盘：常驻入口。

重构后不再有截屏菜单；托盘只负责把主界面叫回来、打开设置、退出。
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import __app_name__, __version__
from .notes import open_folder
from .paths import APP_DIR
from .ui_theme import make_app_icon

log = logging.getLogger(__name__)


class Tray(QObject):
    home_requested = Signal()
    open_pdf_requested = Signal()
    settings_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._icon = QSystemTrayIcon(make_app_icon(), self)
        self._icon.setToolTip(f"{__app_name__} {__version__}")

        menu = QMenu()

        act_home = QAction("打开主界面", menu)
        act_home.triggered.connect(self.home_requested.emit)
        menu.addAction(act_home)

        act_open = QAction("打开论文…", menu)
        act_open.triggered.connect(self.open_pdf_requested.emit)
        menu.addAction(act_open)

        menu.addSeparator()

        act_settings = QAction("设置…", menu)
        act_settings.triggered.connect(self.settings_requested.emit)
        menu.addAction(act_settings)

        act_dir = QAction("打开配置目录", menu)
        act_dir.triggered.connect(self._open_app_dir)
        menu.addAction(act_dir)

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

    def hide(self) -> None:
        self._icon.hide()

    def notify(self, title: str, message: str, error: bool = False) -> None:
        icon = (
            QSystemTrayIcon.MessageIcon.Critical
            if error
            else QSystemTrayIcon.MessageIcon.Information
        )
        try:
            self._icon.showMessage(title, message, icon, 4000)
        except Exception as exc:
            log.error("托盘气泡失败：%s", exc)

    # ---------------------------------------------------------- 内部
    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.home_requested.emit()

    def _open_app_dir(self) -> None:
        try:
            open_folder(APP_DIR)
        except Exception as exc:
            log.error("打开配置目录失败：%s", exc)
            self.notify("打开失败", str(exc), error=True)
