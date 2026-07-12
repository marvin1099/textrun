"""Text deduplication and stitching across OCR frames."""

from __future__ import annotations

import logging
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)


def deduplicate_lines(existing: list[str], new_lines: list[str]) -> list[str]:
    """Merge new OCR lines into existing lines, removing duplicates.

    Uses SequenceMatcher to find overlapping content between
    the tail of existing lines and the head of new lines.

    Args:
        existing: Lines collected so far.
        new_lines: New lines from the latest OCR frame.

    Returns:
        Merged list of lines.
    """
    if not existing:
        return new_lines
    if not new_lines:
        return existing

    overlap = find_overlap(existing, new_lines)

    if overlap > 0:
        logger.debug("Found %d overlapping lines", overlap)
        return existing + new_lines[overlap:]

    if existing and new_lines:
        last_existing = existing[-1]
        first_new = new_lines[0]
        ratio = SequenceMatcher(None, last_existing, first_new).ratio()
        if ratio > 0.8:
            logger.debug(
                "First new line (%.2f%% match) similar to last existing, skipping",
                ratio * 100,
            )
            return existing + new_lines[1:]

    return existing + new_lines


def find_overlap(lines_a: list[str], lines_b: list[str], min_match: float = 0.6) -> int:
    """Find how many lines from the end of lines_a overlap with the start of lines_b.

    Returns the number of lines in lines_b that are duplicates of lines_a's tail.
    """
    if not lines_a or not lines_b:
        return 0

    max_check = min(len(lines_a), len(lines_b))
    best_overlap = 0

    for i in range(1, max_check + 1):
        a_tail = lines_a[-i:]
        b_head = lines_b[:i]

        matches = 0
        for a_line, b_line in zip(a_tail, b_head):
            ratio = SequenceMatcher(None, a_line.strip(), b_line.strip()).ratio()
            if ratio > min_match:
                matches += 1

        if matches == i and i > best_overlap:
            best_overlap = i

    return best_overlap


def stitch_text(frames: list[str]) -> str:
    """Stitch multiple OCR text frames into a single document.

    Args:
        frames: List of text strings, one per captured frame.

    Returns:
        Deduplicated, stitched text.
    """
    all_lines: list[str] = []

    for frame in frames:
        lines = frame.splitlines()
        all_lines = deduplicate_lines(all_lines, lines)

    return "\n".join(all_lines)
