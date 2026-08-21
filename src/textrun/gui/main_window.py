"""Main GUI window for textrun.

Features:
- Profile management (add, delete, select)
- Backend chain reordering (drag-drop)
- Region selection via overlay
- Copy start command to clipboard
- Settings overrides per profile
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt, Signal
from PySide6.QtGui import QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from textrun.config import (
    CONFIG_FILENAME,
    Config,
    _trim_empty,
    detect_profile,
    get_config_dir,
    load_config,
    trim_profile,
)
from textrun.gui.region_selector import QtRegionSelector, select_region

logger = logging.getLogger(__name__)


class BackendOrderWidget(QWidget):
    """Widget for reordering backends in a chain via drag-drop list."""

    def __init__(self, section_name: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.section_name = section_name
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)

        label = QLabel(f"{section_name} backend order:")
        label.setStyleSheet("font-weight: bold;")
        self.layout.addWidget(label)

        self.list_widget = QListWidget()
        self.list_widget.setDragDropMode(self.list_widget.DragDropMode.InternalMove)
        self.list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list_widget.setMovement(QListWidget.Movement.Snap)
        self.list_widget.setSelectionMode(
            self.list_widget.SelectionMode.SingleSelection
        )
        self._max_list_height = 120
        self.layout.addWidget(self.list_widget)

        hint = QLabel("Drag to reorder. First = primary, last = fallback.")
        hint.setStyleSheet("color: #888; font-size: 11px;")
        self.layout.addWidget(hint)

    def _update_list_height(self) -> None:
        """Fit the list to its item count, capped at the previous max."""
        lw = self.list_widget
        row_h = lw.sizeHintForRow(0)
        if row_h < 0:  # not laid out yet
            row_h = lw.fontMetrics().height() + 8
        count = max(lw.count(), 1)
        height = min(count * row_h + 2 * lw.frameWidth() + 4, self._max_list_height)
        lw.setFixedHeight(height)

    def set_backends(self, chain: list[str]) -> None:
        self.list_widget.clear()
        for name in chain:
            self.list_widget.addItem(name)
        self._update_list_height()

    def get_backends(self) -> list[str]:
        return [
            self.list_widget.item(i).text() for i in range(self.list_widget.count())
        ]


class MainWindow(QMainWindow):
    """Main textrun GUI window."""

    capture_finished = Signal(bool)

    def __init__(self, config: Config | None = None):
        super().__init__()
        self.config = config or load_config()
        self._region: tuple[int, int, int, int] | None = None
        self._selector: QtRegionSelector | None = None
        self._backend_widgets: dict[str, BackendOrderWidget] = {}
        self._shortcut_bridge = None
        self._capture_running = False
        self._pipeline = None

        self.setWindowTitle("textrun - Text Reader Config")
        self.setMinimumSize(600, 700)

        # Load region from active profile config if set
        region = self.config.get("region")
        if region:
            self._region = (
                int(region["x"]),
                int(region["y"]),
                int(region["width"]),
                int(region["height"]),
            )

        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)

        main_layout.addWidget(self._build_profile_row())
        main_layout.addWidget(self._build_region_row())
        main_layout.addWidget(self._build_settings_row())
        main_layout.addWidget(self._build_backend_area())
        main_layout.addLayout(self._build_bottom_buttons())

        self.capture_finished.connect(self._on_capture_finished)

        # Restore the profile selected in the last GUI session (kept in
        # the [global] section of config.toml)
        last = self.config._data.get("global", {}).get("last_profile")
        if last and self.profile_combo.findText(last) >= 0:
            self.profile_combo.setCurrentText(last)

        # Global shortcuts to start/stop capturing (portal / pynput)
        trigger = self.config.get("capture_shortcut", "")
        stop_trigger = self.config.get("capture_shortcut_stop", "")
        if trigger or stop_trigger:
            self._setup_global_shortcut(trigger, stop_trigger)

    def _build_profile_row(self) -> QGroupBox:
        group = QGroupBox("Profile")
        layout = QHBoxLayout(group)

        self.profile_combo = QComboBox()
        self._populate_profiles()
        self.profile_combo.currentTextChanged.connect(self._on_profile_changed)
        layout.addWidget(self.profile_combo, 1)

        btn_add = QPushButton("+ New")
        btn_add.setFixedWidth(70)
        btn_add.clicked.connect(self._add_profile)
        layout.addWidget(btn_add)

        btn_delete = QPushButton("Delete")
        btn_delete.setFixedWidth(70)
        btn_delete.clicked.connect(self._delete_profile)
        layout.addWidget(btn_delete)
        return group

    def _build_region_row(self) -> QGroupBox:
        group = QGroupBox("Region")
        layout = QHBoxLayout(group)

        self.region_label = QLabel("No region set (full screen)")
        layout.addWidget(self.region_label, 1)
        self._update_region_label()

        btn_select = QPushButton("Select Region...")
        btn_select.clicked.connect(self._select_region)
        layout.addWidget(btn_select)

        btn_clear = QPushButton("Clear")
        btn_clear.setFixedWidth(60)
        btn_clear.clicked.connect(self._clear_region)
        layout.addWidget(btn_clear)
        return group

    def _build_settings_row(self) -> QGroupBox:
        group = QGroupBox("Settings Override")
        layout = QHBoxLayout(group)

        layout.addWidget(QLabel("Scroll amount:"))
        self.scroll_spin = QSpinBox()
        self.scroll_spin.setRange(1, 50)
        self.scroll_spin.setValue(self.config.get("scroll_amount", 3))
        layout.addWidget(self.scroll_spin)

        layout.addWidget(QLabel("Scroll delay (s):"))
        self.delay_spin = QDoubleSpinBox()
        self.delay_spin.setRange(0.0, 30.0)
        self.delay_spin.setDecimals(1)
        self.delay_spin.setSingleStep(0.1)
        self.delay_spin.setSuffix("s")
        self.delay_spin.setValue(float(self.config.get("scroll_delay", 1.0)))
        layout.addWidget(self.delay_spin)

        layout.addWidget(QLabel("Max scrolls:"))
        self.max_spin = QSpinBox()
        self.max_spin.setRange(1, 500)
        self.max_spin.setValue(self.config.get("max_scroll_attempts", 50))
        layout.addWidget(self.max_spin)
        return group

    def _build_backend_area(self) -> QScrollArea:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)

        for section in ["screenshot", "scroll", "ocr", "tts", "audio"]:
            widget = BackendOrderWidget(section)
            chain = self.config.get_chain(section)
            widget.set_backends(chain)
            self._backend_widgets[section] = widget
            layout.addWidget(widget)

        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setWidget(container)
        scroll_area.setFixedHeight(280)
        return scroll_area

    def _build_bottom_buttons(self) -> QHBoxLayout:
        layout = QHBoxLayout()

        btn_capture = QPushButton("Start Capture")
        btn_capture.clicked.connect(self._start_capture)
        layout.addWidget(btn_capture)

        btn_stop = QPushButton("Stop Capture")
        btn_stop.clicked.connect(self._stop_capture)
        layout.addWidget(btn_stop)

        btn_copy = QPushButton("Copy Start Command")
        btn_copy.clicked.connect(self._copy_command)
        layout.addWidget(btn_copy)

        layout.addStretch()

        btn_apply = QPushButton("Save Config")
        btn_apply.clicked.connect(self._save_config)
        layout.addWidget(btn_apply)

        btn_close = QPushButton("Close")
        btn_close.clicked.connect(self.close)
        layout.addWidget(btn_close)
        return layout

    def _populate_profiles(self) -> None:
        self.profile_combo.clear()
        profiles = self.config.list_profiles()
        for p in profiles:
            self.profile_combo.addItem(p)
        # Auto-select detected profile if available
        detected = detect_profile()
        idx = profiles.index(detected) if detected in profiles else 0
        self.profile_combo.setCurrentIndex(idx)

    def _on_profile_changed(self, name: str) -> None:
        self.config._data.setdefault("global", {})["last_profile"] = name
        # Reload config for this profile from in-memory data
        self.config = Config(self.config._data, profile=name)
        try:
            self._write_config_file()
        except Exception as exc:  # best-effort: remembering is not critical
            logger.debug("Could not persist last profile: %s", exc)
        self.scroll_spin.setValue(self.config.get("scroll_amount", 3))
        self.delay_spin.setValue(float(self.config.get("scroll_delay", 1.0)))
        self.max_spin.setValue(self.config.get("max_scroll_attempts", 50))
        for section, widget in self._backend_widgets.items():
            chain = self.config.get_chain(section)
            widget.set_backends(chain)
        # Reload region for this profile
        region = self.config.get("region")
        if region:
            self._region = (
                int(region["x"]),
                int(region["y"]),
                int(region["width"]),
                int(region["height"]),
            )
        else:
            self._region = None
        self._update_region_label()

    def _select_region(self) -> None:
        rect = select_region()
        if rect is not None:
            self._on_region_selected(rect)
            return
        self._selector = QtRegionSelector()
        self._selector.region_selected.connect(self._on_region_selected)
        self._selector.cancelled.connect(self._on_region_cancelled)
        self.hide()
        self._selector.start()

    def _on_region_selected(self, rect) -> None:
        self._region = (rect.x(), rect.y(), rect.width(), rect.height())
        self._update_region_label()
        self.show()
        self.raise_()
        self.activateWindow()

    def _update_region_label(self) -> None:
        if self._region:
            x, y, w, h = self._region
            self.region_label.setText(f"Region: x={x} y={y} w={w} h={h}")
        else:
            self.region_label.setText("No region set (full screen)")

    def _on_region_cancelled(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def _clear_region(self) -> None:
        self._region = None
        self._update_region_label()

    def _add_profile(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "New Profile", "Profile name:")
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.config.list_profiles():
            QMessageBox.warning(self, "Error", f"Profile '{name}' already exists")
            return
        parent = self.profile_combo.currentText() or "global"
        self.config._data.setdefault("profiles", {})[name] = {"inherits": parent}
        self.profile_combo.addItem(name)
        self.profile_combo.setCurrentText(name)
        self._save_config()

    def _delete_profile(self) -> None:
        name = self.profile_combo.currentText()
        if name == "global":
            QMessageBox.warning(self, "Error", "Cannot delete the global profile")
            return
        confirm = QMessageBox.question(
            self,
            "Delete Profile",
            f"Delete profile '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self.config._data.get("profiles", {}).pop(name, None)
        self.profile_combo.removeItem(self.profile_combo.currentIndex())
        self._save_config()

    def _collect_monitors(self) -> list[dict] | None:
        """Per-monitor geometry: live providers first, then Qt screens."""
        from textrun.monitors import get_monitors

        live = get_monitors(refresh=True)
        if live:
            return live
        app = QApplication.instance()
        if app is None:
            return None
        monitors = []
        for s in app.screens():
            geo = s.geometry()
            dpr = s.devicePixelRatio()
            monitors.append(
                {
                    "name": s.name(),
                    "logical_x": geo.x(),
                    "logical_y": geo.y(),
                    "logical_width": geo.width(),
                    "logical_height": geo.height(),
                    "real_width": round(geo.width() * dpr),
                    "real_height": round(geo.height() * dpr),
                }
            )
        return monitors or None

    def _setup_global_shortcut(self, trigger: str, stop_trigger: str = "") -> None:
        from textrun.gui.shortcuts import GlobalShortcutBridge

        shortcuts = []
        if trigger:
            shortcuts.append(
                {
                    "id": "start-capture",
                    "description": "Start textrun text capture",
                    "trigger": trigger,
                }
            )
        if stop_trigger:
            shortcuts.append(
                {
                    "id": "stop-capture",
                    "description": "Stop textrun text capture",
                    "trigger": stop_trigger,
                }
            )
        bridge = GlobalShortcutBridge("org.textrun.Textrun", shortcuts, parent=self)
        bridge.activated.connect(self._on_shortcut_activated)
        bridge.registered.connect(self._on_shortcuts_registered)
        bridge.failed.connect(
            lambda msg: self.statusBar().showMessage(
                f"Global shortcut unavailable: {msg}", 8000
            )
        )
        bridge.start()
        self._shortcut_bridge = bridge

    def _on_shortcuts_registered(self, info: list) -> None:
        if info:
            self.statusBar().showMessage(
                f"Global shortcut active ({info[0][1] or 'set it in compositor settings'})",
                6000,
            )

    def _on_shortcut_activated(self, shortcut_id: str) -> None:
        if shortcut_id == "start-capture":
            self._start_capture()
        elif shortcut_id == "stop-capture":
            self._stop_capture()

    def _start_capture(self) -> None:
        if self._capture_running:
            self.statusBar().showMessage("Capture already running", 3000)
            return
        from textrun.pipeline import Pipeline

        profile = self.profile_combo.currentText()
        try:
            config = load_config(profile=profile)
        except Exception as exc:
            QMessageBox.warning(self, "Error", f"Failed to load config: {exc}")
            return
        self._capture_running = True
        self.statusBar().showMessage(f"Capturing (profile: {profile})...", 0)

        self._pipeline = Pipeline(config)

        def work():
            ok = False
            try:
                text = self._pipeline.run()
                ok = bool(text.strip())
            except Exception:
                logger.exception("Capture failed")
            self.capture_finished.emit(ok)

        threading.Thread(target=work, daemon=True).start()

    def _stop_capture(self) -> None:
        if not self._capture_running or self._pipeline is None:
            return
        self._pipeline.stop()
        self.statusBar().showMessage("Stopping capture...", 3000)

    def _on_capture_finished(self, ok: bool) -> None:
        self._capture_running = False
        if ok:
            self.statusBar().showMessage("Capture finished", 5000)
        else:
            self.statusBar().showMessage("Capture finished (no text found)", 5000)

    def closeEvent(self, event) -> None:
        if self._shortcut_bridge is not None:
            self._shortcut_bridge.stop()
        super().closeEvent(event)

    def _copy_command(self) -> None:
        profile = self.profile_combo.currentText()
        cmd = f"textrun -p {profile}"
        clipboard = QGuiApplication.clipboard()
        clipboard.setText(cmd)
        self.statusBar().showMessage(f"Copied: {cmd}", 3000)

    def _save_config(self) -> None:
        try:
            # Update current profile settings from GUI widgets
            profile = self.profile_combo.currentText()
            profile_data = self.config._data.setdefault("profiles", {}).get(profile, {})

            profile_data["scroll_amount"] = self.scroll_spin.value()
            profile_data["scroll_delay"] = round(self.delay_spin.value(), 1)
            profile_data["max_scroll_attempts"] = self.max_spin.value()
            self._save_region_data(profile_data)

            for section, widget in self._backend_widgets.items():
                profile_data.setdefault(section, {})["chain"] = widget.get_backends()

            # Store back if it was a new profile without inherits
            if "inherits" not in profile_data and profile != "global":
                profile_data.setdefault("inherits", "global")

            self.config._data.setdefault("profiles", {})[profile] = profile_data

            target_file = self._write_config_file()
            self.statusBar().showMessage(f"Saved to {target_file}", 3000)
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to save: {exc}")

    def _write_config_file(self) -> Path:
        """Serialize the in-memory config (trimmed) to config.toml.

        Uses tomlkit so comments and formatting in untouched parts of
        the user's file survive.
        """
        import copy

        import tomlkit
        from tomlkit import TOMLDocument

        target_dir = get_config_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file = target_dir / CONFIG_FILENAME

        data = self._build_save_data()
        doc = self.config._data
        if isinstance(doc, TOMLDocument):
            # Start from the loaded document (keeps its header comments),
            # then swap in the trimmed sections
            out = copy.deepcopy(doc)
            for key in list(out.keys()):
                if key not in data:
                    del out[key]
            for key, value in data.items():
                out[key] = value
            text = tomlkit.dumps(out)
        else:
            text = tomlkit.dumps(data)

        with open(target_file, "w", encoding="utf-8") as f:
            f.write(text)
        return target_file

    def _save_region_data(self, profile_data: dict) -> None:
        """Write region plus per-monitor geometry from the region picker."""
        if not self._region:
            return
        x, y, w, h = self._region
        profile_data["region"] = {"x": x, "y": y, "width": w, "height": h}
        # Save per-monitor geometry (mixed-DPI safe) for exact cropping of
        # fullscreen captures at read time.
        monitors = self._collect_monitors()
        if monitors:
            profile_data["monitors"] = monitors
        # Legacy aggregate fallback (older textrun versions)
        screen = QApplication.primaryScreen()
        if screen is not None:
            geo = screen.virtualGeometry()
            dpr = screen.devicePixelRatio()
            profile_data["screen_size"] = {
                "logical_x": geo.x(),
                "logical_y": geo.y(),
                "logical_width": geo.width(),
                "logical_height": geo.height(),
                "real_width": round(geo.width() * dpr),
                "real_height": round(geo.height() * dpr),
            }

    def _build_save_data(self) -> dict:
        """Trimmed config for writing: global full, profiles as diffs only."""
        global_cfg = self.config._data.get("global", {})
        trimmed_global = _trim_empty(global_cfg)
        if trimmed_global == global_cfg:
            # Nothing stripped: serialize the original object so tomlkit
            # comments and formatting survive the round-trip
            trimmed_global = global_cfg
        save_data: dict = {"global": trimmed_global}
        for pname in self.config.list_profiles():
            if pname == "global":
                continue
            trimmed = trim_profile(self.config._data, pname)
            if trimmed:
                save_data.setdefault("profiles", {})[pname] = trimmed
        return save_data


def _apply_app_icon(app: QGuiApplication) -> None:
    """Use the bundled SVG icon for taskbar/window and set Wayland identity."""
    from textrun.desktop import DESKTOP_FILE_ID, ICON_SVG

    pixmap = QPixmap()
    if pixmap.loadFromData(QByteArray(ICON_SVG.encode("utf-8")), "SVG"):
        app.setWindowIcon(QIcon(pixmap))
    else:  # pragma: no cover - cosmetic only
        logger.debug("Could not load application icon")
    # Links the window to the installed .desktop file (Wayland taskbar
    # grouping and portal app attribution)
    app.setDesktopFileName(DESKTOP_FILE_ID)


def run_gui(config: Config | None = None) -> None:
    """Launch the textrun GUI."""
    app = QApplication.instance() or QApplication([])
    _apply_app_icon(app)
    window = MainWindow(config)
    window.show()
    app.exec()


def run_shortcuts_daemon(config: Config | None = None) -> None:
    """Run app-hidden: register global shortcuts and wait for them.

    Shortcut-triggered captures run with fresh config each time. Exit
    with Ctrl+C or kill the process.
    """
    import signal

    from textrun.gui.shortcuts import HAS_PORTAL, HAS_PYNPUT

    if not (HAS_PORTAL or HAS_PYNPUT):
        print(
            "No shortcut backend available.\n"
            "Install it with: pip install 'textrun[shortcuts]'",
            file=sys.stderr,
        )
        sys.exit(1)

    # Restore default Ctrl+C behavior inside the Qt exec loop
    signal.signal(signal.SIGINT, signal.SIG_DFL)

    app = QApplication.instance() or QApplication([])
    _apply_app_icon(app)
    MainWindow(config)  # never shown; sets up the shortcut bridge
    logger.info(
        "Shortcuts daemon waiting (start: %s, stop: %s)",
        config.get("capture_shortcut", "") if config else "?",
        config.get("capture_shortcut_stop", "") if config else "?",
    )
    print("textrun shortcuts daemon running — press Ctrl+C to quit", flush=True)
    app.exec()
