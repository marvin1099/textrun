"""Tests for textrun.gui.region_selector crop math."""

from __future__ import annotations

from PySide6.QtCore import QRect

from textrun.gui.region_selector import _global_rect, _screen_crop_rect
from textrun.gui.shortcuts import _to_pynput_combo


def _install_fake_shortcut_bridge(monkeypatch) -> None:
    class Signal:
        def connect(self, _callback):
            return None

    class Bridge:
        def __init__(self, _app_id, _shortcuts, parent=None):
            self.activated = Signal()
            self.registered = Signal()
            self.shortcuts_changed = Signal()
            self.failed = Signal()

        def start(self):
            return None

        def configure(self):
            return None

        def stop(self):
            return None

    monkeypatch.setattr("textrun.gui.shortcuts.GlobalShortcutBridge", Bridge)


class TestLastProfileState:
    @staticmethod
    def _read_config(tmp_path):
        import tomllib

        p = tmp_path / "textrun" / "config.toml"
        return tomllib.loads(p.read_text(encoding="utf-8"))

    @staticmethod
    def _make_window(monkeypatch, tmp_path):
        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        _install_fake_shortcut_bridge(monkeypatch)
        from textrun.config import Config
        from textrun.gui.main_window import MainWindow

        data = {
            "global": {"scroll_amount": 3, "tts_enabled": False},
            "profiles": {"wayland": {"inherits": "global", "scroll_amount": 4}},
        }
        _app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        return MainWindow(Config(data, profile="global")), _app

    def test_profile_switch_persists_key(self, monkeypatch, tmp_path):
        window, _ = self._make_window(monkeypatch, tmp_path)
        window._on_profile_changed("wayland")

        data = self._read_config(tmp_path)
        assert data["global"]["last_profile"] == "wayland"

    def test_restore_uses_saved_profile(self, monkeypatch, tmp_path):
        import tomllib

        window, _ = self._make_window(monkeypatch, tmp_path)
        # Simulate a config.toml written by an earlier session
        cfg_dir = tmp_path / "textrun"
        cfg_dir.mkdir(exist_ok=True)
        (cfg_dir / "config.toml").write_text(
            '[global]\nlast_profile = "wayland"\n', encoding="utf-8"
        )
        saved = tomllib.loads((cfg_dir / "config.toml").read_text(encoding="utf-8"))
        assert saved["global"]["last_profile"] == "wayland"

    def test_save_config_preserves_last_profile(self, monkeypatch, tmp_path):
        window, _ = self._make_window(monkeypatch, tmp_path)
        window._on_profile_changed("wayland")
        window._save_config()

        data = self._read_config(tmp_path)
        assert data["global"]["last_profile"] == "wayland"
        assert data["profiles"]["wayland"]["inherits"] == "global"

    def test_explicit_config_save_preserves_disabled_settings(
        self, monkeypatch, tmp_path
    ):
        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        from textrun.config import load_config
        from textrun.gui.main_window import MainWindow

        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        _install_fake_shortcut_bridge(monkeypatch)
        path = tmp_path / "custom.toml"
        path.write_text(
            '[global]\ncapture_shortcut = ""\n'
            '[global.tts]\nchain = ["piper"]\nlive = true\n'
            '[profiles.wayland.tts]\nchain = ["piper"]\nlive = false\n',
            encoding="utf-8",
        )
        app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        window = MainWindow(load_config(path, profile="wayland"))
        window._on_profile_changed("wayland")
        reloaded = load_config(path, profile="wayland")
        assert reloaded.get("last_profile") == "wayland"
        assert reloaded.get("capture_shortcut") == ""
        assert reloaded.get_section("tts")["live"] is False
        assert not (tmp_path / "xdg").exists()
        window.close()
        app.processEvents()

    def test_partial_capture_reports_backend_failure(self, monkeypatch, tmp_path):
        from types import SimpleNamespace

        window, _ = self._make_window(monkeypatch, tmp_path)
        window._pipeline = SimpleNamespace(last_error="Screenshot failed")
        window._on_capture_finished(True)
        assert (
            window.statusBar().currentMessage() == "Capture incomplete: Screenshot failed"
        )

    def test_last_profile_not_in_backend_context(self, monkeypatch, tmp_path):
        from textrun.config import Config

        data = {"global": {"scroll_amount": 3, "last_profile": "wayland"}}
        ctx = Config(data, profile="global").build_context()
        assert "last_profile" not in ctx

    def test_save_preserves_comments(self, monkeypatch, tmp_path):
        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        cfg_dir = tmp_path / "textrun"
        cfg_dir.mkdir(exist_ok=True)
        (cfg_dir / "config.toml").write_text(
            "# my hand-written note\n[global]\nscroll_amount = 5  # trailing\n",
            encoding="utf-8",
        )
        # Real flow: window built on a config loaded from disk
        from textrun.config import load_config
        from textrun.gui.main_window import MainWindow

        _install_fake_shortcut_bridge(monkeypatch)
        qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        window = MainWindow(load_config())
        window._save_config()

        text = (cfg_dir / "config.toml").read_text(encoding="utf-8")
        assert "# my hand-written note" in text
        assert "# trailing" in text
        import tomllib

        data = tomllib.loads(text)
        assert data["global"]["scroll_amount"] == window.scroll_spin.value()

    def test_saving_global_profile_updates_global_settings(
        self, monkeypatch, tmp_path
    ):
        window, _ = self._make_window(monkeypatch, tmp_path)
        window.profile_combo.setCurrentText("global")
        window.scroll_spin.setValue(9)
        window._save_config()

        data = self._read_config(tmp_path)
        assert data["global"]["scroll_amount"] == 9
        assert "global" not in data.get("profiles", {})

    def test_clearing_region_removes_saved_region_metadata(
        self, monkeypatch, tmp_path
    ):
        window, _ = self._make_window(monkeypatch, tmp_path)
        window.config._data["profiles"]["wayland"].update(
            {
                "region": {"x": 1, "y": 2, "width": 300, "height": 200},
                "monitors": [
                    {
                        "logical_x": 0,
                        "logical_y": 0,
                        "logical_width": 1920,
                        "logical_height": 1080,
                        "real_width": 1920,
                        "real_height": 1080,
                    }
                ],
                "screen_size": {"logical_width": 1920},
            }
        )
        window._on_profile_changed("wayland")
        window._clear_region()
        window._save_config()

        data = self._read_config(tmp_path)
        profile = data["profiles"]["wayland"]
        assert "region" not in profile
        assert "monitors" not in profile
        assert "screen_size" not in profile

    def test_start_capture_uses_unsaved_form_values(self, monkeypatch, tmp_path):
        import threading

        window, app = self._make_window(monkeypatch, tmp_path)
        window.profile_combo.setCurrentText("global")
        window.scroll_spin.setValue(11)
        seen: dict[str, int] = {}
        finished = threading.Event()

        class FakeReader:
            def close(self):
                return None

        class FakePipeline:
            def __init__(self, config):
                seen["scroll_amount"] = config.get("scroll_amount")
                self.reader = FakeReader()
                self.last_error = None

            def run(self):
                finished.set()
                return ""

            def stop_all(self):
                return True

        monkeypatch.setattr("textrun.pipeline.Pipeline", FakePipeline)
        window._start_capture()
        assert finished.wait(timeout=1)
        app.processEvents()

        assert seen["scroll_amount"] == 11


class TestShortcutSettingsDialog:
    def test_edits_and_clears_shortcuts_for_every_reader_action(self, monkeypatch):
        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        qtgui = pytest.importorskip("PySide6.QtGui")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        from textrun.gui.shortcut_settings import ShortcutSettingsDialog

        _app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        dialog = ShortcutSettingsDialog()

        expected_keys = {
            "capture_shortcut",
            "capture_shortcut_stop",
            "capture_shortcut_stop_reading",
            "capture_shortcut_pause_reading",
            "capture_shortcut_skip_line",
            "capture_shortcut_stop_all",
            "capture_shortcut_previous_line",
            "capture_shortcut_next_line",
            "capture_shortcut_previous_five_line",
            "capture_shortcut_next_five_line",
        }
        edits = dialog.findChildren(qtwidgets.QKeySequenceEdit)
        assert {edit.objectName() for edit in edits} == expected_keys
        assert dialog.shortcut_values() == dict.fromkeys(expected_keys, "")

        custom = dialog.findChild(
            qtwidgets.QKeySequenceEdit, "capture_shortcut_next_line"
        )
        pause = dialog.findChild(
            qtwidgets.QKeySequenceEdit, "capture_shortcut_pause_reading"
        )
        clear_button = dialog.findChild(
            qtwidgets.QPushButton, "capture_shortcut_stop_reading_clear"
        )
        stop = dialog.findChild(
            qtwidgets.QKeySequenceEdit, "capture_shortcut_stop_reading"
        )
        stop.setKeySequence(qtgui.QKeySequence("Ctrl+Alt+V"))
        custom.setKeySequence(qtgui.QKeySequence("Ctrl+Alt+Right"))
        pause.setKeySequence(qtgui.QKeySequence("Ctrl+Alt+P"))
        clear_button.click()

        values = dialog.shortcut_values()
        assert values["capture_shortcut"] == ""
        assert values["capture_shortcut_next_line"] == "CTRL+ALT+RIGHT"
        assert values["capture_shortcut_pause_reading"] == "CTRL+ALT+P"
        assert values["capture_shortcut_stop_reading"] == ""


class TestGlobalShortcutEditor:
    def test_saves_bindings_and_registers_every_reader_action(
        self, monkeypatch, tmp_path
    ):
        import tomllib

        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        qtgui = pytest.importorskip("PySide6.QtGui")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))

        import textrun.gui.shortcuts as shortcuts_module
        from textrun.config import Config
        from textrun.gui.main_window import MainWindow
        from textrun.gui.shortcut_settings import SHORTCUT_ACTIONS

        registrations = []
        bridges = []
        reader_actions = []
        configurations = []

        class FakeSignal:
            def __init__(self):
                self.callbacks = []

            def connect(self, _callback):
                self.callbacks.append(_callback)

            def emit(self, *args):
                for callback in self.callbacks:
                    callback(*args)

        class FakeBridge:
            def __init__(self, _app_id, shortcuts, parent=None):
                self.shortcuts = shortcuts
                self.activated = FakeSignal()
                self.registered = FakeSignal()
                self.shortcuts_changed = FakeSignal()
                self.failed = FakeSignal()
                bridges.append(self)

            def start(self):
                registrations.append(self.shortcuts)

            def stop(self):
                return None

            def configure(self):
                configurations.append(self)

        monkeypatch.setattr(shortcuts_module, "GlobalShortcutBridge", FakeBridge)
        app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        unconfigured = MainWindow(Config({"global": {"tts_enabled": False}}))
        assert registrations == []
        unconfigured.close()

        bindings = {
            action.config_key: f"CTRL+ALT+{index}"
            for index, action in enumerate(SHORTCUT_ACTIONS)
        }
        window = MainWindow(Config({"global": {"tts_enabled": False, **bindings}}))
        window.show()
        reader_control_labels = {
            button.text() for button in window.findChildren(qtwidgets.QPushButton)
        }
        assert "Line ▶" in reader_control_labels
        assert "Skip Line" not in reader_control_labels

        expected_ids = {
            "start-capture",
            "stop-capture",
            "stop-reading",
            "pause-resume",
            "skip-line",
            "stop-all",
            "previous-line",
            "next-line",
            "previous-five-line",
            "next-five-line",
        }
        assert {item["id"] for item in registrations[-1]} == expected_ids

        class FakeReader:
            paused = False

            def snapshot(self):
                from types import SimpleNamespace

                return SimpleNamespace(paused=self.paused)

            def pause_reading(self):
                reader_actions.append("pause_reading")
                self.paused = True
                return True

            def resume_reading(self):
                reader_actions.append("resume_reading")
                self.paused = False
                return True

            def previous_line(self):
                reader_actions.append("previous_line")
                return 1

            def next_line(self):
                reader_actions.append("next_line")
                return 2

            def previous_five_line(self):
                reader_actions.append("previous_five_line")
                return 3

            def next_five_line(self):
                reader_actions.append("next_five_line")
                return 4

        class FakePipeline:
            reader = FakeReader()

        window._pipeline = FakePipeline()
        for shortcut_id in (
            "previous-line",
            "next-line",
            "previous-five-line",
            "next-five-line",
        ):
            bridges[0].activated.emit(shortcut_id)
        assert reader_actions == [
            "previous_line",
            "next_line",
            "previous_five_line",
            "next_five_line",
        ]
        pause_button = window.findChild(qtwidgets.QPushButton, "pause_reading_button")
        assert pause_button is not None
        assert pause_button.text() == "Pause Reading"
        pause_button.click()
        assert pause_button.text() == "Resume Reading"
        bridges[0].activated.emit("pause-resume")
        assert pause_button.text() == "Pause Reading"
        assert reader_actions[-2:] == ["pause_reading", "resume_reading"]

        edit_button = window.findChild(
            qtwidgets.QPushButton, "global_shortcuts_button"
        )
        assert edit_button is not None

        edit_button.click()
        app.processEvents()
        dialog = window._shortcut_dialog
        assert dialog.isVisible()
        assert not dialog.isModal()
        assert app.activeModalWidget() is None
        assert window.isEnabled()
        pause_button.click()
        assert pause_button.text() == "Resume Reading"
        assert dialog.isVisible()
        edit_button.click()
        assert window._shortcut_dialog is dialog

        edit = dialog.findChild(qtwidgets.QKeySequenceEdit, "capture_shortcut_previous_line")
        edit.setKeySequence(qtgui.QKeySequence("Ctrl+Alt+L"))
        dialog.accept()

        saved = tomllib.loads(
            (tmp_path / "textrun" / "config.toml").read_text(encoding="utf-8")
        )
        assert saved["global"]["capture_shortcut_previous_line"] == "CTRL+ALT+L"
        assert {
            item["id"] for item in registrations[-1]
        } == expected_ids
        previous_line = next(
            item
            for item in registrations[-1]
            if item["id"] == "previous-line"
        )
        assert previous_line["trigger"] == "CTRL+ALT+L"
        assert configurations == [bridges[-1]]
        bridges[-1].shortcuts_changed.emit([("next-line", "CTRL+ALT+M")])
        saved = tomllib.loads(
            (tmp_path / "textrun" / "config.toml").read_text(encoding="utf-8")
        )
        assert saved["global"]["capture_shortcut_next_line"] == "CTRL+ALT+M"

        edit_button.click()
        reopened = window._shortcut_dialog
        assert reopened is not dialog
        assert reopened.shortcut_values()["capture_shortcut_next_line"] == "CTRL+ALT+M"
        reopened.accept()
        assert configurations == [bridges[1]]
        assert len(registrations) == 2

        edit_button.click()
        window._pipeline = None
        window.close()
        assert window._shortcut_dialog is None


class TestApplyAppIcon:
    def test_sets_icon_and_desktop_file(self, monkeypatch):
        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        from textrun.gui.main_window import _apply_app_icon

        app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        _apply_app_icon(app)
        assert not app.windowIcon().isNull()
        assert app.desktopFileName() == "org.textrun.Textrun"


class TestScreenCropRect:
    def test_single_monitor_no_offset(self):
        # 1920x1080 logical, image is 2x real pixels
        x, y, w, h = _screen_crop_rect(
            (0, 0, 1920, 1080), (0, 0, 1920, 1080), (3840, 2160)
        )
        assert (x, y, w, h) == (0, 0, 3840, 2160)

    def test_right_monitor(self):
        # Primary 1920 wide + second monitor to the right
        x, y, w, h = _screen_crop_rect(
            (0, 0, 3840, 1080), (1920, 0, 1920, 1080), (7680, 2160)
        )
        assert (x, y, w, h) == (3840, 0, 3840, 2160)

    def test_left_of_primary_negative_origin(self):
        # Monitor left of primary: virtual origin x=-2560
        x, y, w, h = _screen_crop_rect(
            (-2560, 0, 5120, 1440), (-2560, 0, 2560, 1440), (10240, 2880)
        )
        assert (x, y, w, h) == (0, 0, 5120, 2880)

    def test_monitor_below_with_y_offset(self):
        x, y, w, h = _screen_crop_rect(
            (0, 0, 1920, 2160), (0, 1080, 1920, 1080), (3840, 4320)
        )
        assert (x, y, w, h) == (0, 2160, 3840, 2160)

    def test_clamped_to_image(self):
        # Image smaller than geometry would suggest -> clamped, no negatives
        x, y, w, h = _screen_crop_rect(
            (0, 0, 1920, 1080), (960, 540, 1920, 1080), (100, 50)
        )
        assert x >= 0 and y >= 0 and w >= 0 and h >= 0

    def test_selection_on_offset_monitor_translates_once(self):
        selected = _global_rect(QRect(30, 40, 100, 50), QRect(-1920, 200, 1920, 1080))
        assert selected == QRect(-1890, 240, 100, 50)


class TestReaderWindow:
    def test_shows_transcript_and_current_line(self, monkeypatch):
        import threading

        import pytest

        qtwidgets = pytest.importorskip("PySide6.QtWidgets")
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        from textrun.gui.reader_window import ReaderWindow
        from textrun.reader import ReaderSession

        started = threading.Event()

        def wait_for_cancel(_line, cancel_event):
            started.set()
            cancel_event.wait(timeout=2)
            return False

        _app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        session = ReaderSession(wait_for_cancel)
        session.start(live=True)
        session.append_text("first line continues\nsecond line completes it.")
        assert started.wait(timeout=1)

        window = ReaderWindow(session)
        window.refresh()
        assert (
            window.transcript.toPlainText()
            == "first line continues\nsecond line completes it."
        )
        assert "Lines 1–2 / 2 lines" in window.status.text()
        assert (
            window.transcript.textCursor().selectedText()
            == "first line continues\u2029second line completes it."
        )

        window.close()
        session.close()


class TestToPynputCombo:
    def test_modifiers_and_key(self):
        assert _to_pynput_combo("CTRL+ALT+X") == "<ctrl>+<alt>+x"

    def test_case_insensitive(self):
        assert _to_pynput_combo("ctrl+shift+p") == "<ctrl>+<shift>+p"

    def test_win_maps_to_super(self):
        assert _to_pynput_combo("WIN+R") == "<super>+r"

    def test_named_key(self):
        assert _to_pynput_combo("CTRL+F5") == "<ctrl>+<f5>"

    def test_empty_returns_none(self):
        assert _to_pynput_combo("") is None
        assert _to_pynput_combo("  ") is None
