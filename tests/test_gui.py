"""Tests for textrun.gui.region_selector crop math."""

from __future__ import annotations

from textrun.gui.region_selector import _screen_crop_rect
from textrun.gui.shortcuts import _to_pynput_combo


class TestLastProfileState:
    def test_saves_into_config_toml(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        mw.save_last_profile("wayland")

        config_file = tmp_path / "textrun" / "config.toml"
        assert config_file.is_file()
        import toml

        data = toml.load(config_file)
        assert data["last_profile"] == "wayland"

    def test_updates_existing_key_in_place(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        cfg_dir = tmp_path / "textrun"
        cfg_dir.mkdir()
        original = "# my comment\n[global]\ntts_enabled = true\n"
        (cfg_dir / "config.toml").write_text(original, encoding="utf-8")

        mw.save_last_profile("x11")
        text = (cfg_dir / "config.toml").read_text(encoding="utf-8")
        # Key replaced in place; comments and tables untouched
        assert 'last_profile = "x11"' in text
        assert "# my comment" in text
        assert "[global]" in text

        mw.save_last_profile("global")
        import toml

        data = toml.load(cfg_dir / "config.toml")
        assert data["last_profile"] == "global"
        assert data["global"]["tts_enabled"] is True

    def test_prepends_when_missing(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        cfg_dir = tmp_path / "textrun"
        cfg_dir.mkdir()
        original = "[global]\ntts_enabled = true\n"
        (cfg_dir / "config.toml").write_text(original, encoding="utf-8")

        mw.save_last_profile("wayland")
        import toml

        data = toml.load(cfg_dir / "config.toml")
        assert data["last_profile"] == "wayland"
        assert data["global"]["tts_enabled"] is True

    def test_creates_config_if_absent(self, monkeypatch, tmp_path):
        import textrun.gui.main_window as mw

        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        mw.save_last_profile("x11")
        import toml

        data = toml.load(tmp_path / "textrun" / "config.toml")
        assert data["last_profile"] == "x11"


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
