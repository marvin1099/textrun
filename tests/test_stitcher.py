"""Tests for textrun.stitcher: text deduplication and stitching."""

from __future__ import annotations

from textrun.stitcher import (
    LiveStitcher,
    deduplicate_lines,
    find_overlap,
    stitch_frames,
    stitch_text,
)


def test_stitch_frames_preserves_repeated_headings() -> None:
    first = ["Heading.", "First.", "Second.", "Third.", "Fourth."]
    second = ["First.", "Second.", "Third.", "Fourth.", "Heading.", "Fifth."]
    assert stitch_frames([first, second]) == first + ["Heading.", "Fifth."]


def test_section_break_does_not_shift_overlapping_visual_rows():
    first = ["Intro", "First", "Second", "", "Heading", "Third"]
    second = ["First", "Second", "Heading", "Third", "Fourth"]
    expected = first + ["Fourth"]
    assert stitch_frames([first, second]) == expected

    stitcher = LiveStitcher(edge_lines=0, holdback=1)
    prefix = stitcher.add_frame(first) + stitcher.add_frame(second)
    assert stitcher.final_text().startswith(prefix)
    assert stitcher.final_text().splitlines() == expected


def test_readme_scroll_stitches_rows_split_differently_in_each_frame():
    first = [
        "configured audio player and the whole utterance is cancellable.",
        "YIS",
        "Profiles inherit from",
        "Built-in profiles",
        "global by default. Override only what differs.",
        "Profile Description",
        "global Base defaults for all settings",
        "wayland dotool scroll, grim screenshots",
    ]
    second = [
        *first[:2],
        "Profiles inherit from global by default. Override only what differs.",
        first[3],
        *first[5:],
        "firefox Larger scroll amount, slower delay",
    ]
    assert stitch_frames([first, second]) == second

    live = LiveStitcher()
    prefix = live.add_frame(first) + live.add_frame(second)
    assert live.final_text().startswith(prefix)
    assert live.final_text().splitlines().count("Profile Description") == 1


def test_gapped_overlap_retains_a_row_only_the_older_frame_recognized():
    older = [
        "Introduction", "First anchor", "Second anchor", "Unique text",
        "Third anchor", "Fourth anchor",
    ]
    newer = [
        "First anchor", "Second anchor", "Third anchor", "Fourth anchor", "New section",
    ]
    assert stitch_frames([older, newer]) == older + ["New section"]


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

    def test_ocr_noise_in_overlap(self):
        # One badly recognized line must not break the whole merge
        a = [f"sentence number {i} with words" for i in range(1, 11)]
        b = list(a[3:])
        b[2] = "s3nt3nc3 numb3r 6 w1th w0rds"
        b += ["brand new line one", "brand new line two"]
        assert find_overlap(a, b) == 7

    def test_repetitive_lines_correct_offset(self):
        # Shifted alignments of near-identical lines must not win
        a = [f"Item {i}: value" for i in range(1, 21)]
        b = a[4:] + ["Item 21: value", "Item 22: value"]
        assert find_overlap(a, b) == 16

    def test_blank_line_boundary_absorbed(self):
        a = ["one", "two", "three", "four"]
        b = ["", "three", "four", "five"]
        assert find_overlap(a, b) == 3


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

    def test_noisy_scroll_stitch(self):
        # Simulates scrolled frames where OCR mangles some overlap lines
        lines = [
            f"The quick brown fox jumps over lazy dog number {i}" for i in range(1, 21)
        ]
        tail = [
            f"Completely new sentence appearing at position {i}" for i in range(21, 25)
        ]
        f2_lines = list(lines[4:])
        f2_lines[3] = "Th3 qu1ck br0wn f0x jump5 0ver 1azy d0g numb3r 8"
        result = stitch_text(["\n".join(lines), "\n".join(f2_lines + tail)])
        out = result.splitlines()
        assert len(out) == 24
        assert out.count("The quick brown fox jumps over lazy dog number 5") == 1


class TestEdgeLines:
    def test_cut_off_bottom_line_replaced_by_clean_version(self):
        # Frame 1's bottom line is cut off; frame 2 sees it cleanly mid-frame
        f1 = ["doc start"] + [f"line {i}" for i in range(1, 9)] + ["cut-off liX"]
        f2 = ["line 6", "line 7", "line 8", "line 9 full", "line 10"] + [
            f"line {i}" for i in range(11, 16)
        ]
        out = stitch_frames([f1, f2])
        assert "cut-off liX" not in out
        assert "line 9 full" in out
        assert "doc start" in out  # true document start survives

    def test_tiny_frames_still_fill(self):
        out = stitch_frames([["only", "two lines"], ["two", "lines here"]])
        assert any("only" in line for line in out)

    def test_deep_overlap_small_scrolls(self):
        # Each frame advances only 3 lines but overlaps 12 deep,
        # sequential tail-stitching would fail here
        base = [f"sentence {i} of the document" for i in range(1, 41)]
        frames = ["\n".join(base[start : start + 15]) for start in range(0, 28, 3)]
        out = stitch_text(frames).splitlines()
        nonblank = [line for line in out if line.strip()]
        assert len(nonblank) == 40
        assert len(set(nonblank)) == 40


class TestLiveStitcher:
    def test_first_frame_feeds_interior_only(self):
        ls = LiveStitcher()
        frame = ["top1", "top2", "mid1", "mid2", "mid3", "mid4", "bot1", "bot2"]
        delta = ls.add_frame(frame)
        lines = delta.splitlines()
        # First 2 lines certain, last 2 held back
        assert lines == ["top1", "top2", "mid1", "mid2", "mid3", "mid4"]

    def test_second_frame_feeds_only_new(self):
        base = [f"line {i}" for i in range(1, 21)]
        ls = LiveStitcher()
        first = ls.add_frame(base[:15])
        assert "line 1" in first
        assert "line 13" in first  # 15 - 2 holdback
        assert "line 14" not in first

        second = ls.add_frame(base[12:])
        assert "line 13" not in second  # already fed
        assert "line 14" in second
        assert "line 18" in second
        assert "line 19" not in second  # holdback
        # No duplicates across feeds
        all_fed = (first + second).splitlines()
        assert len(all_fed) == len(set(all_fed))

    def test_edge_garbage_not_fed(self):
        ls = LiveStitcher()
        f1 = ["doc start", "a", "b", "c", "d", "e", "f", "g", "cut-off liX"]
        delta = ls.add_frame(f1)
        assert "cut-off liX" not in delta

    def test_empty_frame_returns_empty(self):
        ls = LiveStitcher()
        assert ls.add_frame([]) == ""

    def test_no_overlap_appends(self):
        ls = LiveStitcher()
        ls.add_frame(["a", "b", "c", "d", "e", "f"])
        d2 = ls.add_frame(["x", "y", "z", "w", "v", "u"])
        assert "x" in d2

    def test_flush_tail_returns_held_back_lines(self):
        base = [f"line {i}" for i in range(1, 16)]
        ls = LiveStitcher()
        first = ls.add_frame(base)  # feeds up to line 13
        assert "line 13" in first

        tail = ls.flush_tail()
        lines = tail.splitlines()
        # Bottom-edge + holdback lines are handed over on flush
        assert lines == ["line 14", "line 15"]
        assert ls.fed_chars == 15
        assert ls.flush_tail() == ""  # second flush is empty

    def test_flush_tail_short_doc_everything(self):
        ls = LiveStitcher()
        # Whole doc shorter than edge+holdback: nothing ever fed live
        assert ls.add_frame(["only", "line"]) == ""
        tail = ls.flush_tail()
        assert tail.splitlines() == ["only", "line"]

    def test_flush_after_empty_frames(self):
        ls = LiveStitcher()
        assert ls.flush_tail() == ""  # no frames at all
        ls.add_frame([])
        assert ls.flush_tail() == ""
