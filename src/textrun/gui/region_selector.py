"""Region selection with Wayland-aware fallback.

On X11: uses Qt transparent overlay.
On Wayland: uses slurp (Wayland-native, avoids compositor blur).
Fallback: screenshots the screen, shows it fullscreen with overlay for selection.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt, QRect, Signal
from PySide6.QtGui import QFont, QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)


def is_wayland() -> bool:
    """Detect if running on Wayland."""
    return os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"


def select_region_slurp() -> QRect | None:
    """Use slurp to select a region on Wayland. Returns QRect or None."""
    if shutil.which("slurp") is None:
        return None
    try:
        result = subprocess.run(
            ["slurp", "-f", "%x %y %w %h"],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        parts = result.stdout.strip().split()
        if len(parts) != 4:
            return None
        x, y, w, h = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
        return QRect(x, y, w, h)
    except (subprocess.TimeoutExpired, ValueError, FileNotFoundError) as exc:
        logger.warning("slurp failed: %s", exc)
        return None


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
    """Select a region: use config if set, then slurp on Wayland.

    Args:
        config_region: Region dict from profile config with x, y, width, height.

    Returns:
        QRect with the selected region, or None to use Qt overlay.
    """
    if config_region:
        return QRect(
            config_region["x"],
            config_region["y"],
            config_region["width"],
            config_region["height"],
        )

    if is_wayland():
        rect = select_region_slurp()
        if rect is not None:
            return rect
        logger.info("slurp not available, falling back to screenshot overlay")

    return None


class QtRegionSelector(QWidget):
    """Fullscreen overlay for selecting a screen region.

    Screenshots the screen first, then displays it fullscreen with a
    semi-transparent overlay. This avoids compositor blur issues on Wayland
    while still providing visual context for selection.
    """

    region_selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

        self.setMouseTracking(True)
        self._start = None
        self._end = None
        self._selecting = False
        self._rect = QRect()
        self._screenshot: QPixmap | None = None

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

        # Screenshot the screen for background context
        self._screenshot = _take_screenshot()

        self.setCursor(Qt.CursorShape.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)

        if self._screenshot is not None and not self._screenshot.isNull():
            # Draw screenshot as background
            painter.drawPixmap(
                0,
                0,
                self._screenshot.width(),
                self._screenshot.height(),
                self._screenshot,
            )

        # Semi-transparent dark overlay (~80% transparent)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 51))

        if not self._rect.isNull():
            # Show screenshot clearly in selected area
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
