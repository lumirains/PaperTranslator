"""UI 冒烟测试：在离屏模式下构造窗口，验证样式与生命周期。

用法：
    set QT_QPA_PLATFORM=offscreen
    python scripts/smoke_ui.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.config import AppConfig  # noqa: E402
from app.popup import ResultPopup  # noqa: E402
from app.screenshot import MonitorInfo, SelectionController, _OverlayWindow  # noqa: E402
from app.settings import SettingsDialog  # noqa: E402
from app.ui_theme import BASE_QSS  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(BASE_QSS)

    checks: list[tuple[str, bool]] = []

    popup = ResultPopup()
    popup.show_pending_ocr()
    popup.show_loading("mock · mock")
    popup.show_result("# 标题\n\n这是模拟译文，包含 **粗体** 与 `代码`。", "mock · mock")
    checks.append(("popup_result", bool(popup.current_text)))
    checks.append(("popup_copy", popup.copy_to_clipboard()))
    popup.show_error("这是一条用于验证换行的错误提示，长度较长时应自动折行显示。", retryable=True)
    checks.append(("popup_error", True))

    dialog = SettingsDialog(AppConfig(), first_run=True)
    dialog.show()
    dialog.adjustSize()
    print(f"settings size = {dialog.width()}x{dialog.height()}")
    checks.append(("settings", dialog.width() > 0 and dialog.height() > 0))
    checks.append(("settings_fits_screen", dialog.height() <= 1040))

    # 遮罩必须真的画出冻结画面，而不是窗口默认白底
    screen = QGuiApplication.primaryScreen()
    if screen is not None:
        frozen = np.full((600, 800, 3), 40, dtype=np.uint8)
        frozen[100:200, 100:300] = (200, 50, 50)
        monitor = MonitorInfo(
            device=screen.name(),
            left=0,
            top=0,
            width=800,
            height=600,
        )
        overlay = _OverlayWindow(SelectionController(), screen, monitor, frozen)
        overlay.resize(400, 300)
        grabbed = overlay.grab().toImage()
        corner = grabbed.pixelColor(40, 40)
        accent = grabbed.pixelColor(100, 75)  # 对应原图 (200,150) 的红色块
        print(f"overlay corner={corner.name()} accent={accent.name()}")
        checks.append(("overlay_not_white", corner.lightness() < 120))
        checks.append(("overlay_has_content", accent.red() > accent.green() + 8))
        overlay.deleteLater()

    def finish() -> None:
        app.quit()

    QTimer.singleShot(600, finish)
    app.exec()

    failed = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(f"{'PASS' if ok else 'FAIL'}  {name}")
    print("UI 冒烟：" + ("通过" if not failed else f"失败 {failed}"))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
