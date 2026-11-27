"""应用编排：把托盘、热键、截图、OCR、翻译、弹窗串成一条流水线。"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QApplication, QFileDialog

from .config import AppConfig, load_config, resolve_api_key, save_config
from .hotkey import HotkeyManager, normalize_hotkey
from .logging_setup import install_excepthook
from .ocr_engine import STATUS_ERROR, STATUS_LOADING, OcrEngine
from .paths import CONFIG_PATH
from .notes import get_store
from .notes_dialog import NotesDialog
from .pdf_locator import find_pdf, guess_pdf_name, locate_by_text
from .pdf_worker import PdfPatchWorker
from .popup import ResultPopup
from .sticky_note import StickyNoteDialog
from .screenshot import SelectionController, SelectionResult
from .settings import SettingsDialog
from .storage import append_history, build_record, new_record_id, save_screenshot
from .tray import Tray
from .translator import TranslationService

log = logging.getLogger(__name__)

STATE_IDLE = "idle"
STATE_SELECTING = "selecting"
STATE_OCR = "ocr"
STATE_TRANSLATING = "translating"


class AppController(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self._app = app
        self._cfg: AppConfig = load_config()
        self._state = STATE_IDLE
        self._started_at = 0.0

        self._record_id = ""
        self._shot_path: Any = None
        self._source_text = ""
        self._source_window = ""
        self._ocr_request = -1
        self._last_error = ""
        self._last_image = None
        self._translated_text = ""
        self._patch_worker: PdfPatchWorker | None = None
        self._last_pdf_path: str = ""

        self._tray = Tray(self)
        self._hotkey = HotkeyManager(self)
        self._ocr = OcrEngine(use_gpu=self._cfg.ocr.gpu != "off", parent=self)
        self._translator = TranslationService(self)
        self._selection = SelectionController(self)
        self._popup = ResultPopup(
            width=self._cfg.ui.popup_width,
            max_height=self._cfg.ui.popup_max_height,
        )

        self._wire()

    # ---------------------------------------------------------- 连线
    def _wire(self) -> None:
        self._tray.translate_requested.connect(self.request_translate)
        self._tray.settings_requested.connect(self.open_settings)
        self._tray.notes_requested.connect(self.open_notes_manager)
        self._tray.quit_requested.connect(self.quit)

        self._hotkey.activated.connect(self.request_translate)
        self._hotkey.error.connect(self._on_hotkey_error)
        self._hotkey.registered.connect(self._tray.set_hotkey_text)

        self._selection.finished.connect(self._on_selection_finished)

        self._ocr.status_changed.connect(self._on_ocr_status)
        self._ocr.recognized.connect(self._on_ocr_recognized)
        self._ocr.failed.connect(self._on_ocr_failed)

        self._translator.finished.connect(self._on_translate_finished)
        self._translator.failed.connect(self._on_translate_failed)

        self._popup.copy_requested.connect(self._on_copy)
        self._popup.cancel_requested.connect(self._on_cancel)
        self._popup.retry_requested.connect(self._on_retry)
        self._popup.sticky_requested.connect(self._on_sticky_requested)

    # ---------------------------------------------------------- 启动
    def start(self) -> None:
        install_excepthook(self._on_unhandled_error)
        self._tray.show()
        self._tray.set_ocr_status("初始化中…")

        if not self._hotkey.bind(self._cfg.hotkey):
            self._tray.notify("快捷键不可用", f"无法注册 {self._cfg.hotkey}，请到设置里换一个", error=True)
        else:
            self._tray.set_hotkey_text(normalize_hotkey(self._cfg.hotkey))

        self._ocr.start()
        log.info("应用已启动")

        if self._needs_setup():
            QTimer.singleShot(700, lambda: self.open_settings(first_run=True))

    def _needs_setup(self) -> bool:
        if not CONFIG_PATH.exists():
            return True
        if self._cfg.llm.provider == "mock":
            return False
        key, _ = resolve_api_key(self._cfg.llm)
        return not key

    # ---------------------------------------------------------- 主流程
    def request_translate(self) -> None:
        if self._selection.active:
            return
        if self._state == STATE_OCR:
            self._tray.notify("请稍候", "正在识别上一张截图")
            return
        if self._state == STATE_TRANSLATING:
            self._translator.cancel()

        if not self._selection.start():
            self._tray.notify("无法截图", "没有找到可用显示器，请查看日志", error=True)
            self._state = STATE_IDLE
            return

        self._popup.hide()
        self._state = STATE_SELECTING

    def _on_selection_finished(self, result: SelectionResult | None) -> None:
        if result is None:
            self._state = STATE_IDLE
            return

        if self._ocr.status == STATUS_ERROR:
            self._state = STATE_IDLE
            self._tray.notify("OCR 不可用", "文字识别引擎未成功加载，请查看日志", error=True)
            return

        self._started_at = time.perf_counter()
        self._record_id = new_record_id()
        self._source_window = result.source_window
        self._source_text = ""
        self._translated_text = ""
        self._last_error = ""
        self._last_image = result.image

        # 先把图落盘，避免后续任何失败导致原始素材丢失
        self._shot_path = save_screenshot(result.image, self._record_id)

        self._state = STATE_OCR
        self._popup.show_pending_ocr()
        self._ocr_request = self._ocr.request(result.image)

        if self._ocr.status == STATUS_LOADING:
            log.info("OCR 仍在加载，任务已排队")

    # ---------------------------------------------------------- OCR 回调
    def _on_ocr_status(self, status: str, detail: str) -> None:
        self._tray.set_ocr_status(detail, ok=status != STATUS_ERROR)
        if status == STATUS_ERROR:
            self._tray.notify("OCR 加载失败", detail, error=True)

    def _on_ocr_recognized(self, request_id: int, lines: list, text: str) -> None:
        if request_id != self._ocr_request:
            return
        if not text.strip():
            self._state = STATE_IDLE
            self._popup.show_error("没有识别到文字，请框选包含正文的清晰区域", retryable=False)
            self._persist(error="未识别到文字")
            return

        self._source_text = text
        self._state = STATE_TRANSLATING
        self._popup.show_loading(self._model_text())
        self._translator.translate(text, self._cfg)

    def _on_ocr_failed(self, request_id: int, message: str) -> None:
        if request_id != self._ocr_request:
            return
        self._state = STATE_IDLE
        self._last_error = message
        self._popup.show_error(message, retryable=False)
        self._persist(error=message)

    # ---------------------------------------------------------- 翻译回调
    def _model_text(self) -> str:
        llm = self._cfg.llm.resolved()
        return f"{llm.provider} · {llm.model}"

    def _on_translate_finished(self, _request_id: int, text: str) -> None:
        self._state = STATE_IDLE
        self._translated_text = text
        self._popup.show_result(text, self._model_text())
        self._persist(translated=text)
        self._maybe_patch_pdf()

    def _on_translate_failed(self, _request_id: int, message: str, retryable: bool) -> None:
        self._state = STATE_IDLE
        self._last_error = message
        self._popup.show_error(message, retryable=retryable, model_text=self._model_text())
        self._persist(error=message)
        log.warning("翻译失败：%s", message)

    # ---------------------------------------------------------- 交互
    def _on_copy(self) -> None:
        if self._popup.copy_to_clipboard():
            self._tray.notify("已复制", "译文已复制到剪贴板")

    def _on_cancel(self) -> None:
        self._translator.cancel()
        self._state = STATE_IDLE
        self._popup.hide()

    def _on_retry(self) -> None:
        if not self._source_text:
            return
        self._state = STATE_TRANSLATING
        self._popup.show_loading(self._model_text())
        self._translator.translate(self._source_text, self._cfg)

    def open_settings(self, first_run: bool = False) -> None:
        dialog = SettingsDialog(self._cfg, first_run=first_run)
        dialog.saved.connect(self._on_config_saved)
        dialog.exec()

    def _on_config_saved(self, cfg: AppConfig) -> None:
        old_hotkey = self._cfg.hotkey
        self._cfg = cfg
        if cfg.hotkey != old_hotkey:
            if not self._hotkey.bind(cfg.hotkey):
                self._tray.notify("快捷键未生效", "新快捷键注册失败，已保留原快捷键", error=True)
        log.info("配置已更新")
        self._tray.notify("设置已保存", "新配置已生效")

    def _on_hotkey_error(self, message: str) -> None:
        self._tray.notify("快捷键异常", message, error=True)

    # ---------------------------------------------------------- PDF 回贴
    def _on_sticky_requested(self) -> None:
        """手动贴便签：先锁定 PDF 与页码，位置大小交给用户拖。"""
        if not self._translated_text.strip():
            return

        pdf_path = self._resolve_pdf_path()
        if pdf_path is None:
            return
        self._last_pdf_path = str(pdf_path)

        page_index = 0
        initial_rect = None
        if self._source_text:
            try:
                location = locate_by_text(str(pdf_path), self._source_text)
            except Exception as exc:
                log.warning("定位失败，进入手动放置：%s", exc)
                location = None
            if location is not None:
                page_index = location.page_index
                initial_rect = location.rect

        self._popup.hide()
        dialog = StickyNoteDialog(
            pdf_path,
            self._translated_text,
            page_index=page_index,
            initial_rect=initial_rect,
            style=self._cfg.pdf.patch_mode,
        )
        if dialog.exec() and dialog.result_path is not None:
            self._tray.notify("已贴便签", dialog.result_path.name)

    def open_notes_manager(self) -> None:
        pdf_path = self._current_pdf()
        if pdf_path is None:
            self._tray.notify("没有可管理的 PDF", "先翻译一次，或在设置里配置论文目录")
            return

        notes = get_store().load(pdf_path)
        if not notes:
            self._tray.notify("暂无便签", f"{pdf_path.name} 上还没有便签")
            return

        dialog = NotesDialog(pdf_path)
        if dialog.exec() and dialog.result_path is not None:
            self._tray.notify("便签已更新", dialog.result_path.name)

    def _current_pdf(self) -> Path | None:
        for candidate in (self._last_pdf_path, self._cfg.pdf.last_path):
            if candidate and Path(candidate).exists():
                return Path(candidate)
        return None

    def _resolve_pdf_path(self) -> Path | None:
        """按「窗口标题 -> 上次用过 -> 手动选择」的顺序找 PDF，尽量不打断用户。"""
        name = guess_pdf_name(self._source_window)
        if name:
            found = find_pdf(name, self._cfg.pdf.dirs)
            if found is not None:
                self._remember_pdf(found)
                return found

        for candidate in (self._last_pdf_path, self._cfg.pdf.last_path):
            if candidate and Path(candidate).exists():
                path = Path(candidate)
                self._remember_pdf(path)
                return path

        selected, _ = QFileDialog.getOpenFileName(
            None, "选择这次截图对应的 PDF", str(Path.home()), "PDF 文件 (*.pdf)"
        )
        if not selected:
            return None

        resolved = Path(selected)
        self._remember_pdf(resolved)
        if str(resolved.parent) not in self._cfg.pdf.dirs:
            self._cfg.pdf.dirs.append(str(resolved.parent))
        return resolved

    def _remember_pdf(self, path: Path) -> None:
        self._last_pdf_path = str(path)
        if self._cfg.pdf.last_path == str(path):
            return
        self._cfg.pdf.last_path = str(path)
        try:
            save_config(self._cfg)
        except Exception:
            log.warning("记录 PDF 路径失败", exc_info=True)

    def _maybe_patch_pdf(self) -> None:
        """只有开启自动贴回且配置了论文目录才会尝试，避免无意义的扫描。"""
        if not self._cfg.pdf.auto_patch or not self._cfg.pdf.dirs:
            return
        if self._last_image is None or not self._source_text or not self._translated_text:
            return
        if self._patch_worker is not None and self._patch_worker.isRunning():
            return

        worker = PdfPatchWorker(
            self._cfg.pdf,
            self._source_window,
            self._source_text,
            self._translated_text,
            self._last_image,
            self,
        )
        worker.succeeded.connect(self._on_patch_succeeded)
        worker.failed.connect(self._on_patch_failed)
        worker.skipped.connect(self._on_patch_skipped)
        worker.finished.connect(self._on_patch_finished)
        self._patch_worker = worker
        worker.start()
        log.info("开始尝试 PDF 回贴")

    def _on_patch_succeeded(self, result) -> None:
        self._tray.notify(
            "已贴回 PDF",
            f"{result.output_path.name} 第 {result.page_index + 1} 页",
        )
        try:
            append_history(
                {
                    "kind": "pdf_patch",
                    "record_id": self._record_id,
                    "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "output": str(result.output_path),
                    "page": result.page_index + 1,
                    "rect": [round(v, 2) for v in result.rect],
                }
            )
        except Exception:
            log.exception("写入回贴记录失败")

    def _on_patch_failed(self, message: str) -> None:
        # 自动回贴是后台行为，失败只记日志，不打断用户；手动便签对话框里有明确提示
        log.warning("PDF 回贴失败：%s", message)

    def _on_patch_skipped(self, message: str) -> None:
        log.info("跳过 PDF 回贴：%s", message)

    def _on_patch_finished(self) -> None:
        self._patch_worker = None

    # ---------------------------------------------------------- 存档
    def _persist(self, translated: str = "", error: str = "") -> None:
        if not self._record_id:
            return
        elapsed = int((time.perf_counter() - self._started_at) * 1000) if self._started_at else None
        try:
            append_history(
                build_record(
                    record_id=self._record_id,
                    source_text=self._source_text,
                    translated_text=translated,
                    model=self._cfg.llm.resolved().model,
                    provider=self._cfg.llm.provider,
                    image_path=self._shot_path,
                    source_window=self._source_window,
                    pdf=None,  # 预留：PDF 回贴成功后回填
                    elapsed_ms=elapsed,
                    error=error,
                )
            )
        except Exception:
            log.exception("写入历史失败")

    # ---------------------------------------------------------- 兜底
    def _on_unhandled_error(self, message: str) -> None:
        try:
            self._tray.notify("程序遇到异常", f"{message}\n详情见日志", error=True)
        except Exception:
            pass

    def quit(self) -> None:
        log.info("正在退出")
        try:
            self._hotkey.unbind()
        except Exception:
            pass
        if self._patch_worker is not None and self._patch_worker.isRunning():
            self._patch_worker.wait(3000)
        self._translator.shutdown()
        self._ocr.shutdown()
        self._app.quit()
