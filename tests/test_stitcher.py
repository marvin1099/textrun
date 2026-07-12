"""Tests for textrun.stitcher — text deduplication and stitching."""

from __future__ import annotations

from textrun.stitcher import deduplicate_lines, find_overlap, stitch_text


class TestFindOverlap:
    def test_perfect_overlap(self):
        a = ["line1", "line2", "line3"]
        b = ["line2", "line3", "line4"]
        assert find_overlap(a, b) == 2

    def test_no_overlap(self):
        a = ["aaa", "bbb"]
        b = ["xxx", "yyy"]
        assert find_overlap(a, b) == 0

    def test_full_overlap(self):
        a = ["a", "b", "c"]
        b = ["a", "b", "c"]
        assert find_overlap(a, b) == 3

    def test_empty(self):
        assert find_overlap([], ["a"]) == 0
        assert find_overlap(["a"], []) == 0

    def test_distinct_lines_no_overlap(self):
        a = ["hello world", "foo bar"]
        b = ["hello world", "foo baz"]
        # "foo bar" vs "foo baz" differ → overlap = 0
        assert find_overlap(a, b) == 0


class TestDeduplicateLines:
    def test_empty_new(self):
        assert deduplicate_lines(["a", "b"], []) == ["a", "b"]

    def test_empty_existing(self):
        assert deduplicate_lines([], ["a", "b"]) == ["a", "b"]

    def test_overlap_dedup(self):
        existing = ["line1", "line2", "line3"]
        new = ["line2", "line3", "line4"]
        result = deduplicate_lines(existing, new)
        assert result == ["line1", "line2", "line3", "line4"]

    def test_no_overlap_concat(self):
        existing = ["aaa", "bbb"]
        new = ["xxx", "yyy"]
        result = deduplicate_lines(existing, new)
        assert result == ["aaa", "bbb", "xxx", "yyy"]

    def test_similar_last_first(self):
        existing = ["The quick brown fox"]
        new = ["The quick brown fox jumps"]
        result = deduplicate_lines(existing, new)
        # "The quick brown fox" vs "The quick brown fox jumps" → not same line
        assert len(result) == 2


class TestStitchText:
    def test_single_frame(self):
        result = stitch_text(["hello\nworld"])
        assert "hello" in result
        assert "world" in result

    def test_overlapping_frames(self):
        frames = [
            "line1\nline2\nline3",
            "line2\nline3\nline4",
            "line4\nline5",
        ]
        result = stitch_text(frames)
        lines = result.splitlines()
        assert "line1" in lines
        assert "line5" in lines
        # Should not have excessive duplicates
        assert lines.count("line2") <= 2

    def test_identical_frames(self):
        frames = ["same\ncontent", "same\ncontent"]
        result = stitch_text(frames)
        lines = result.splitlines()
        # Should deduplicate
        assert lines.count("same") <= 2

    def test_empty_frames(self):
        assert stitch_text([]) == ""
        assert stitch_text(["", ""]) == ""
