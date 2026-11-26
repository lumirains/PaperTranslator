"""视觉常量与控件样式：深色玻璃质感，克制、低打扰。"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

FONT_FAMILY = "Microsoft YaHei UI"

COLORS = {
    "bg": "#1B1D22",
    "bg_alt": "#24272E",
    "bg_hover": "#2E3340",
    "bg_press": "#262A33",
    "border": "#3A3F4A",
    "text": "#E8EAF0",
    "text_dim": "#9AA0AB",
    "text_faint": "#6B7280",
    "accent": "#5B8CFF",
    "accent_hi": "#7BA3FF",
    "success": "#3DDC97",
    "danger": "#FF6B6B",
    "warn": "#F2C14E",
}

# 卡片背景 95% 不透明，保持玻璃质感又不影响阅读
CARD_BG = "rgba(27, 29, 34, 242)"

BASE_QSS = f"""
* {{
    font-family: "{FONT_FAMILY}", "Microsoft YaHei", "Segoe UI";
}}
QWidget#Card {{
    background-color: {CARD_BG};
    border: 1px solid {COLORS["border"]};
    border-radius: 12px;
}}
QWidget#Panel {{
    background-color: {COLORS["bg"]};
    border: none;
}}
QLabel#Title {{
    color: {COLORS["text"]};
    font-size: 13px;
    font-weight: 600;
}}
QLabel#Section {{
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 600;
}}
QLabel#Meta {{
    color: {COLORS["text_dim"]};
    font-size: 11px;
}}
QLabel#Hint {{
    color: {COLORS["text_faint"]};
    font-size: 11px;
}}
QLabel#Error {{
    color: {COLORS["danger"]};
    font-size: 12px;
}}
QTextBrowser#Body {{
    background: transparent;
    border: none;
    color: {COLORS["text"]};
    font-size: 13px;
    selection-background-color: {COLORS["accent"]};
}}
QPushButton#Ghost {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {COLORS["text_dim"]};
    font-size: 12px;
    padding: 4px 8px;
}}
QPushButton#Ghost:hover {{
    background: {COLORS["bg_hover"]};
    color: {COLORS["text"]};
}}
QPushButton#Ghost:pressed {{
    background: {COLORS["bg_press"]};
}}
QPushButton#Ghost:checked {{
    background: rgba(91, 140, 255, 0.18);
    color: {COLORS["accent_hi"]};
}}
QPushButton#Primary {{
    background: {COLORS["accent"]};
    border: none;
    border-radius: 8px;
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 600;
    padding: 7px 18px;
}}
QPushButton#Primary:hover {{
    background: {COLORS["accent_hi"]};
}}
QPushButton#Primary:pressed {{
    background: #4A78E0;
}}
QPushButton#Primary:disabled {{
    background: {COLORS["border"]};
    color: {COLORS["text_faint"]};
}}
QLineEdit, QPlainTextEdit, QComboBox {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    color: {COLORS["text"]};
    font-size: 12px;
    padding: 6px 8px;
    selection-background-color: {COLORS["accent"]};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid {COLORS["accent"]};
}}
QLineEdit:disabled, QComboBox:disabled {{
    color: {COLORS["text_faint"]};
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["border"]};
    color: {COLORS["text"]};
    outline: none;
    selection-background-color: {COLORS["bg_hover"]};
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px 0;
}}
QScrollBar::handle:vertical {{
    background: {COLORS["border"]};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #4A5060;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QToolTip {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["border"]};
    color: {COLORS["text"]};
    padding: 4px 6px;
}}
QCheckBox {{
    color: {COLORS["text"]};
    font-size: 12px;
    spacing: 6px;
}}
QCheckBox::indicator {{
    width: 14px;
    height: 14px;
    border-radius: 4px;
    border: 1px solid {COLORS["border"]};
    background: {COLORS["bg_alt"]};
}}
QCheckBox::indicator:checked {{
    background: {COLORS["accent"]};
    border: 1px solid {COLORS["accent"]};
}}
QMenu {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    color: {COLORS["text"]};
    padding: 5px;
}}
QMenu::item {{
    padding: 6px 26px 6px 12px;
    border-radius: 5px;
    font-size: 12px;
}}
QMenu::item:selected {{
    background: {COLORS["bg_hover"]};
}}
QMenu::item:disabled {{
    color: {COLORS["text_faint"]};
}}
QMenu::separator {{
    height: 1px;
    background: {COLORS["border"]};
    margin: 4px 8px;
}}
"""


def apply_shadow(widget: QWidget, blur: int = 28, dy: int = 6, alpha: int = 150) -> None:
    """无边框窗口的柔和投影。注意父窗口需留出 margin，否则阴影会被裁掉。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)


def make_app_icon(size: int = 64) -> QIcon:
    """内存绘制托盘图标，避免依赖外部图片资源。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rect = QRectF(3, 3, size - 6, size - 6)
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor("#6F9BFF"))
    gradient.setColorAt(1.0, QColor("#3D6BE0"))

    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.28, size * 0.28)
    painter.fillPath(path, QBrush(gradient))

    painter.setPen(QColor("#FFFFFF"))
    font = QFont(FONT_FAMILY)
    font.setPixelSize(int(size * 0.54))
    font.setWeight(QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, "译")
    painter.end()

    return QIcon(pixmap)


def elide(text: str, limit: int) -> str:
    text = (text or "").strip().replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"
