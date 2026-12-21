"""Optional read-along transcript window."""

from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from textrun.reader import ReaderSession


class ReaderWindow(QMainWindow):
    """Movable transcript window that highlights the current readback line."""

    def __init__(
        self, session: ReaderSession | None = None, parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.setWindowTitle("textrun - Reader")
        self.resize(720, 520)
        self._session = session
        self._last_text = ""
        self._last_line: int | None = None

        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.addWidget(
            QLabel("Move this window to another screen to follow the transcript.")
        )
        self.follow = QCheckBox("Follow the current line")
        self.follow.setChecked(True)
        layout.addWidget(self.follow)
        self.transcript = QPlainTextEdit()
        self.transcript.setReadOnly(True)
        self.transcript.setPlaceholderText("Start a capture to show its transcript.")
        layout.addWidget(self.transcript, 1)
        self.status = QLabel("No active reader session")
        layout.addWidget(self.status)
        self.setCentralWidget(central)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh)
        self._timer.start(150)
        self.refresh()

    def set_session(self, session: ReaderSession | None) -> None:
        self._session = session
        self._last_text = ""
        self._last_line = None
        self.refresh()

    def refresh(self) -> None:
        if self._session is None:
            self.status.setText("No active reader session")
            return

        snapshot = self._session.snapshot()
        text_changed = snapshot.text != self._last_text
        if text_changed:
            self.transcript.setPlainText(snapshot.text)
            self._last_text = snapshot.text
        if text_changed or snapshot.current_line != self._last_line:
            self._highlight_line(snapshot.current_line)
            self._last_line = snapshot.current_line
        if snapshot.current_line is None:
            location = f"0 / {snapshot.total_lines} lines"
        else:
            location = f"Line {snapshot.current_line} / {snapshot.total_lines}"
        error = f" — {snapshot.last_error}" if snapshot.last_error else ""
        self.status.setText(f"{snapshot.status} · {location}{error}")

    def _highlight_line(self, line_number: int | None) -> None:
        if line_number is None:
            self.transcript.setExtraSelections([])
            return

        cursor = self.transcript.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        for _ in range(max(0, line_number - 1)):
            if not cursor.movePosition(QTextCursor.MoveOperation.NextBlock):
                break
        cursor.select(QTextCursor.SelectionType.LineUnderCursor)

        selection = QTextEdit.ExtraSelection()
        selection.cursor = cursor
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(255, 227, 119, 130))
        selection.format = fmt
        self.transcript.setExtraSelections([selection])
        if self.follow.isChecked():
            self.transcript.setTextCursor(cursor)
            self.transcript.centerCursor()
