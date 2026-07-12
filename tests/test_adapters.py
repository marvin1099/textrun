"""Tests for textrun.adapters — adapter functions."""

from __future__ import annotations

from pathlib import Path

import pytest

from textrun.adapters import playsound3_play, pyscreenshot_capture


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


class TestPlaysound3Play:
    def test_missing_file(self):
        ctx = {"audio_path": "/nonexistent/audio.wav"}
        with pytest.raises(Exception):
            playsound3_play(ctx)

    def test_empty_path(self):
        ctx = {}
        with pytest.raises(RuntimeError, match="No audio_path"):
            playsound3_play(ctx)
