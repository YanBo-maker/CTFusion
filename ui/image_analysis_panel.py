"""图像扩展分析工具：图像合成、立体图和随机颜色映射。

注：原「数据提取」已与主面板「LSB 隐写」合并，避免双入口重复。
"""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core import imagetools
from ui import save_utils


def _scaled(image: QImage, label: QLabel) -> QPixmap:
    pixmap = QPixmap.fromImage(image)
    size = label.size()
    if size.width() > 16 and size.height() > 16:
        pixmap = pixmap.scaled(size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pixmap


class ImageAnalysisPanel(QWidget):
    """集中放置图像合成、立体图解析与随机调色板映射功能。"""

    def __init__(self) -> None:
        super().__init__()
        self._image: QImage | None = None
        self._result_image: QImage | None = None
        self._build_ui()
        self.set_image(None)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_combiner(), "图像合成")
        self.tabs.addTab(self._build_stereogram(), "立体图")
        self.tabs.addTab(self._build_color_map(), "颜色映射")
        layout.addWidget(self.tabs)

    # ---------------- 图像合成 ----------------
    def _build_combiner(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("运算:"))
        self.combine_op = QComboBox()
        for label, value in (
            ("异或 (XOR)", "xor"), ("相加", "add"), ("相减", "sub"),
            ("按位与", "and"), ("按位或", "or"), ("取小", "min"),
            ("取大", "max"), ("差分", "diff"),
        ):
            self.combine_op.addItem(label, value)
        bar.addWidget(self.combine_op)
        self.btn_choose_other = QPushButton("选择另一张图…")
        self.btn_choose_other.clicked.connect(self._on_combine)
        bar.addWidget(self.btn_choose_other)
        self.btn_save_combine = QPushButton("保存结果…")
        self.btn_save_combine.clicked.connect(self._on_save_result)
        self.btn_save_combine.setEnabled(False)
        bar.addWidget(self.btn_save_combine)
        bar.addStretch()
        layout.addLayout(bar)
        self.combine_preview = QLabel("异或 / 相加 / 相减 / 按位与 / 按位或 / 取小 / 取大 / 差分")
        self.combine_preview.setAlignment(Qt.AlignCenter)
        self.combine_preview.setStyleSheet("background:#0b0f14;color:#7d8aa0;border:1px solid #263040;")
        layout.addWidget(self.combine_preview, 1)
        return page

    def _other_image(self) -> QImage | None:
        path, _ = QFileDialog.getOpenFileName(
            self, "选择另一张图", "",
            "图片 (*.png *.jpg *.jpeg *.bmp *.gif *.webp *.tif *.tiff)")
        if not path:
            return None
        image = QImage(path)
        if image.isNull():
            QMessageBox.warning(self, "CTFusion", "无法解码该图片")
            return None
        return image

    def _on_combine(self) -> None:
        if self._image is None:
            return
        other = self._other_image()
        if other is None:
            return
        result = imagetools.combine(
            self._image, other, self.combine_op.currentData() or "xor")
        if result is None:
            QMessageBox.warning(self, "CTFusion", "两张图片尺寸必须相同")
            return
        self._set_result(result, self.combine_preview, self.btn_save_combine)

    # ---------------- 立体图 ----------------
    def _build_stereogram(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("最小偏移:"))
        self.min_offset = QSpinBox()
        self.min_offset.setRange(1, 500)
        self.min_offset.setValue(5)
        bar.addWidget(self.min_offset)
        bar.addWidget(QLabel("最大偏移:"))
        self.max_offset = QSpinBox()
        self.max_offset.setRange(2, 500)
        self.max_offset.setValue(60)
        bar.addWidget(self.max_offset)
        self.btn_stereo = QPushButton("解析立体图")
        self.btn_stereo.clicked.connect(self._on_stereogram)
        bar.addWidget(self.btn_stereo)
        self.btn_save_stereo = QPushButton("保存结果…")
        self.btn_save_stereo.clicked.connect(self._on_save_result)
        self.btn_save_stereo.setEnabled(False)
        bar.addWidget(self.btn_save_stereo)
        bar.addStretch()
        layout.addLayout(bar)
        self.stereo_preview = QLabel("自动立体图深度图")
        self.stereo_preview.setAlignment(Qt.AlignCenter)
        self.stereo_preview.setStyleSheet("background:#0b0f14;color:#7d8aa0;border:1px solid #263040;")
        layout.addWidget(self.stereo_preview, 1)
        return page

    def _on_stereogram(self) -> None:
        if self._image is None:
            return
        result = imagetools.stereogram(
            self._image, self.min_offset.value(), self.max_offset.value())
        if result is None:
            QMessageBox.warning(self, "CTFusion", "图片尺寸过小,无法计算")
            return
        self._set_result(result, self.stereo_preview, self.btn_save_stereo)

    # ---------------- 随机颜色映射 ----------------
    def _build_color_map(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("随机种子:"))
        self.seed_spin = QSpinBox()
        self.seed_spin.setRange(0, 2 ** 31 - 1)
        bar.addWidget(self.seed_spin)
        self.btn_color_map = QPushButton("生成随机颜色映射")
        self.btn_color_map.clicked.connect(self._on_color_map)
        bar.addWidget(self.btn_color_map)
        self.btn_save_map = QPushButton("保存结果…")
        self.btn_save_map.clicked.connect(self._on_save_result)
        self.btn_save_map.setEnabled(False)
        bar.addWidget(self.btn_save_map)
        bar.addStretch()
        layout.addLayout(bar)
        self.map_preview = QLabel("同色像素映射为同一随机色,用于打乱调色板看轮廓")
        self.map_preview.setAlignment(Qt.AlignCenter)
        self.map_preview.setStyleSheet("background:#0b0f14;color:#7d8aa0;border:1px solid #263040;")
        layout.addWidget(self.map_preview, 1)
        return page

    def _on_color_map(self) -> None:
        if self._image is None:
            return
        self._set_result(
            imagetools.random_color_map(self._image, self.seed_spin.value()),
            self.map_preview, self.btn_save_map)

    # ---------------- 公共 ----------------
    def _set_result(self, image: QImage, label: QLabel,
                    button: QPushButton) -> None:
        self._result_image = image
        label.setPixmap(_scaled(image, label))
        button.setEnabled(True)

    def _on_save_result(self) -> None:
        if self._result_image is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "保存图像分析结果", "image_analysis.png", "PNG (*.png)")
        if not path:
            return
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if not self._result_image.save(buffer, "PNG"):
            QMessageBox.warning(self, "CTFusion", "保存失败")
            return
        if not save_utils.write_bytes(self, bytes(buffer.data()), path, "image"):
            return
        QMessageBox.information(self, "CTFusion", f"已保存:\n{path}")

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        self._result_image = None
        for button in (self.btn_choose_other, self.btn_stereo, self.btn_color_map):
            button.setEnabled(image is not None)
        for button in (self.btn_save_combine, self.btn_save_stereo, self.btn_save_map):
            button.setEnabled(False)
        if image is None:
            return
        self.combine_preview.setPixmap(QPixmap())
        self.combine_preview.setText("异或 / 相加 / 相减 / 按位与 / 按位或 / 取小 / 取大 / 差分")
        self.stereo_preview.setPixmap(QPixmap())
        self.stereo_preview.setText("自动立体图深度图")
        self.map_preview.setPixmap(QPixmap())
        self.map_preview.setText("同色像素映射为同一随机色,用于打乱调色板看轮廓")
