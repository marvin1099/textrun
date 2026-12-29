"""Replay the Usage section of the user-supplied rendered README capture."""

import shutil
from pathlib import Path

import pytest

from textrun.backends.ocr import extract_text
from textrun.stitcher import LiveStitcher, stitch_text

_FIXTURE = Path(__file__).parent / "fixtures" / "readme_scroll"


@pytest.mark.parametrize("layout", [False, True])
def test_readme_usage_capture_keeps_commands_in_order(layout):
    if not shutil.which("tesseract"):
        pytest.skip("Tesseract is not installed")
    pytesseract = pytest.importorskip("pytesseract")
    if "eng" not in pytesseract.get_languages():
        pytest.skip("Tesseract English data is not installed")

    config = {
        "chain": ["tesseract"],
        "layout": layout,
        "backends": {
            "tesseract": {
                "type": "library",
                "library": "pytesseract",
                "function": "image_to_string",
                "args": {"image": "{image_path}", "lang": "eng"},
            },
        },
    }
    ocr = extract_text(config, {"image_path": str(_FIXTURE / "usage.png")})
    assert ocr.success, ocr.error
    frames = [
        (_FIXTURE / "before.txt").read_text(encoding="utf-8"),
        ocr.output,
        (_FIXTURE / "after.txt").read_text(encoding="utf-8"),
    ]
    live = LiveStitcher()
    published = "".join(live.add_frame(frame.splitlines()) for frame in frames)
    assert live.final_text().startswith(published)

    for text in (stitch_text(frames), live.final_text()):
        rows = text.splitlines()
        assert rows.count("Usage") == 1
        assert rows.count('pip install --user "textrun[x11]"') == 1
        assert not {"tex", "pip", "# B", "trun"}.intersection(rows)
        usage = rows[rows.index("Usage") : rows.index("Desktop entry")]
        commands = [row.replace(", ", ",") for row in usage if row.startswith("textrun")]
        assert commands == [
            "textrun",
            "textrun -p wayland",
            "textrun -p firefox",
            "textrun -p game-terminal",
            "textrun -p wayland --region 100,200,800,600",
            "textrun -p firefox -o output.txt",
            "textrun --no-tts",
            "textrun --scroll-amount 5 --max-scrolls 100",
            "textrun --list-profiles",
            "textrun --gui",
            "textrun -p wayland --gui",
            "textrun --shortcuts",
            "textrun -v -p wayland",
        ]
