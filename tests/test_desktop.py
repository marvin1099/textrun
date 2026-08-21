"""Tests for textrun.desktop — desktop entry installation."""

from __future__ import annotations

import configparser

from textrun.desktop import DESKTOP_ENTRY, ICON_SVG, install_desktop_files


class TestInstallDesktopFiles:
    def test_installs_into_local_share(self, tmp_path):
        paths = install_desktop_files(target_home=str(tmp_path))
        assert len(paths) == 2
        desktop = tmp_path / ".local/share/applications/org.textrun.Textrun.desktop"
        icon = tmp_path / ".local/share/icons/hicolor/scalable/apps/textrun.svg"
        assert desktop.is_file()
        assert icon.is_file()
        assert "Exec=textrun --gui" in desktop.read_text()
        assert icon.read_text().startswith("<?xml")

    def test_reinstall_overwrites(self, tmp_path):
        install_desktop_files(target_home=str(tmp_path))
        (tmp_path / ".local/share/applications/org.textrun.Textrun.desktop").write_text(
            "stale"
        )
        install_desktop_files(target_home=str(tmp_path))
        desktop = tmp_path / ".local/share/applications/org.textrun.Textrun.desktop"
        assert "stale" not in desktop.read_text()


class TestAssetsValid:
    def test_entry_is_valid_ini(self):
        parser = configparser.ConfigParser()
        parser.read_string(DESKTOP_ENTRY)
        assert parser["Desktop Entry"]["Name"] == "textrun"
        assert parser["Desktop Entry"]["Exec"] == "textrun --gui"
        assert parser.has_section("Desktop Action shortcuts")

    def test_icon_svg_parses(self):
        import xml.etree.ElementTree as ET

        root = ET.fromstring(ICON_SVG)
        assert root.tag.endswith("svg")
