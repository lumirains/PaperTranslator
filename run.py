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
from app.paths import LOGS_DIR, ensure_dirs


def main() -> int:
    # 必须在 QApplication 之前设置：125% / 150% 需要精确表达，不能四舍五入
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    ensure_dirs()
    setup_logging(LOGS_DIR)
    install_excepthook()

    app = QApplication(sys.argv)
    app.setApplicationName(__app_name__)
    app.setQuitOnLastWindowClosed(False)

    from app.main import AppController
    from app.ui_theme import BASE_QSS

    app.setStyleSheet(BASE_QSS)

    controller = AppController(app)
    controller.start()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
