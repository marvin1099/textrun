"""Editable global shortcut bindings and their defaults."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


@dataclass(frozen=True)
class ShortcutAction:
    """One user-configurable global action."""

    shortcut_id: str
    config_key: str
    label: str
    description: str
    default: str


SHORTCUT_ACTIONS = (
    ShortcutAction(
        "start-capture",
        "capture_shortcut",
        "Start capture",
        "Start textrun text capture",
        "CTRL+ALT+X",
    ),
    ShortcutAction(
        "stop-capture",
        "capture_shortcut_stop",
        "Stop capture and finish readback",
        "Stop capture and finish readback",
        "CTRL+ALT+Z",
    ),
    ShortcutAction(
        "stop-reading",
        "capture_shortcut_stop_reading",
        "Stop reading",
        "Stop current and queued readback",
        "CTRL+ALT+V",
    ),
    ShortcutAction(
        "pause-resume",
        "capture_shortcut_pause_reading",
        "Pause / resume reading",
        "Pause or resume readback",
        "CTRL+ALT+P",
    ),
    ShortcutAction(
        "skip-line",
        "capture_shortcut_skip_line",
        "Skip current line",
        "Skip the current readback line",
        "CTRL+ALT+C",
    ),
    ShortcutAction(
        "stop-all",
        "capture_shortcut_stop_all",
        "Stop all",
        "Stop capture and readback",
        "CTRL+ALT+SHIFT+X",
    ),
    ShortcutAction(
        "previous-line",
        "capture_shortcut_previous_line",
        "Previous line",
        "Read the previous line",
        "CTRL+ALT+LEFT",
    ),
    ShortcutAction(
        "next-line",
        "capture_shortcut_next_line",
        "Next line",
        "Read the next line",
        "CTRL+ALT+RIGHT",
    ),
    ShortcutAction(
        "previous-five-line",
        "capture_shortcut_previous_five_line",
        "Previous 5-line boundary",
        "Jump to the previous 5-line boundary",
        "CTRL+ALT+SHIFT+LEFT",
    ),
    ShortcutAction(
        "next-five-line",
        "capture_shortcut_next_five_line",
        "Next 5-line boundary",
        "Jump to the next 5-line boundary",
        "CTRL+ALT+SHIFT+RIGHT",
    ),
)


class ShortcutSettingsDialog(QDialog):
    """Let users assign or clear a global shortcut for each reader action."""

    def __init__(
        self,
        values: dict[str, str] | None = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        values = values or {}
        self.setWindowTitle("Global Shortcuts")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        hint = QLabel(
            "Choose a shortcut for each action. Clear a field to disable that "
            "shortcut. On Wayland, the compositor may ask you to confirm bindings."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        self._edits: dict[str, QKeySequenceEdit] = {}
        for action in SHORTCUT_ACTIONS:
            row = QWidget(self)
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)

            edit = QKeySequenceEdit(row)
            edit.setMaximumSequenceLength(1)
            edit.setObjectName(action.config_key)
            edit.setAccessibleName(action.label)
            edit.setToolTip(action.description)
            sequence = values.get(action.config_key, action.default)
            edit.setKeySequence(
                QKeySequence.fromString(
                    sequence, QKeySequence.SequenceFormat.PortableText
                )
            )
            clear_button = QPushButton("Clear", row)
            clear_button.setObjectName(f"{action.config_key}_clear")
            clear_button.clicked.connect(edit.clear)
            row_layout.addWidget(edit, 1)
            row_layout.addWidget(clear_button)
            form.addRow(action.label, row)
            self._edits[action.config_key] = edit
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def shortcut_values(self) -> dict[str, str]:
        """Return all bindings in the portable config spelling."""
        return {
            key: edit.keySequence()
            .toString(QKeySequence.SequenceFormat.PortableText)
            .upper()
            for key, edit in self._edits.items()
        }
