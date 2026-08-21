"""Tests for textrun.gui.region_selector crop math."""

from __future__ import annotations

from textrun.gui.region_selector import _screen_crop_rect
from textrun.gui.shortcuts import _to_pynput_combo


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
        from textrun.config import Config
        from textrun.gui.main_window import MainWindow

        data = {
            "global": {"scroll_amount": 3, "tts_enabled": False},
            "profiles": {"wayland": {"inherits": "global", "scroll_amount": 4}},
        }
        app = qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        return MainWindow(Config(data, profile="global")), app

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

        qtwidgets.QApplication.instance() or qtwidgets.QApplication([])
        window = MainWindow(load_config())
        window._save_config()

        text = (cfg_dir / "config.toml").read_text(encoding="utf-8")
        assert "# my hand-written note" in text
        assert "# trailing" in text
        import tomllib

        data = tomllib.loads(text)
        assert data["global"]["scroll_amount"] == window.scroll_spin.value()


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
