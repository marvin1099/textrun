"""Fullscreen transparent overlay for region selection.

Displays a semi-transparent overlay over the entire screen.
User clicks to set first corner, drags, releases to set second corner.
Escape cancels.

Works on both X11 and Wayland by using WA_TranslucentBackground.

Usage:
    selector = RegionSelector()
    selector.region_selected.connect(my_callback)
    selector.start()
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QRect, QPoint, Signal
from PySide6.QtGui import QPainter, QPen, QColor, QFont
from PySide6.QtWidgets import QWidget, QApplication


class RegionSelector(QWidget):
    """Fullscreen overlay for selecting a screen region by clicking two points."""

    region_selected = Signal(QRect)
    cancelled = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        # WA_TranslucentBackground enables proper alpha compositing on Wayland
        # and X11. The window still receives mouse events (unlike X11 click-through
        # issues which don't apply on Wayland).
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, False)

        self.setMouseTracking(True)
        self._start = QPoint()
        self._end = QPoint()
        self._selecting = False
        self._rect = QRect()

    def start(self) -> None:
        """Cover the full screen and begin selection."""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.geometry()
        self.setGeometry(geo)
        self._start = QPoint()
        self._end = QPoint()
        self._selecting = False
        self._rect = QRect()
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.showFullScreen()
        self.raise_()
        self.activateWindow()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)

        # Semi-transparent dark overlay (~80% transparent = 20% opaque)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 51))

        if not self._rect.isNull():
            # Clear the selected area so the user sees through it
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(self._rect, Qt.GlobalColor.transparent)
            painter.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceOver
            )

            # Cyan border around selection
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
            # Instruction text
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
                # Convert to screen coordinates relative to this widget's geometry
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
