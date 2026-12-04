"""CTFusion 全局暗色终端主题（深灰蓝底 + 青绿强调色 + 等宽输出区）。

设计要点：
- 所有颜色集中在 TOKENS，面板里需要手写状态色时从这里取，不再散落十六进制字面量；
- 以 Fusion 样式 + 暗色 QPalette 打底，再用一份 QSS 精修控件，避免遗漏的控件露出浅色；
- 注意：QSS 不对 QTableView 设置字体/内边距。Hex 查看器的自绘代理依赖表格自身字体
  与固定的文本边距来计算字节命中位置，样式表一旦介入会让高亮错位；
- 设置环境变量 CTFUSION_THEME=classic 可跳过主题，回到系统原生外观（排查问题用）。
"""

from __future__ import annotations

import os
from string import Template

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

TOKENS: dict[str, str] = {
    # 底色层级：窗口 < 面板 < 输入框 < 悬停 < 按下
    "bg0": "#0b0f14",
    "bg1": "#111722",
    "bg2": "#0e131b",
    "bg3": "#1a2230",
    "bg4": "#222c3d",
    "border": "#263040",
    "scroll": "#2c394d",
    # 文字
    "text": "#d6deeb",
    "muted": "#7d8aa0",
    "muted_dim": "#4d5a6e",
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
QToolTip { background:$bg3; color:$text; border:1px solid $accent_dim; padding:4px 6px; }

QMenuBar { background:$bg0; color:$text; border-bottom:1px solid $border; }
QMenuBar::item { background:transparent; padding:5px 11px; }
QMenuBar::item:selected { background:$bg3; color:$accent; }
QMenu { background:$bg1; border:1px solid $border; padding:4px; }
QMenu::item { padding:6px 24px 6px 18px; border-radius:4px; }
QMenu::item:selected { background:$sel; color:$accent; }
QMenu::item:disabled { color:$muted_dim; }
QMenu::separator { height:1px; background:$border; margin:4px 8px; }

QGroupBox { background:$bg1; border:1px solid $border; border-radius:8px;
            margin-top:8px; padding:14px 12px 10px 12px; }
QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left;
                   left:12px; top:0px; padding:0 5px;
                   color:$accent; font-weight:bold; }

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background:$bg2; border:1px solid $border; border-radius:6px; padding:5px 8px;
    selection-background-color:$sel; selection-color:$text; }
QLineEdit, QPlainTextEdit, QTextEdit { font-family:$mono; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus,
QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border:1px solid $accent; }
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled,
QSpinBox:disabled, QComboBox:disabled { color:$muted_dim; background:$bg1; }
QComboBox QAbstractItemView { background:$bg1; border:1px solid $border;
    selection-background-color:$sel; selection-color:$accent; outline:0; }

QPushButton, QToolButton { background:$bg3; color:$text; border:1px solid $border;
    border-radius:6px; padding:6px 14px; }
QToolButton { padding:3px 8px; }
QPushButton:hover, QToolButton:hover { background:$bg4; border-color:$accent_dim; color:$accent; }
QPushButton:pressed, QToolButton:pressed { background:$sel; }
QPushButton:disabled, QToolButton:disabled { color:$muted_dim; background:$bg1; border-color:$bg3; }
QToolButton:checked { background:$sel; color:$accent; border-color:$accent_dim; }
QPushButton[primary="true"] { background:$accent; color:#00130d; border:1px solid $accent;
    font-weight:bold; }
QPushButton[primary="true"]:hover { background:$accent_hi; border-color:$accent_hi; color:#00130d; }
QPushButton[primary="true"]:disabled { background:$accent_dim; border-color:$accent_dim; color:$muted; }
QPushButton[variant="ai"] { background:transparent; color:$accent2; border:1px solid $accent2; }
QPushButton[variant="ai"]:hover { background:$accent2_bg; color:$accent2; border-color:$accent2; }

QTabWidget::pane { border:1px solid $border; border-radius:6px; top:-1px; background:$bg1; }
QTabBar::tab { background:transparent; color:$muted; padding:7px 14px; border:none;
    border-bottom:2px solid transparent; margin-right:2px; }
QTabBar::tab:hover { color:$text; }
QTabBar::tab:selected { color:$accent; border-bottom:2px solid $accent; }

QTreeView, QTableView, QListView {
    background:$bg1; alternate-background-color:$bg2; border:1px solid $border;
    border-radius:6px; gridline-color:$border;
    selection-background-color:$sel; selection-color:$text; }
QTreeView::item { padding:3px 4px; }
QTreeView::item:hover { background:$bg3; }
QTreeView::item:selected { background:$sel; color:$text; }
QHeaderView::section { background:$bg3; color:$muted; border:none;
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

QLabel#brand { color:$accent; font-size:15pt; font-weight:bold; padding:2px 8px 0 8px; }
QLabel#brandSub { color:$muted; font-size:8pt; padding:0 8px 6px 8px; }
QFrame#sideDivider { background:$border; max-height:1px; min-height:1px; border:none; }
QWidget#sidePanel { background:$bg1; border:1px solid $border; border-radius:10px; }
QListWidget#toolNavigation { background:transparent; border:none; outline:0; padding:2px 0; }
QListWidget#toolNavigation::item { padding:0 12px; border-radius:6px;
    border-left:3px solid transparent; color:$text; }
QListWidget#toolNavigation::item:hover:!selected { background:$bg3; }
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

QMessageBox { background:$bg1; }
""")


def build_qss() -> str:
    values = dict(TOKENS)
    values["mono"] = _MONO
    return _QSS.safe_substitute(values)


def build_palette() -> QPalette:
    t = TOKENS
    p = QPalette()
    p.setColor(QPalette.Window, QColor(t["bg0"]))
    p.setColor(QPalette.WindowText, QColor(t["text"]))
    p.setColor(QPalette.Base, QColor(t["bg2"]))
    p.setColor(QPalette.AlternateBase, QColor(t["bg1"]))
    p.setColor(QPalette.Text, QColor(t["text"]))
    p.setColor(QPalette.Button, QColor(t["bg3"]))
    p.setColor(QPalette.ButtonText, QColor(t["text"]))
    p.setColor(QPalette.BrightText, QColor(t["accent_hi"]))
    p.setColor(QPalette.Highlight, QColor(t["sel"]))
    p.setColor(QPalette.HighlightedText, QColor(t["text"]))
    p.setColor(QPalette.PlaceholderText, QColor(t["muted_dim"]))
    p.setColor(QPalette.ToolTipBase, QColor(t["bg3"]))
    p.setColor(QPalette.ToolTipText, QColor(t["text"]))
    p.setColor(QPalette.Link, QColor(t["accent2"]))
    p.setColor(QPalette.LinkVisited, QColor(t["accent_dim"]))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(t["muted_dim"]))
    return p


def theme_enabled() -> bool:
    return os.environ.get("CTFUSION_THEME", "").strip().lower() != "classic"


def apply_theme(app: QApplication) -> bool:
    """应用暗色主题；返回是否已启用。"""
    if not theme_enabled():
        return False
    app.setStyle("Fusion")
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8+：让 Windows 原生标题栏也变暗
        try:
            hints.setColorScheme(Qt.ColorScheme.Dark)
        except Exception:
            pass
    app.setPalette(build_palette())
    families = set(QFontDatabase.families())
    for name in ("Microsoft YaHei UI", "Segoe UI"):
        if name in families:
            app.setFont(QFont(name, 9))
            break
    app.setStyleSheet(build_qss())
    return True
