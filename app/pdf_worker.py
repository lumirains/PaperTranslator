"""后台完成「找 PDF -> 定位 -> 贴译文」，不阻塞界面。

只要用户配置了论文目录，翻译成功后就会静默尝试；失败只记日志，不弹窗打扰。
"""

from __future__ import annotations

import logging

import numpy as np
from PySide6.QtCore import QThread, Signal

from .config import PdfConfig
from .pdf_locator import find_pdf, guess_pdf_name, locate
from .pdf_patch import PatchResult, default_output_path, patch_pdf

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

        target = default_output_path(path)
        # 已有 _zh.pdf 时继续叠加，避免多次翻译互相覆盖
        base = target if target.exists() else None
        result: PatchResult = patch_pdf(
            location,
            self._translated_text,
            target,
            dpi=self._cfg.render_dpi,
            style=self._cfg.patch_mode,
            base_path=base,
        )
        log.info("PDF 回贴完成：%s", result.output_path)
        self.succeeded.emit(result)
