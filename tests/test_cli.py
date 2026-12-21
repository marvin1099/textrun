"""Tests for textrun.__main__: CLI argument parsing."""

from __future__ import annotations

import pytest

from textrun.__main__ import build_parser, parse_region


class TestParseRegion:
    def test_valid(self):
        assert parse_region("10,20,800,600") == (10, 20, 800, 600)

    def test_invalid_count(self):
        with pytest.raises(Exception):
            parse_region("10,20")

    def test_invalid_value(self):
        with pytest.raises(Exception):
            parse_region("a,b,c,d")

    @pytest.mark.parametrize("value", ["0,0,0,1", "0,0,1,0", "0,0,-1,1"])
    def test_non_positive_dimensions_rejected(self, value):
        with pytest.raises(Exception, match="positive"):
            parse_region(value)


class TestBuildParser:
    def test_defaults(self):
        parser = build_parser()
        args = parser.parse_args([])
        assert args.profile is None
        assert args.verbose is False
        assert args.gui is False
        assert args.region is None

    def test_profile(self):
        parser = build_parser()
        args = parser.parse_args(["-p", "firefox"])
        assert args.profile == "firefox"

    def test_region(self):
        parser = build_parser()
        args = parser.parse_args(["--region", "10,20,800,600"])
        assert args.region == (10, 20, 800, 600)

    def test_gui_flag(self):
        parser = build_parser()
        args = parser.parse_args(["--gui"])
        assert args.gui is True

    def test_no_tts(self):
        parser = build_parser()
        args = parser.parse_args(["--no-tts"])
        assert args.no_tts is True

    def test_scroll_amount(self):
        parser = build_parser()
        args = parser.parse_args(["--scroll-amount", "10"])
        assert args.scroll_amount == 10

    def test_output(self):
        parser = build_parser()
        args = parser.parse_args(["-o", "out.txt"])
        assert str(args.output) == "out.txt"
