"""Region selection via fullscreen screenshot display.

Takes a screenshot of one monitor, displays it fullscreen on that monitor,
and lets the user draw a rectangle. The emitted QRect is in global logical
coordinates so it works across multi-monitor setups.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

logger = logging.getLogger(__name__)


def _screen_crop_rect(
    virtual_geo: tuple[int, int, int, int],
    screen_geo: tuple[int, int, int, int],
    img_size: tuple[int, int],
) -> tuple[int, int, int, int]:
    """Map a monitor's logical geometry into full-desktop image pixels.

    Args:
        virtual_geo: Virtual desktop logical rect (x, y, w, h).
        screen_geo: Target monitor logical rect (x, y, w, h).
        img_size: Full desktop screenshot size in real pixels (w, h).

    Returns:
        Crop rect in image pixels (x, y, w, h), clamped to the image.
    """
    vx, vy, vw, vh = virtual_geo
    mx, my, mw, mh = screen_geo
    iw, ih = img_size
    s = iw / max(1, vw)
    x = round((mx - vx) * s)
    y = round((my - vy) * s)
    w = min(round(mw * s), iw - x)
    h = min(round(mh * s), ih - y)
    return max(0, x), max(0, y), max(0, w), max(0, h)


def _qimage_from_pil(img) -> QImage:
    data = img.tobytes("raw", "RGB")
    return QImage(
        data, img.width, img.height, 3 * img.width, QImage.Format.Format_RGB888
    )


def _global_rect(local_rect: QRect, screen_geometry: QRect) -> QRect:
    """Translate a monitor-local selection into global logical coordinates."""
    local_rect = local_rect.normalized()
    return QRect(
        local_rect.x() + screen_geometry.x(),
        local_rect.y() + screen_geometry.y(),
        local_rect.width(),
        local_rect.height(),
    )


def _crop_pil_to_screen(img, screen):
    """Crop a PIL image of the virtual desktop down to one monitor.

    Uses live monitor data (mixed-DPI aware) when available; falls back
    to a uniform aggregate scale otherwise.
    """
    sgeo = screen.geometry()
    try:
        from textrun.monitors import find_tile_for_screen, get_monitors

        mons = get_monitors()
        if mons:
            tile = find_tile_for_screen(
                mons,
                name=screen.name(),
                logical_geo=(sgeo.x(), sgeo.y(), sgeo.width(), sgeo.height()),
            )
            if tile:
                x, y, w, h = tile
                return img.crop((x, y, x + w, y + h))
    except Exception as exc:
        logger.debug("Live monitor lookup failed: %s", exc)

    from PySide6.QtWidgets import QApplication

    primary = QApplication.primaryScreen()
    if primary is None:
        return img
    vgeo = primary.virtualGeometry()
    x, y, w, h = _screen_crop_rect(
        (vgeo.x(), vgeo.y(), vgeo.width(), vgeo.height()),
        (sgeo.x(), sgeo.y(), sgeo.width(), sgeo.height()),
        (img.width, img.height),
    )
    if (x, y, w, h) == (0, 0, 0, 0) or w <= 1 or h <= 1:
        logger.warning("Monitor crop rect is empty; using full screenshot")
        return img
    return img.crop((x, y, x + w, y + h))


def _take_screenshot(screen) -> QPixmap | None:
    """Take a screenshot of one monitor's real pixels.

    Full-desktop sources (pyscreenshot, grim) are cropped to the target
    monitor; Qt's own grab already returns per-monitor pixels.
    """
    # Try pyscreenshot first (works on X11 and KDE Wayland via portal)
    try:
        import pyscreenshot as ImageGrab

        img = ImageGrab.grab()
        qimg = _qimage_from_pil(_crop_pil_to_screen(img, screen))
        if not qimg.isNull():
            return QPixmap.fromImage(qimg)
    except Exception as exc:
        logger.debug("pyscreenshot selector capture failed: %s", exc)

    # Try grim (Wayland wlroots)
    if shutil.which("grim"):
        try:
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
                tmp = f.name
            try:
                result = subprocess.run(["grim", tmp], capture_output=True, timeout=5)
                if result.returncode == 0:
                    from PIL import Image

                    with Image.open(tmp) as img:
                        cropped = _crop_pil_to_screen(img, screen).convert("RGB")
                    pixmap = QPixmap.fromImage(_qimage_from_pil(cropped))
                    if not pixmap.isNull():
                        return pixmap
            finally:
                Path(tmp).unlink(missing_ok=True)
        except Exception:
            logger.debug("grim selector capture failed", exc_info=True)

    # Fall back to Qt screen grab (already monitor-sized)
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
    """Fullscreen screenshot-based region selector for one monitor.

    Targets the monitor under the mouse cursor (the one the user clicked
    from), shows that monitor's screenshot fullscreen on it, and emits
    global logical coordinates.
    """

    region_selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None, screen=None):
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
        self._screen = screen

    def _target_screen(self):
        """Monitor to select on: explicit, else monitor under cursor."""
        if self._screen is not None:
            return self._screen
        app = QApplication.instance()
        if app is not None:
            at_cursor = app.screenAt(QCursor.pos())
            if at_cursor is not None:
                return at_cursor
        return QApplication.primaryScreen()

    def start(self) -> None:
        screen = self._target_screen()
        if screen is None:
            return
        geo = screen.geometry()
        self.setGeometry(geo)
        self._start = None
        self._end = None
        self._selecting = False
        self._rect = QRect()

        self._screenshot = _take_screenshot(screen)

        # Screenshot is already this monitor's pixels; scale 1:1 into the
        # widget so widget-local coords == monitor-relative logical coords.
        if self._screenshot is not None and not self._screenshot.isNull():
            self._screenshot = self._screenshot.scaled(
                geo.size(),
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )

        logger.info(
            "Region selector on %s (%dx%d)",
            screen.name(),
            geo.width(),
            geo.height(),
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
            self._start = event.position().toPoint()
            self._end = self._start
            self._selecting = True
            self._rect = QRect(self._start, self._end)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        if self._selecting and event.buttons() & Qt.MouseButton.LeftButton:
            self._end = event.position().toPoint()
            self._rect = QRect(self._start, self._end).normalized()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._selecting:
            self._selecting = False
            self._end = event.position().toPoint()
            self._rect = QRect(self._start, self._end).normalized()

            if self._rect.width() > 5 and self._rect.height() > 5:
                result = _global_rect(self._rect, self.geometry())
                self.hide()
                self.region_selected.emit(result)
            else:
                self._rect = QRect()
                self.update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.cancelled.emit()
