"""设置面板：翻译服务、密钥、模型、快捷键、代理。"""

from __future__ import annotations

import copy
import logging

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .config import PROVIDER_PRESETS, AppConfig, save_config
from .hotkey import normalize_hotkey, parse_hotkey
from .translator import TranslationService
from .ui_theme import apply_shadow

log = logging.getLogger(__name__)


class SettingsDialog(QDialog):
    saved = Signal(object)

    def __init__(self, cfg: AppConfig, first_run: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self._cfg = copy.deepcopy(cfg)
        self._first_run = first_run
        self._drag_offset: QPoint | None = None
        self._loading = True

        self._test_service = TranslationService(self)
        self._test_service.finished.connect(self._on_test_ok)
        self._test_service.failed.connect(self._on_test_failed)

        self._build_ui()
        self._fill_form()
        self._loading = False

    # ---------------------------------------------------------- 构建
    def _build_ui(self) -> None:
        self.setFixedWidth(440)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 12, 14, 16)

        card = QFrame(self)
        card.setObjectName("Card")
        apply_shadow(card)
        outer.addWidget(card)

        layout = QVBoxLayout(card)
        layout.setContentsMargins(18, 14, 18, 16)
        layout.setSpacing(10)

        # 标题栏
        header = QHBoxLayout()
        title = QLabel("设置" if not self._first_run else "初次使用，请先配置", card)
        title.setObjectName("Title")
        header.addWidget(title)
        header.addStretch(1)
        close_btn = QPushButton("✕", card)
        close_btn.setObjectName("Ghost")
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet("font-family: 'Segoe UI Symbol'; font-size: 13px; padding: 0;")
        close_btn.clicked.connect(self.reject)
        header.addWidget(close_btn)
        layout.addLayout(header)

        if self._first_run:
            intro = QLabel(
                "选择翻译服务并填入 API Key 即可开始。所有内容只在本机保存。",
                card,
            )
            intro.setObjectName("Hint")
            intro.setWordWrap(True)
            layout.addWidget(intro)

        layout.addSpacing(2)

        # 翻译服务
        self._provider = QComboBox(card)
        for key, preset in PROVIDER_PRESETS.items():
            self._provider.addItem(preset["label"], key)
        self._provider.currentIndexChanged.connect(self._on_provider_changed)
        layout.addWidget(self._label("翻译服务", card))
        layout.addWidget(self._provider)

        self._hint = QLabel("", card)
        self._hint.setObjectName("Hint")
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)

        # 接口地址
        layout.addWidget(self._label("接口地址", card))
        self._base_url = QLineEdit(card)
        self._base_url.setPlaceholderText("https://api.deepseek.com/v1")
        layout.addWidget(self._base_url)

        # API Key
        layout.addWidget(self._label("API Key", card))
        key_row = QHBoxLayout()
        key_row.setSpacing(6)
        self._api_key = QLineEdit(card)
        self._api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key.setPlaceholderText("sk-…")
        key_row.addWidget(self._api_key, 1)
        self._btn_eye = QPushButton("显示", card)
        self._btn_eye.setObjectName("Ghost")
        self._btn_eye.setFixedWidth(44)
        self._btn_eye.setCheckable(True)
        self._btn_eye.toggled.connect(self._toggle_key_visible)
        key_row.addWidget(self._btn_eye)
        layout.addLayout(key_row)

        # 模型
        layout.addWidget(self._label("模型", card))
        self._model = QLineEdit(card)
        self._model.setPlaceholderText("deepseek-chat")
        layout.addWidget(self._model)

        # 快捷键
        layout.addWidget(self._label("截图快捷键", card))
        self._hotkey = QLineEdit(card)
        self._hotkey.setPlaceholderText("alt+q")
        layout.addWidget(self._hotkey)

        # 代理
        layout.addWidget(self._label("HTTP 代理（留空自动检测）", card))
        self._proxy = QLineEdit(card)
        self._proxy.setPlaceholderText("http://127.0.0.1:7897")
        layout.addWidget(self._proxy)

        # 论文目录
        layout.addWidget(self._label("论文目录（多个用 ; 分隔）", card))
        self._pdf_dirs = QLineEdit(card)
        self._pdf_dirs.setPlaceholderText(r"D:\papers;E:\reading")
        layout.addWidget(self._pdf_dirs)

        dir_hint = QLabel("配置后，翻译成功时会自动把译文贴回对应的 PDF", card)
        dir_hint.setObjectName("Hint")
        dir_hint.setWordWrap(True)
        layout.addWidget(dir_hint)

        # 便签样式
        layout.addWidget(self._label("便签样式", card))
        self._patch_style = QComboBox(card)
        self._patch_style.addItem("便签（浅黄底，像便利贴）", "note")
        self._patch_style.addItem("极简（白底蓝边）", "mini")
        self._patch_style.addItem("覆盖原文（纯白底）", "cover")
        layout.addWidget(self._patch_style)

        self._auto_patch = QCheckBox("翻译后自动贴回 PDF（免去手动点贴）", card)
        layout.addWidget(self._auto_patch)

        # 错误提示
        self._error = QLabel("", card)
        self._error.setObjectName("Error")
        self._error.setWordWrap(True)
        self._error.hide()
        layout.addWidget(self._error)

        layout.addStretch(1)

        # 底部按钮
        footer = QHBoxLayout()
        self._btn_test = QPushButton("测试连接", card)
        self._btn_test.setObjectName("Ghost")
        self._btn_test.clicked.connect(self._test_connection)
        footer.addWidget(self._btn_test)
        footer.addStretch(1)

        btn_cancel = QPushButton("取消", card)
        btn_cancel.setObjectName("Ghost")
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)

        self._btn_save = QPushButton("保存", card)
        self._btn_save.setObjectName("Primary")
        self._btn_save.clicked.connect(self._save)
        footer.addWidget(self._btn_save)

        layout.addLayout(footer)

    def _label(self, text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("Section")
        return label

    # ---------------------------------------------------------- 数据
    def _fill_form(self) -> None:
        llm = self._cfg.llm.resolved()
        index = self._provider.findData(llm.provider)
        self._provider.setCurrentIndex(max(0, index))
        self._base_url.setText(llm.base_url)
        self._api_key.setText(llm.api_key)
        self._model.setText(llm.model)
        self._hotkey.setText(normalize_hotkey(self._cfg.hotkey) if self._cfg.hotkey else "Alt+Q")
        self._proxy.setText(self._cfg.proxy)
        self._pdf_dirs.setText(";".join(self._cfg.pdf.dirs))
        style_index = self._patch_style.findData(self._cfg.pdf.patch_mode)
        self._patch_style.setCurrentIndex(max(0, style_index))
        self._auto_patch.setChecked(bool(self._cfg.pdf.auto_patch))
        self._apply_preset_hint(llm.provider)
        self._apply_enabled_state(llm.provider)

    def _on_provider_changed(self) -> None:
        if self._loading:
            return
        key = self._provider.currentData() or "custom"
        preset = PROVIDER_PRESETS.get(key, {})
        self._base_url.setText(preset.get("base_url", ""))
        self._model.setText(preset.get("model", ""))
        self._apply_preset_hint(key)
        self._apply_enabled_state(key)
        self._error.hide()

    def _apply_preset_hint(self, key: str) -> None:
        self._hint.setText(PROVIDER_PRESETS.get(key, {}).get("hint", ""))

    def _apply_enabled_state(self, key: str) -> None:
        is_mock = key == "mock"
        for widget in (self._base_url, self._api_key, self._model, self._btn_test):
            widget.setEnabled(not is_mock)

    def _toggle_key_visible(self, visible: bool) -> None:
        self._api_key.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )
        self._btn_eye.setText("隐藏" if visible else "显示")

    # ---------------------------------------------------------- 校验与保存
    def _collect(self) -> AppConfig | None:
        cfg = copy.deepcopy(self._cfg)
        provider = self._provider.currentData() or "custom"
        cfg.llm.provider = str(provider)
        cfg.llm.base_url = self._base_url.text().strip()
        cfg.llm.api_key = self._api_key.text().strip()
        cfg.llm.model = self._model.text().strip()
        cfg.proxy = self._proxy.text().strip()
        cfg.pdf.dirs = [
            part.strip() for part in self._pdf_dirs.text().split(";") if part.strip()
        ]
        cfg.pdf.patch_mode = str(self._patch_style.currentData() or "note")
        cfg.pdf.auto_patch = self._auto_patch.isChecked()

        hotkey_text = self._hotkey.text().strip()
        try:
            parse_hotkey(hotkey_text)
        except ValueError as exc:
            self._show_error(f"快捷键无效：{exc}")
            return None
        cfg.hotkey = hotkey_text.lower()

        if provider != "mock":
            if not cfg.llm.base_url:
                self._show_error("请填写接口地址")
                return None
            if not cfg.llm.model:
                self._show_error("请填写模型名")
                return None
            if not cfg.llm.api_key and provider != "ollama":
                self._show_error("请填写 API Key")
                return None
        return cfg

    def _save(self) -> None:
        cfg = self._collect()
        if cfg is None:
            return
        try:
            save_config(cfg)
        except Exception as exc:
            log.exception("保存配置失败")
            self._show_error(f"保存失败：{exc}")
            return
        self._cfg = cfg
        self.saved.emit(cfg)
        self.accept()

    def _show_error(self, message: str) -> None:
        self._error.setText(message)
        self._error.show()

    # ---------------------------------------------------------- 测试连接
    def _test_connection(self) -> None:
        cfg = self._collect()
        if cfg is None:
            return
        self._error.hide()
        self._btn_test.setEnabled(False)
        self._btn_test.setText("测试中…")
        # 只发一条极短的请求，避免浪费额度
        self._test_service.translate("Hello", cfg)

    def _reset_test_button(self) -> None:
        self._btn_test.setEnabled(True)
        self._btn_test.setText("测试连接")

    def _on_test_ok(self, _request_id: int, _text: str) -> None:
        self._reset_test_button()
        self._hint.setText("连接正常，可以开始使用了。")

    def _on_test_failed(self, _request_id: int, message: str, _retryable: bool) -> None:
        self._reset_test_button()
        self._show_error(message)

    # ---------------------------------------------------------- 窗口拖拽
    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and event.position().toPoint().y() < 56:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag_offset = None
        super().mouseReleaseEvent(event)
