"""Tests for textrun.adapters: adapter functions."""

from __future__ import annotations

from pathlib import Path

import pytest

from textrun.adapters import (
    crop_to_region,
    playsound3_play,
    pyautogui_scroll,
    pyscreenshot_capture,
)


def test_pyautogui_scroll_moves_down(monkeypatch):
    import sys
    import types

    calls: list[int] = []
    monkeypatch.setitem(
        sys.modules,
        "pyautogui",
        types.SimpleNamespace(scroll=calls.append),
    )

    assert pyautogui_scroll({"scroll_amount": 4}) == "scrolled 4"
    assert calls == [-4]


@pytest.mark.parametrize(
    ("layout", "expected"), [(False, "first\nsecond"), (True, "first\n\nsecond")]
)
def test_rapidocr_backend_uses_layout_setting(monkeypatch, layout, expected):
    import sys
    import types

    import textrun.adapters as adapters
    from textrun.backends.ocr import extract_text

    class FakeOCR:
        def __call__(self, _image_path):
            return (
                [
                    [[[0, 0], [20, 0], [20, 10], [0, 10]], "first", 0.99],
                    [[[0, 35], [20, 35], [20, 45], [0, 45]], "second", 0.98],
                ],
                [0.01, 0.02],
            )

    monkeypatch.setitem(
        sys.modules,
        "rapidocr_onnxruntime",
        types.SimpleNamespace(RapidOCR=FakeOCR),
    )
    monkeypatch.setattr(adapters, "_rapidocr_engine", None)
    config = {
        "chain": ["rapidocr"],
        "layout": layout,
        "backends": {
            "rapidocr": {
                "type": "adapter",
                "adapter": "textrun.adapters",
                "function": "rapidocr_extract",
            },
        },
    }
    result = extract_text(config, {"image_path": "shot.png"})
    assert result.success, result.error
    assert result.output == expected


def test_playsound3_play_stops_sound_when_cancelled(monkeypatch, tmp_path):
    import sys
    import threading
    import types

    calls: list[str] = []

    class FakeSound:
        def is_alive(self):
            return "stop" not in calls

        def stop(self):
            calls.append("stop")

        def wait(self):
            calls.append("wait")

    monkeypatch.setitem(
        sys.modules,
        "playsound3",
        types.SimpleNamespace(playsound=lambda _path, block: FakeSound()),
    )
    cancel = threading.Event()
    cancel.set()

    assert playsound3_play(
        {"audio_path": str(tmp_path / "voice.wav"), "cancel_event": cancel}
    ).endswith("voice.wav")
    assert calls == ["stop", "wait"]


class TestPyscreenshotCapture:
    def test_output_path_in_context(self, tmp_path):
        out = str(tmp_path / "shot.png")
        ctx = {"output_path": out}
        # pyscreenshot may not be installed, just check it doesn't crash on missing
        try:
            result = pyscreenshot_capture(ctx)
            assert result == out
            assert Path(out).exists()
        except ImportError:
            pytest.skip("pyscreenshot not installed")

    def test_region_capture(self, tmp_path):
        out = str(tmp_path / "region.png")
        ctx = {
            "output_path": out,
            "region": {"x": 0, "y": 0, "width": 50, "height": 50},
        }
        try:
            result = pyscreenshot_capture(ctx)
            assert result == out
        except ImportError:
            pytest.skip("pyscreenshot not installed")


class TestCropToRegion:
    def _make_image(self, path, size):
        from PIL import Image

        Image.new("RGB", size, color="white").save(path)

    @pytest.fixture(autouse=True)
    def _no_live_monitors(self, monkeypatch):
        # Tests must not depend on the machine's real display session;
        # keep the config_monitors fallback, drop live providers
        import textrun.monitors as mon_mod

        def fake_get(config_monitors=None, refresh=False):
            return mon_mod.normalize_config_monitors(config_monitors)

        monkeypatch.setattr(mon_mod, "get_monitors", fake_get)

    def test_crops_with_scale(self, tmp_path):
        img_path = str(tmp_path / "shot.png")
        self._make_image(img_path, (3840, 2160))
        region = {"x": 100, "y": 50, "width": 200, "height": 100}
        screen = {"logical_width": 2560}
        crop_to_region(img_path, region, screen)
        from PIL import Image

        assert Image.open(img_path).size == (300, 150)

    def test_skips_already_cropped(self, tmp_path):
        img_path = str(tmp_path / "shot.png")
        self._make_image(img_path, (300, 150))
        region = {"x": 10, "y": 10, "width": 300, "height": 150}
        crop_to_region(img_path, region, None)
        from PIL import Image

        assert Image.open(img_path).size == (300, 150)

    def test_crops_with_config_monitors_mixed_dpi(self, tmp_path):
        img_path = str(tmp_path / "shot.png")
        self._make_image(img_path, (1920 + 3840, 2160))
        monitors = [
            {
                "name": "A",
                "logical_x": 0,
                "logical_y": 0,
                "logical_width": 1920,
                "logical_height": 1080,
                "real_width": 1920,
                "real_height": 1080,
            },
            {
                "name": "B",
                "logical_x": 1920,
                "logical_y": 0,
                "logical_width": 2560,
                "logical_height": 1440,
                "real_width": 3840,
                "real_height": 2160,
            },
        ]
        region = {"x": 2020, "y": 100, "width": 1280, "height": 720}
        crop_to_region(img_path, region, None, config_monitors=monitors)
        from PIL import Image

        assert Image.open(img_path).size == (1920, 1080)


class TestPlaysound3Play:
    def test_missing_file(self):
        ctx = {"audio_path": "/nonexistent/audio.wav"}
        with pytest.raises(Exception):
            playsound3_play(ctx)

    def test_empty_path(self):
        ctx = {}
        with pytest.raises(RuntimeError, match="No audio_path"):
            playsound3_play(ctx)
