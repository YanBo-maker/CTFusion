"""暗色终端主题构建与开关测试。"""

from __future__ import annotations

import os
import re
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from PySide6.QtWidgets import QApplication

    from ui import theme
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]
    theme = None  # type: ignore[assignment]


@unittest.skipUnless(QApplication is not None, "需要安装 PySide6")
class ThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_qss_has_no_unsubstituted_tokens(self) -> None:
        qss = theme.build_qss()
        leftovers = re.findall(r"\$[A-Za-z0-9_]+", qss)
        self.assertEqual(leftovers, [])
        self.assertIn(theme.TOKENS["accent"], qss)
        # 确保全局及输入/菜单/表格控件显式锁定前景色,防止浅色系统下出现黑底黑字
        self.assertIn(f"QWidget {{ color:{theme.TOKENS['text']}; }}", qss)
        self.assertIn("QMenu {", qss)
        self.assertIn("QCheckBox::indicator:checked", qss)

    def test_classic_env_disables_theme(self) -> None:
        with patch.dict(os.environ, {"CTFUSION_THEME": "classic"}):
            self.assertFalse(theme.theme_enabled())
            self.assertFalse(theme.apply_theme(self.app))

    def test_apply_dark_theme(self) -> None:
        with patch.dict(os.environ, {"CTFUSION_THEME": "dark"}):
            self.assertTrue(theme.apply_theme(self.app))
            self.assertIn("QWidget#sidePanel", self.app.styleSheet())


if __name__ == "__main__":
    unittest.main()
