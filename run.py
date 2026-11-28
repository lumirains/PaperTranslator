"""程序入口。

用法：
    D:\\Tools\\Anaconda\\envs\\translator\\python.exe run.py
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from app import __app_name__
from app.logging_setup import install_excepthook, setup_logging
from app.paths import LOGS_DIR, ensure_dirs, migrate_legacy


def main() -> int:
    # 必须在 QApplication 之前设置：125% / 150% 需要精确表达，不能四舍五入
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    ensure_dirs()
    setup_logging(LOGS_DIR)
    install_excepthook()
    migrate_legacy()  # 首次便携启动时把旧 %APPDATA% 配置搬过来

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setQuitOnLastWindowClosed(False)  # 关窗收进托盘

    from app.main import AppController
    from app.single_instance import SingleInstanceServer, notify_existing
    from app.ui_theme import BASE_QSS, WINDOW_QSS, make_app_icon

    # 已经有实例在跑：把它的主界面叫出来，本次启动直接退出
    if notify_existing():
        return 0

    app.setWindowIcon(make_app_icon())
    app.setStyleSheet(BASE_QSS + WINDOW_QSS)

    controller = AppController(app)
    server = SingleInstanceServer(app)
    server.show_requested.connect(controller.show_home)
    controller.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
