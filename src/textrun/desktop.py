"""Desktop entry installation.

The Wayland global-shortcuts portal attributes registered shortcuts to
the application that owns the calling process. When textrun is started
from a terminal, portals credit the terminal (e.g. "Konsole"). Installing
a .desktop file plus icon lets the portal resolve the process to textrun,
so shortcuts show up under the right name and icon in system settings.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

DESKTOP_FILE_ID = "org.textrun.Textrun"

ICON_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect x="4" y="4" width="56" height="56" rx="12" fill="#1e3a5f"/>
  <rect x="13" y="14" width="30" height="5" rx="2.5" fill="#e8f1f8"/>
  <rect x="13" y="24" width="38" height="5" rx="2.5" fill="#cfe0ef"/>
  <rect x="13" y="34" width="22" height="5" rx="2.5" fill="#9fc2dd"/>
  <path d="M40 44 L47 44 L54 37 L54 59 L47 52 L40 52 Z" fill="#00c8ff"/>
</svg>
"""

DESKTOP_ENTRY = """\
[Desktop Entry]
Type=Application
Name=textrun
GenericName=Text Reader
Comment=Read screen text aloud with OCR and TTS
Exec=textrun --gui
Icon=textrun
Terminal=false
Categories=Utility;Accessibility;
Keywords=ocr;tts;reader;text;
StartupNotify=false
Actions=shortcuts;

[Desktop Action shortcuts]
Name=Shortcut Daemon (no window)
Exec=textrun --shortcuts
Icon=textrun
"""


def install_desktop_files(target_home: str | None = None) -> list[str]:
    """Install .desktop entry and icon into the user's local directories.

    Args:
        target_home: Override the user home directory (for testing).

    Returns:
        List of written file paths.
    """
    home = Path(target_home) if target_home else Path.home()

    apps_dir = home / ".local" / "share" / "applications"
    icon_dir = home / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    icon_dir.mkdir(parents=True, exist_ok=True)

    desktop_path = apps_dir / f"{DESKTOP_FILE_ID}.desktop"
    icon_path = icon_dir / "textrun.svg"

    desktop_path.write_text(DESKTOP_ENTRY, encoding="utf-8")
    icon_path.write_text(ICON_SVG, encoding="utf-8")

    logger.info("Installed %s", desktop_path)
    logger.info("Installed %s", icon_path)
    return [str(desktop_path), str(icon_path)]


if __name__ == "__main__":  # pragma: no cover
    for p in install_desktop_files():
        print(p)
    sys.exit(0)
