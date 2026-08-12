"""Region selection via fullscreen screenshot display.

Takes a screenshot, displays it fullscreen, and lets the user draw a rectangle.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)


def _take_screenshot() -> QPixmap | None:
    """Take a screenshot using available tools. Returns QPixmap or None."""
    screen = QApplication.primaryScreen()
    if screen is None:
        return None

    # Try pyscreenshot first
    try:
        import pyscreenshot as ImageGrab

        img = ImageGrab.grab()
        data = img.tobytes("raw", "RGB")
        qimg = QImage(
            data, img.width, img.height, 3 * img.width, QImage.Format.Format_RGB888
        )
        return QPixmap.fromImage(qimg)
    except ImportError:
        pass

    # Try grim (Wayland wlroots)
    if shutil.which("grim"):
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                tmp = f.name
            result = subprocess.run(["grim", tmp], capture_output=True, timeout=5)
            if result.returncode == 0:
                pixmap = QPixmap(tmp)
                Path(tmp).unlink(missing_ok=True)
                if not pixmap.isNull():
                    return pixmap
        except Exception:
            pass

    # Fall back to Qt screen grab
    pixmap = screen.grabWindow(0)
    if not pixmap.isNull():
        return pixmap
    return None


def select_region(config_region: dict | None = None) -> QRect | None:
    """Select a region from config dict, or return None to use the screenshot overlay.

    Args:
        config_region: Region dict from profile config with x, y, width, height.

    Returns:
        QRect with the selected region, or None to launch the screenshot selector.
    """
    if config_region:
        return QRect(
            config_region["x"],
            config_region["y"],
            config_region["width"],
            config_region["height"],
        )
    return None


class QtRegionSelector(QWidget):
    """Fullscreen screenshot-based region selector.

    Takes a screenshot, displays it fullscreen with a dark overlay,
    and lets the user draw a rectangle to pick the region.
    """

    region_selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.setMouseTracking(True)
        self._start = None
        self._end = None
        self._selecting = False
        self._rect = QRect()
        self._screenshot: QPixmap | None = None
        self._scale = 1.0

    def start(self) -> None:
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.geometry()
        self.setGeometry(geo)
        self._start = None
        self._end = None
        self._selecting = False
        self._rect = QRect()

        self._screenshot = _take_screenshot()

        # Scale screenshot to fit widget (handles HiDPI scaling)
        if self._screenshot is not None and not self._screenshot.isNull():
            native_size = self._screenshot.size()
            target_size = geo.size()
            self._scale = min(
                target_size.width() / native_size.width(),
                target_size.height() / native_size.height(),
            )
            self._screenshot = self._screenshot.scaled(
                target_size,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        self.setCursor(Qt.CursorShape.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)

        if self._screenshot is not None and not self._screenshot.isNull():
            painter.drawPixmap(
                0,
                0,
                self._screenshot.width(),
                self._screenshot.height(),
                self._screenshot,
            )

        # Dark overlay
        painter.fillRect(self.rect(), QColor(0, 0, 0, 80))

        if not self._rect.isNull():
            # Clear overlay in selected area so screenshot shows through
            if self._screenshot is not None and not self._screenshot.isNull():
                painter.setClipRect(self._rect)
                painter.drawPixmap(
                    0,
                    0,
                    self._screenshot.width(),
                    self._screenshot.height(),
                    self._screenshot,
                )
                painter.setClipping(False)
            else:
                painter.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_Clear
                )
                painter.fillRect(self._rect, Qt.GlobalColor.transparent)
                painter.setCompositionMode(
                    QPainter.CompositionMode.CompositionMode_SourceOver
                )

            # Cyan border
            painter.setPen(QPen(QColor(0, 200, 255), 2, Qt.PenStyle.SolidLine))
            painter.drawRect(self._rect)

            # Dimension label
            font = QFont("monospace", 11)
            painter.setFont(font)
            painter.setPen(QColor(255, 255, 255))
            label = f"{self._rect.width()}x{self._rect.height()}"
            text_x = self._rect.left() + 4
            text_y = self._rect.top() - 6
            if text_y < 10:
                text_y = self._rect.bottom() + 16
            painter.drawText(text_x, text_y, label)

        elif not self._selecting:
            painter.setPen(QColor(255, 255, 255, 180))
            font = QFont("sans-serif", 14)
            painter.setFont(font)
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Click and drag to select region\nEscape to cancel",
            )

        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().toPoint()
            self._end = self._start
            self._selecting = True
            self._rect = QRect(self._start, self._end)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._selecting and event.buttons() & Qt.MouseButton.LeftButton:
            self._end = event.globalPosition().toPoint()
            self._rect = QRect(self._start, self._end).normalized()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            self._end = event.globalPosition().toPoint()
            self._rect = QRect(self._start, self._end).normalized()

            if self._rect.width() > 5 and self._rect.height() > 5:
                screen_x = self._rect.x() + self.geometry().x()
                screen_y = self._rect.y() + self.geometry().y()
                result = QRect(
                    screen_x, screen_y, self._rect.width(), self._rect.height()
                )
                self.hide()
                self.region_selected.emit(result)
            else:
                self._rect = QRect()
                self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.cancelled.emit()
