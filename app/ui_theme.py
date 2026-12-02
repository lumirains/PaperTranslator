"""视觉常量与控件样式：晨纸亮色、低打扰、阅读优先。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

FONT_FAMILY = "Microsoft YaHei UI"

# 图标资源：scripts/build_icon.py 生成
ICON_PNG = Path(__file__).resolve().parent / "assets" / "icon.png"

# 配色取自浔汐设计稿「灯下 · By Lamplight」晨纸（亮色）组：暖米白纸 + 陶橙交互点
COLORS = {
    "bg": "#F4EFE4",
    "bg_alt": "#FFFDF7",
    "bg_hover": "#EFE7D6",
    "bg_press": "#E7DDC8",
    "surface": "#FFFDF7",
    "bar": "#FFF8F4",
    "group": "#F4EFE4",
    "border": "#E8DFCC",
    "border_strong": "#D6CBB4",
    "text": "#38312A",
    "text_dim": "#6F6656",
    "text_faint": "#9A8F7B",
    "accent": "#A9701F",
    "accent_hi": "#C08A3A",
    "accent_press": "#8A5A14",
    "success": "#5E6B37",
    "danger": "#A8503F",
    "warn": "#8A6E22",
    "warm": "#A85F3C",
    "scroll": "#DCD2BE",
    "marker": "#F2C94C",
}

# 卡片背景 95% 不透明，保持纸感又不影响阅读
CARD_BG = "rgba(255, 253, 247, 244)"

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
    background: rgba(169, 112, 31, 0.12);
    color: {COLORS["accent"]};
}}
QPushButton#Primary {{
    background: {COLORS["accent"]};
    border: none;
    border-radius: 8px;
    color: #FFFDF7;
    font-size: 13px;
    font-weight: 600;
    padding: 7px 18px;
}}
QPushButton#Primary:hover {{
    background: {COLORS["accent_hi"]};
}}
QPushButton#Primary:pressed {{
    background: {COLORS["accent_press"]};
}}
QPushButton#Primary:disabled {{
    background: {COLORS["border"]};
    color: {COLORS["text_faint"]};
}}
QLineEdit, QPlainTextEdit, QComboBox {{
    background: {COLORS["bg_alt"]};
    border: 1px solid {COLORS["border_strong"]};
    border-radius: 8px;
    color: {COLORS["text"]};
    font-size: 12px;
    padding: 6px 8px;
    selection-background-color: {COLORS["accent"]};
    selection-color: #FFFDF7;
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
    background: {COLORS["scroll"]};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #C9BDA5;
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

# 窗口级样式：主界面、阅读器工具栏、状态栏。与 BASE_QSS 一起加载。
WINDOW_QSS = f"""
QMainWindow, QDialog {{
    background: {COLORS["bg"]};
}}
QWidget#Panel {{
    background: {COLORS["bg"]};
}}
QLabel#H1 {{
    color: {COLORS["text"]};
    font-size: 17px;
    font-weight: 600;
}}
QLabel#Empty {{
    color: {COLORS["text_faint"]};
    font-size: 12px;
}}
QListWidget#Papers {{
    background: transparent;
    border: none;
    outline: none;
}}
QListWidget#Papers::item {{
    background: transparent;
    border: none;
}}
QListWidget#Papers::item:selected {{
    background: transparent;
}}
QToolBar {{
    background: {COLORS["bar"]};
    border: none;
    border-bottom: 1px solid {COLORS["border"]};
    spacing: 8px;
    padding: 7px 14px;
}}
QToolBar QToolButton {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {COLORS["text_dim"]};
    font-size: 12px;
    padding: 5px 9px;
}}
QToolBar QToolButton:hover {{
    background: {COLORS["bg_hover"]};
    color: {COLORS["text"]};
}}
QToolBar QToolButton:checked {{
    background: rgba(169, 112, 31, 0.14);
    color: {COLORS["accent"]};
    font-weight: 600;
}}
QToolBar QToolButton:pressed {{
    background: {COLORS["bg_press"]};
}}
QToolBar QToolButton:disabled {{
    color: {COLORS["text_faint"]};
}}
QToolBar::separator {{
    width: 1px;
    background: {COLORS["border"]};
    margin: 4px 6px;
}}
QFrame#Group {{
    background: {COLORS["group"]};
    border: none;
    border-radius: 8px;
}}
QFrame#Group QToolButton {{
    background: transparent;
    border: 1px solid transparent;
    border-bottom: 2px solid transparent;
    border-radius: 6px;
    color: {COLORS["text_dim"]};
    font-size: 12px;
    padding: 2px 8px;
}}
QFrame#Group QToolButton:hover {{
    background: {COLORS["bg_hover"]};
    color: {COLORS["text"]};
}}
QFrame#Group QToolButton:checked {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["accent"]};
    border-bottom: 2px solid {COLORS["accent"]};
    color: {COLORS["accent"]};
    font-weight: 600;
}}
QToolButton#Ghost {{
    background: transparent;
    border: none;
    border-radius: 6px;
    color: {COLORS["text_dim"]};
    font-size: 12px;
    padding: 4px 10px;
}}
QToolButton#Ghost:hover {{
    background: {COLORS["bg_hover"]};
    color: {COLORS["text"]};
}}
QToolButton#Ghost:checked {{
    background: transparent;
    color: {COLORS["accent"]};
    font-weight: 600;
}}
QLineEdit#PageInput {{
    background: transparent;
    border: none;
    border-radius: 5px;
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 600;
    padding: 2px 0;
    selection-background-color: {COLORS["accent"]};
}}
QLineEdit#PageInput:focus {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["accent"]};
}}
QComboBox#Zoom {{
    background: transparent;
    border: none;
    border-radius: 5px;
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 600;
    padding: 2px 4px;
}}
QComboBox#Zoom::drop-down {{
    width: 0px;
    border: none;
}}
QComboBox#Zoom QLineEdit {{
    background: transparent;
    border: none;
    padding: 0;
    color: {COLORS["text"]};
    font-size: 12px;
    font-weight: 600;
}}
QStatusBar {{
    background: {COLORS["bar"]};
    border-top: 1px solid {COLORS["border"]};
    color: {COLORS["text_dim"]};
    font-size: 11px;
    min-height: 27px;
}}
QStatusBar::item {{
    border: none;
}}
"""


# 主界面（论文库）样式：顶栏 / 筛选胶囊 / 空状态 / 拖放提示 / 页脚。
HOME_QSS = f"""
QFrame#HomeHeader {{
    background: {COLORS["bar"]};
    border: none;
    border-bottom: 1px solid {COLORS["border"]};
}}
QLabel#HomeBrand {{
    color: {COLORS["text"]};
    font-size: 15px;
    font-weight: 700;
}}
QLabel#HomeTagline {{
    color: {COLORS["text_faint"]};
    font-size: 11px;
}}
QLineEdit#HomeSearch {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border"]};
    border-radius: 8px;
    color: {COLORS["text"]};
    font-size: 12px;
    padding: 5px 10px;
    selection-background-color: {COLORS["accent"]};
}}
QLineEdit#HomeSearch:focus {{
    border: 1px solid {COLORS["accent"]};
}}
QPushButton#FilterPill {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 11px;
    color: {COLORS["text_dim"]};
    font-size: 12px;
    padding: 4px 14px;
}}
QPushButton#FilterPill:hover {{
    background: {COLORS["bg_hover"]};
    color: {COLORS["text"]};
}}
QPushButton#FilterPill:checked {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["accent"]};
    color: {COLORS["accent"]};
    font-weight: 600;
}}
QLabel#HomeCount {{
    color: {COLORS["text_dim"]};
    font-size: 11px;
}}
QFrame#EmptyCard {{
    background: {COLORS["surface"]};
    border: 1.5px dashed {COLORS["border_strong"]};
    border-radius: 14px;
}}
QLabel#EmptyTitle {{
    color: {COLORS["text"]};
    font-size: 15px;
    font-weight: 600;
}}
QLabel#EmptyHint {{
    color: {COLORS["text_dim"]};
    font-size: 12px;
}}
QPushButton#Secondary {{
    background: {COLORS["surface"]};
    border: 1px solid {COLORS["border_strong"]};
    border-radius: 8px;
    color: {COLORS["text"]};
    font-size: 13px;
    padding: 6px 16px;
}}
QPushButton#Secondary:hover {{
    background: {COLORS["bg_hover"]};
}}
QFrame#DropBanner {{
    background: rgba(169, 112, 31, 0.08);
    border: 1.5px dashed {COLORS["accent"]};
    border-radius: 10px;
}}
QLabel#DropText {{
    color: {COLORS["accent"]};
    font-size: 12px;
    font-weight: 600;
}}
QFrame#HomeFooter {{
    background: {COLORS["bar"]};
    border: none;
    border-top: 1px solid {COLORS["border"]};
}}
QPushButton#FooterLink {{
    background: transparent;
    border: none;
    color: {COLORS["text_dim"]};
    font-size: 11px;
    padding: 2px 4px;
    text-align: left;
}}
QPushButton#FooterLink:hover {{
    color: {COLORS["accent"]};
}}
"""

WINDOW_QSS += HOME_QSS


def apply_shadow(widget: QWidget, blur: int = 28, dy: int = 6, alpha: int = 150) -> None:
    """无边框窗口的柔和投影。注意父窗口需留出 margin，否则阴影会被裁掉。"""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)


def make_app_icon(size: int = 64) -> QIcon:
    """应用图标：优先用 assets/icon.png，缺文件时退回内存绘制的兜底样式。"""
    if ICON_PNG.is_file():
        icon = QIcon(str(ICON_PNG))
        if not icon.isNull():
            return icon

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    rect = QRectF(3, 3, size - 6, size - 6)
    gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
    gradient.setColorAt(0.0, QColor("#C08A3A"))
    gradient.setColorAt(1.0, QColor("#8A5A14"))

    path = QPainterPath()
    path.addRoundedRect(rect, size * 0.28, size * 0.28)
    painter.fillPath(path, QBrush(gradient))

    painter.setPen(QColor("#FFFDF7"))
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
