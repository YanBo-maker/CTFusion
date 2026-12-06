"""CTFusion 全局暗色终端主题（深灰蓝底 + 青绿强调色 + 等宽输出区）。

设计要点：
- 所有颜色集中在 TOKENS，面板里需要手写状态色时从这里取，不再散落十六进制字面量；
- 以 Fusion 样式 + 暗色 QPalette 打底，并在 QSS 中对所有容器、输入控件、列表、菜单
  同时显式声明 background 与 color，杜绝在 Windows 浅色系统主题或旧版 PySide6 下
  回退成“黑底黑字”；
- 注意：QSS 不对 QTableView 设置字体/内边距。Hex 查看器的自绘代理依赖表格自身字体
  与固定的文本边距来计算字节命中位置，样式表一旦介入会让高亮错位；
- 设置环境变量 CTFUSION_THEME=classic 可跳过主题，回到系统原生外观（排查问题用）。
"""

from __future__ import annotations

import ctypes
import os
import sys
import tempfile
from pathlib import Path
from string import Template

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import QApplication, QWidget

TOKENS: dict[str, str] = {
    # 底色层级：窗口 < 面板 < 输入框 < 悬停 < 按下
    "bg0": "#0b0f14",
    "bg1": "#111722",
    "bg2": "#0e131b",
    "bg3": "#1a2230",
    "bg4": "#243044",
    "border": "#2a3648",
    "border_hi": "#4b5e78",
    "scroll": "#2f3e54",
    # 文字（提高次要文字与禁用态亮度，确保深色底清晰可读）
    "text": "#e2e8f0",
    "muted": "#94a3b8",
    "muted_dim": "#64748b",
    # 强调色
    "accent": "#00e5a0",
    "accent_hi": "#3dffc0",
    "accent_dim": "#0d7a58",
    "accent2": "#38bdf8",
    "accent2_bg": "#0c2233",
    "sel": "#0f4f43",
    "sel_soft": "#0d2e2b",
    # 状态色
    "ok": "#34d399",
    "ok_bg": "#0d2a22",
    "ok_dim": "#14654b",
    "warn": "#fbbf24",
    "warn_bg": "#2a2108",
    "warn_dim": "#7a5a0e",
    "info": "#7cc4ff",
    "info_bg": "#0c2233",
    "info_dim": "#1f5f8a",
    "danger": "#f87171",
}

# 供面板直接引用的语义色
OK = TOKENS["ok"]
DANGER = TOKENS["danger"]
MUTED = TOKENS["muted"]
WARN = TOKENS["warn"]

_MONO = '"Cascadia Mono", "Cascadia Code", Consolas, "Microsoft YaHei UI", monospace'

_QSS = Template(r"""
QWidget { color:$text; }
QMainWindow, QDialog, QMessageBox { background:$bg0; color:$text; }
QLabel, QCheckBox, QRadioButton { background:transparent; color:$text; }
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled { color:$muted_dim; }

QToolTip { background:$bg3; color:$text; border:1px solid $accent_dim; padding:4px 6px; }
QStatusBar { background:$bg0; color:$muted; }

QMenuBar { background:$bg0; color:$text; border-bottom:1px solid $border; }
QMenuBar::item { background:transparent; color:$text; padding:5px 11px; }
QMenuBar::item:selected { background:$bg3; color:$accent; }
QMenu { background:$bg1; color:$text; border:1px solid $border; padding:4px; }
QMenu::item { color:$text; padding:6px 24px 6px 18px; border-radius:4px; }
QMenu::item:selected { background:$sel; color:$accent; }
QMenu::item:disabled { color:$muted_dim; }
QMenu::separator { height:1px; background:$border; margin:4px 8px; }

QGroupBox { background:$bg1; color:$text; border:1px solid $border; border-radius:8px;
            margin-top:8px; padding:14px 12px 10px 12px; }
QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left;
                   left:12px; top:0px; padding:0 5px;
                   color:$accent; font-weight:bold; }

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background:$bg2; color:$text; border:1px solid $border; border-radius:6px; padding:5px 8px;
    selection-background-color:$sel; selection-color:#ffffff; }
QLineEdit, QPlainTextEdit, QTextEdit { font-family:$mono; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border:1px solid $accent; }
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled,
QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    color:$muted_dim; background:$bg1; border-color:$border; }
QComboBox QAbstractItemView, QComboBoxPrivateContainer {
    background:$bg1; color:$text; border:1px solid $border;
    selection-background-color:$sel; selection-color:$accent; outline:0; }
QComboBox QAbstractItemView::item { color:$text; padding:4px 8px; }
QComboBox QAbstractItemView::item:selected { background:$sel; color:$accent; }

QPushButton, QToolButton { background:$bg3; color:$text; border:1px solid $border;
    border-radius:6px; padding:6px 14px; }
QToolButton { padding:3px 8px; }
QPushButton:hover, QToolButton:hover { background:$bg4; border-color:$accent_dim; color:$accent; }
QPushButton:pressed, QToolButton:pressed { background:$sel; color:$accent_hi; }
QPushButton:disabled, QToolButton:disabled { color:$muted_dim; background:$bg1; border-color:$border; }
QToolButton:checked { background:$sel; color:$accent; border-color:$accent_dim; }
QPushButton[primary="true"] { background:$accent; color:#00130d; border:1px solid $accent;
    font-weight:bold; }
QPushButton[primary="true"]:hover { background:$accent_hi; border-color:$accent_hi; color:#00130d; }
QPushButton[primary="true"]:disabled { background:$bg3; border-color:$border; color:$muted_dim; }
QPushButton[variant="ai"] { background:transparent; color:$accent2; border:1px solid $accent2; }
QPushButton[variant="ai"]:hover { background:$accent2_bg; color:$accent2; border-color:$accent2; }

QTabWidget::pane { border:1px solid $border; border-radius:6px; top:-1px; background:$bg1; }
QTabBar::tab { background:transparent; color:$muted; padding:7px 14px; border:none;
    border-bottom:2px solid transparent; margin-right:2px; }
QTabBar::tab:hover { color:$text; }
QTabBar::tab:selected { color:$accent; border-bottom:2px solid $accent; }

QTreeView, QTableView, QListView {
    background:$bg1; color:$text; alternate-background-color:$bg2; border:1px solid $border;
    border-radius:6px; gridline-color:$border;
    selection-background-color:$sel; selection-color:#ffffff; }
QTreeView::item, QListView::item { color:$text; }
QTreeView::item { padding:3px 4px; }
QTreeView::item:hover, QListView::item:hover { background:$bg3; color:$text; }
QTreeView::item:selected, QListView::item:selected, QTableView::item:selected {
    background:$sel; color:#ffffff; }
QHeaderView::section { background:$bg3; color:$text; border:none;
    border-right:1px solid $border; border-bottom:1px solid $accent_dim;
    padding:5px 8px; font-weight:bold; }
QTableCornerButton::section { background:$bg3; border:none; }

QScrollBar:vertical { background:transparent; width:11px; margin:0; }
QScrollBar:horizontal { background:transparent; height:11px; margin:0; }
QScrollBar::handle:vertical { background:$scroll; min-height:30px; border-radius:5px; margin:2px; }
QScrollBar::handle:horizontal { background:$scroll; min-width:30px; border-radius:5px; margin:2px; }
QScrollBar::handle:hover { background:$accent_dim; }
QScrollBar::add-line, QScrollBar::sub-line { width:0; height:0; }
QScrollBar::add-page, QScrollBar::sub-page { background:transparent; }

QProgressBar { background:$bg2; border:1px solid $border; border-radius:5px;
    text-align:center; color:$text; }
QProgressBar::chunk { background:$accent; border-radius:4px; }
QSplitter::handle { background:$border; }
QCheckBox, QRadioButton { spacing:7px; }
QCheckBox::indicator { width:15px; height:15px; border-radius:3px;
    border:1px solid $border_hi; background:$bg2; }
QCheckBox::indicator:hover { border-color:$accent; }
QCheckBox::indicator:checked { background:$accent; border-color:$accent;
    image:url($check_icon); }
QCheckBox::indicator:disabled { background:$bg1; border-color:$border; }
QRadioButton::indicator { width:15px; height:15px; border-radius:8px;
    border:1px solid $border_hi; background:$bg2; }
QRadioButton::indicator:hover { border-color:$accent; }
QRadioButton::indicator:checked { background:$bg0; border:4px solid $accent; width:9px; height:9px; }
QRadioButton::indicator:disabled { background:$bg1; border-color:$border; }

QLabel#brand { color:$accent; font-size:15pt; font-weight:bold; padding:2px 8px 0 8px; }
QLabel#brandSub { color:$muted; font-size:8pt; padding:0 8px 6px 8px; }
QFrame#sideDivider { background:$border; max-height:1px; min-height:1px; border:none; }
QWidget#sidePanel { background:$bg1; border:1px solid $border; border-radius:10px; }
QListWidget#toolNavigation { background:transparent; border:none; outline:0; padding:2px 0; }
QListWidget#toolNavigation::item { padding:0 12px; border-radius:6px;
    border-left:3px solid transparent; color:$text; }
QListWidget#toolNavigation::item:hover:!selected { background:$bg3; color:$text; }
QListWidget#toolNavigation::item:selected { background:$sel_soft; color:$accent;
    font-weight:bold; border-left:3px solid $accent; }
QListWidget#toolNavigation::item:disabled { background:transparent; color:$muted;
    padding:0 8px; border-left:3px solid transparent; }

QFrame#findBar { background:$bg1; border:1px solid $accent_dim; border-radius:8px; }
QFrame#findBar QPushButton { padding:4px 10px; }
QLabel#findStatus { border:1px solid $border; border-radius:5px; padding:4px 8px; }
QLabel#findStatus[kind="ok"] { color:$ok; background:$ok_bg; border-color:$ok_dim; }
QLabel#findStatus[kind="warn"] { color:$warn; background:$warn_bg; border-color:$warn_dim; }
QLabel#findStatus[kind="info"] { color:$info; background:$info_bg; border-color:$info_dim; }
QLabel#hintBanner { color:$warn; background:$warn_bg; border:1px solid $warn_dim;
    border-radius:8px; padding:6px 10px; }
""")


def _ensure_check_icon() -> str:
    """用内置 QtGui 绘制 16x16 勾选图标，无需 QtSvg 或修改 PyInstaller 打包配置。"""
    target = Path(tempfile.gettempdir()) / "ctfusion_check_dark.png"
    if not target.is_file():
        img = QImage(16, 16, QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing, True)
        pen = QPen(QColor("#001a11"), 2.3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.drawPolyline([QPointF(3.2, 8.3), QPointF(6.6, 11.7), QPointF(12.8, 4.5)])
        painter.end()
        try:
            img.save(str(target), "PNG")
        except OSError:
            return ""
    return target.as_posix()


def build_qss() -> str:
    values = dict(TOKENS)
    values["mono"] = _MONO
    values["check_icon"] = _ensure_check_icon()
    return _QSS.safe_substitute(values)


def build_palette() -> QPalette:
    t = TOKENS
    p = QPalette()
    for group in (QPalette.Active, QPalette.Inactive):
        p.setColor(group, QPalette.Window, QColor(t["bg0"]))
        p.setColor(group, QPalette.WindowText, QColor(t["text"]))
        p.setColor(group, QPalette.Base, QColor(t["bg2"]))
        p.setColor(group, QPalette.AlternateBase, QColor(t["bg1"]))
        p.setColor(group, QPalette.Text, QColor(t["text"]))
        p.setColor(group, QPalette.Button, QColor(t["bg3"]))
        p.setColor(group, QPalette.ButtonText, QColor(t["text"]))
        p.setColor(group, QPalette.BrightText, QColor(t["accent_hi"]))
        p.setColor(group, QPalette.Highlight, QColor(t["sel"]))
        p.setColor(group, QPalette.HighlightedText, QColor("#ffffff"))
        p.setColor(group, QPalette.PlaceholderText, QColor(t["muted"]))
        p.setColor(group, QPalette.ToolTipBase, QColor(t["bg3"]))
        p.setColor(group, QPalette.ToolTipText, QColor(t["text"]))
        p.setColor(group, QPalette.Link, QColor(t["accent2"]))
        p.setColor(group, QPalette.LinkVisited, QColor(t["accent"]))
        # Fusion 用 Light/Midlight/Mid/Dark 绘制复选框、单选框和微调框立体描边
        p.setColor(group, QPalette.Light, QColor(t["border_hi"]))
        p.setColor(group, QPalette.Midlight, QColor("#384961"))
        p.setColor(group, QPalette.Mid, QColor(t["border_hi"]))
        p.setColor(group, QPalette.Dark, QColor(t["bg4"]))
        p.setColor(group, QPalette.Shadow, QColor("#05080c"))

    p.setColor(QPalette.Disabled, QPalette.Window, QColor(t["bg0"]))
    p.setColor(QPalette.Disabled, QPalette.Base, QColor(t["bg1"]))
    p.setColor(QPalette.Disabled, QPalette.Button, QColor(t["bg1"]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText, QPalette.PlaceholderText):
        p.setColor(QPalette.Disabled, role, QColor(t["muted_dim"]))
    return p


def theme_enabled() -> bool:
    return os.environ.get("CTFUSION_THEME", "").strip().lower() != "classic"


def apply_dark_titlebar(window: QWidget) -> None:
    """仅将指定顶层窗口的 Windows 原生标题栏设为暗色。

    注意：绝不能在浅色 Windows 系统上调用全局 `QStyleHints.setColorScheme(Dark)`，
    否则会向进程注入 Win32 `ForceDark`，导致「打开文件 / 另存为」系统原生文件对话框
    （ExplorerFrame.dll）出现黑底黑字、文件名完全看不见的底层兼容问题。
    """
    if sys.platform != "win32" or not theme_enabled():
        return
    if QApplication.platformName() == "offscreen":
        return
    try:
        hwnd = int(window.winId())
        value = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Windows 10 20H1+ / Windows 11)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
        )
    except Exception:
        pass


def apply_theme(app: QApplication) -> bool:
    """应用暗色主题；返回是否已启用。"""
    if not theme_enabled():
        return False
    app.setStyle("Fusion")
    app.setPalette(build_palette())
    families = set(QFontDatabase.families())
    for name in ("Microsoft YaHei UI", "Segoe UI"):
        if name in families:
            app.setFont(QFont(name, 9))
            break
    app.setStyleSheet(build_qss())
    return True
