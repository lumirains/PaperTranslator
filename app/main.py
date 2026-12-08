"""应用编排：主界面 + 托盘 + 每篇论文一个阅读器窗口。"""

from __future__ import annotations

import functools
import logging
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

from .config import (
    AppConfig,
    load_config,
    provider_needs_key,
    resolve_api_key,
    save_config,
)
from .home import HomeWindow
from .library import invalidate_sidecar_cache
from .logging_setup import install_excepthook
from .notes import delete_sidecar
from .ocr_engine import STATUS_ERROR, OcrEngine
from .paths import CONFIG_PATH
from .reader.window import ReaderWindow
from .settings import SettingsDialog
from .tray import Tray

log = logging.getLogger(__name__)


class AppController(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self._app = app
        self._cfg: AppConfig = load_config()
        self._readers: dict[str, ReaderWindow] = {}

        self._tray = Tray(self)
        self._home = HomeWindow(self._cfg)
        self._ocr = OcrEngine(use_gpu=self._cfg.ocr.gpu != "off", parent=self)
        self._ocr.status_changed.connect(self._on_ocr_status)

        self._wire()

    # ---------------------------------------------------------- 连线
    def _wire(self) -> None:
        self._tray.home_requested.connect(self.show_home)
        self._tray.open_pdf_requested.connect(self.choose_pdf)
        self._tray.settings_requested.connect(lambda: self.open_settings(False))
        self._tray.quit_requested.connect(self.quit)

        self._home.open_pdf_requested.connect(self.choose_pdf)
        self._home.settings_requested.connect(lambda: self.open_settings(False))
        self._home.paper_open_requested.connect(self.open_paper)
        self._home.paper_remove_requested.connect(self.remove_paper)
        self._home.papers_dropped.connect(self._open_dropped)

    # ---------------------------------------------------------- 启动
    def start(self) -> None:
        install_excepthook(self._on_unhandled_error)
        self._tray.show()
        self._home.show()
        self._ocr.start()
        log.info("应用已启动，论文目录：%s", self._cfg.library.dirs or "未配置")

        if self._needs_setup():
            QTimer.singleShot(600, lambda: self.open_settings(True))

    def _needs_setup(self) -> bool:
        if not CONFIG_PATH.exists():
            return True
        if self._cfg.llm.provider == "mock":
            return False
        if not provider_needs_key(self._cfg.llm.provider):
            return False
        key, _source = resolve_api_key(self._cfg.llm.resolved())
        return not key

    # ---------------------------------------------------------- 打开论文
    def choose_pdf(self) -> None:
        start = ""
        if self._cfg.library.recent:
            start = str(Path(self._cfg.library.recent[0]).parent)
        elif self._cfg.library.dirs:
            start = self._cfg.library.dirs[0]

        selected, _ = QFileDialog.getOpenFileName(
            self._home if self._home.isVisible() else None,
            "选择论文 PDF",
            start,
            "PDF 文件 (*.pdf)",
        )
        if selected:
            self.open_paper(selected)

    def _open_dropped(self, paths: list) -> None:
        if not paths:
            return
        self.open_paper(str(paths[0]))

    def open_paper(self, path: str) -> None:
        pdf = Path(path)
        if not pdf.is_file():
            self._tray.notify("文件不存在", str(pdf), error=True)
            return

        key = str(pdf.resolve()).lower()
        existing = self._readers.get(key)
        if existing is not None:
            existing.showNormal()
            existing.raise_()
            existing.activateWindow()
            return

        try:
            window = ReaderWindow(pdf, self._cfg, ocr=self._ocr)
        except Exception as exc:
            log.exception("打开 PDF 失败")
            self._tray.notify("无法打开 PDF", str(exc), error=True)
            return

        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.closed.connect(functools.partial(self._on_reader_closed, key))
        self._readers[key] = window
        window.show()

        self._remember(pdf)
        log.info("打开论文：%s", pdf)

    def _is_in_library_dirs(self, pdf: Path) -> bool:
        try:
            resolved = pdf.resolve()
        except OSError:
            resolved = pdf
        for raw_dir in self._cfg.library.dirs:
            text = str(raw_dir).strip()
            if not text:
                continue
            try:
                root = Path(text).resolve()
                resolved.relative_to(root)
                return True
            except (OSError, ValueError):
                continue
        return False

    def remove_paper(self, path: str) -> None:
        """从主界面移除论文，并删除其便签/荧光笔/摘要文件（不删原 PDF）。"""
        pdf = Path(path)
        try:
            key = str(pdf.resolve()).lower()
        except OSError:
            key = str(pdf).lower()

        opened = self._readers.pop(key, None)
        if opened is not None:
            opened.skip_save_on_close()
            opened.close()

        delete_sidecar(pdf)
        invalidate_sidecar_cache(pdf)
        self._cfg.library.remove(pdf, hide=self._is_in_library_dirs(pdf))
        try:
            save_config(self._cfg)
        except Exception:
            log.warning("移除论文后保存配置失败", exc_info=True)
        self._home.set_config(self._cfg)
        log.info("已从列表移除论文并清除便签：%s", pdf)

    def _remember(self, pdf: Path) -> None:
        text = str(pdf)
        if not (self._cfg.library.recent and self._cfg.library.recent[0] == text):
            self._cfg.library.remember(text)
            try:
                save_config(self._cfg)
            except Exception:
                log.warning("记录最近打开失败", exc_info=True)
        self._home.refresh_async()

    def _on_reader_closed(self, key: str, _path: str) -> None:
        self._readers.pop(key, None)
        self._home.refresh_async()

    # ---------------------------------------------------------- 窗口
    def show_home(self) -> None:
        self._home.show_home()

    def open_settings(self, first_run: bool = False) -> None:
        dialog = SettingsDialog(self._cfg, first_run=first_run, parent=self._home)
        dialog.saved.connect(self._on_config_saved)
        dialog.exec()

    def _on_config_saved(self, cfg: AppConfig) -> None:
        self._cfg = cfg
        self._home.set_config(cfg)
        for window in self._readers.values():
            window.apply_config(cfg)
        log.info("配置已更新")
        self._tray.notify("设置已保存", "新配置已生效")

    # ---------------------------------------------------------- 兜底与退出
    def _on_ocr_status(self, status: str, detail: str) -> None:
        log.info("OCR 状态：%s（%s）", detail, status)
        if status == STATUS_ERROR:
            self._tray.notify("文字识别不可用", detail, error=True)

    def _on_unhandled_error(self, message: str) -> None:
        try:
            self._tray.notify("程序遇到异常", f"{message}\n详情见日志", error=True)
        except Exception:
            pass

    def quit(self) -> None:
        log.info("正在退出")
        self._home.set_quitting()
        self._home.close()
        for window in list(self._readers.values()):
            window.close()
        self._readers.clear()
        self._ocr.shutdown()
        self._tray.hide()
        self._app.quit()
