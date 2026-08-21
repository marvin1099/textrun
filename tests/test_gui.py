"""Tests for textrun.gui.region_selector crop math."""

from __future__ import annotations

from textrun.gui.region_selector import _screen_crop_rect
from textrun.gui.shortcuts import _to_pynput_combo


class TestLastProfileState:
    def test_round_trip(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert mw.load_last_profile() is None  # nothing saved yet

        mw.save_last_profile("wayland")
        assert mw.load_last_profile() == "wayland"

    def test_missing_file_returns_none(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "nonexistent"))
        assert mw.load_last_profile() is None

    def test_corrupt_file_returns_none(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        cfg_dir = tmp_path / "textrun"
        cfg_dir.mkdir()
        (cfg_dir / "gui_state.toml").write_text("not [valid toml", encoding="utf-8")
        assert mw.load_last_profile() is None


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
