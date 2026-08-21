"""Tests for textrun.adapters — adapter functions."""

from __future__ import annotations

from pathlib import Path

import pytest

from textrun.adapters import crop_to_region, playsound3_play, pyscreenshot_capture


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


class TestPlaysound3Play:
    def test_missing_file(self):
        ctx = {"audio_path": "/nonexistent/audio.wav"}
        with pytest.raises(Exception):
            playsound3_play(ctx)

    def test_empty_path(self):
        ctx = {}
        with pytest.raises(RuntimeError, match="No audio_path"):
            playsound3_play(ctx)
