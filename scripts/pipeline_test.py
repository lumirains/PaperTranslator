"""离屏验证 GUI 流水线：截图 -> OCR -> Mock 翻译 -> 弹窗 -> 存档。

不需要真实按键，也不联网，用来确认各模块之间的信号连接正确。

用法：
    set QT_QPA_PLATFORM=offscreen
    python scripts/pipeline_test.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.main import AppController  # noqa: E402
from app.screenshot import MonitorInfo, SelectionResult  # noqa: E402
from app.ui_theme import BASE_QSS  # noqa: E402

PDF = ROOT / "Learning Transferable Visual Models From Natural Language Supervision.pdf"
TIMEOUT_S = 40


def build_fake_selection():
    """从 PDF 裁一块真实文字当作「截图」，没有 PDF 就画一行英文。"""
    if PDF.exists():
        from scripts.selftest import crop_region

        image = crop_region(PDF, 0, (72.0, 246.0, 278.0, 330.0), dpi=150)
    else:
        import numpy as np

        image = np.full((120, 520, 3), 255, dtype=np.uint8)
        from PIL import Image, ImageDraw, ImageFont

        canvas = Image.fromarray(image)
        draw = ImageDraw.Draw(canvas)
        draw.text((10, 30), "State-of-the-art computer vision systems are trained to predict",
                  fill=(0, 0, 0), font=ImageFont.load_default())
        image = __import__("numpy").asarray(canvas)

    monitor = MonitorInfo(device=r"\\.\DISPLAY1", left=0, top=0, width=1920, height=1080)
    return SelectionResult(
        image=image,
        monitor=monitor,
        logical_rect=(0, 0, (278 - 72), (330 - 246)),
        physical_rect=(0, 0, (278 - 72), (330 - 246)),
        screen_name="PIPELINE-TEST",
        source_window="",
    )


def main() -> int:
    app = QApplication(sys.argv)
    app.setStyleSheet(BASE_QSS)

    controller = AppController(app)
    # 强制走 Mock，确保绝不发起网络请求
    controller._cfg.llm.provider = "mock"
    controller._cfg.llm.model = "mock"
    controller._cfg.llm.api_key = ""
    controller._cfg.pdf.dirs = []

    started = time.monotonic()
    controller.start()
    controller._on_selection_finished(build_fake_selection())

    state = {"done": False, "error": ""}

    def poll() -> None:
        if controller._state == "idle" and controller._popup.current_text:
            state["done"] = True
            app.quit()
            return
        if time.monotonic() - started > TIMEOUT_S:
            state["error"] = f"超时，当前状态 {controller._state}"
            app.quit()

    timer = QTimer()
    timer.timeout.connect(poll)
    timer.start(200)
    app.exec()

    text = controller._popup.current_text
    print(f"state={controller._state} elapsed={time.monotonic() - started:.1f}s")

    if not state["done"]:
        print(f"流水线失败：{state['error'] or '未产生译文'}")
        return 1

    print(f"译文长度：{len(text)}")
    print(f"译文开头：{text[:48]!r}")

    from app.storage import iter_history

    records = iter_history(3)
    matched = [r for r in records if r.get("translated") == text]
    if not matched:
        print("流水线失败：历史记录中没有找到本次译文")
        return 1

    record = matched[0]
    print(f"历史记录：id={record.get('id')} provider={record.get('provider')} 截图={bool(record.get('image'))}")

    controller.quit()
    print("GUI 流水线：通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
