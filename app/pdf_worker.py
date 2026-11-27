"""后台完成「找 PDF -> 定位 -> 贴译文」，不阻塞界面。

只要用户配置了论文目录，翻译成功后就会静默尝试；失败只记日志，不弹窗打扰。
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QThread, Signal

from .config import PdfConfig
from .notes import Note, get_store, new_note_id
from .pdf_locator import find_pdf, guess_pdf_name, locate
from .pdf_patch import PatchResult, build_annotated_pdf, render_translation_image

log = logging.getLogger(__name__)


class PdfPatchWorker(QThread):
    succeeded = Signal(object)  # PatchResult
    failed = Signal(str)
    skipped = Signal(str)

    def __init__(
        self,
        pdf_cfg: PdfConfig,
        source_window: str,
        ocr_text: str,
        translated_text: str,
        screenshot_rgb: np.ndarray,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._cfg = pdf_cfg
        self._source_window = source_window
        self._ocr_text = ocr_text
        self._translated_text = translated_text
        self._screenshot = screenshot_rgb

    def run(self) -> None:
        try:
            self._run()
        except Exception as exc:  # 后台任务绝不能把异常抛到事件循环
            log.exception("PDF 回贴失败")
            self.failed.emit(str(exc))

    def _run(self) -> None:
        name = guess_pdf_name(self._source_window)
        if not name:
            self.skipped.emit("窗口标题里没有 PDF 文件名")
            return

        path = find_pdf(name, list(self._cfg.dirs))
        if path is None:
            self.skipped.emit(f"在论文目录中未找到 {name}")
            return

        location = locate(str(path), self._ocr_text, self._screenshot)
        if location is None:
            self.failed.emit("无法定位到该段落在 PDF 中的位置")
            return

        store = get_store()
        note_id = new_note_id()
        image, font_size, lines = render_translation_image(
            self._translated_text,
            location.width,
            location.height,
            dpi=self._cfg.render_dpi,
            style=self._cfg.patch_mode,
        )
        png_path = store.image_path(note_id)
        image.save(png_path)

        note = Note(
            note_id=note_id,
            page=location.page_index,
            rect=location.rect,
            image=str(png_path),
            text=self._translated_text,
            style=self._cfg.patch_mode,
            visible=True,
        )
        notes = store.add(path, note)
        target = build_annotated_pdf(path, notes)

        result = PatchResult(
            output_path=target,
            page_index=location.page_index,
            rect=location.rect,
            font_size_pt=font_size,
            line_count=lines,
            dpi=self._cfg.render_dpi,
        )
        log.info("PDF 回贴完成：%s", result.output_path)
        self.succeeded.emit(result)
