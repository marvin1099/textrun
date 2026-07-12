"""Text deduplication and stitching across OCR frames."""

from __future__ import annotations

import logging
from difflib import SequenceMatcher

logger = logging.getLogger(__name__)


def deduplicate_lines(existing: list[str], new_lines: list[str]) -> list[str]:
    """Merge new OCR lines into existing lines, removing duplicates.

    Finds overlapping content between the tail of existing lines
    and the head of new lines, then appends only the non-overlapping part.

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

    return existing + new_lines


def _lines_match(a: str, b: str, threshold: float = 0.9) -> bool:
    """Check if two lines are close enough to be considered the same."""
    a_s, b_s = a.strip(), b.strip()
    if a_s == b_s:
        return True
    if not a_s or not b_s:
        return False
    return SequenceMatcher(None, a_s, b_s).ratio() > threshold


def find_overlap(lines_a: list[str], lines_b: list[str], min_match: float = 0.9) -> int:
    """Find how many lines from the end of lines_a overlap with the start of lines_b.

    Checks from largest possible overlap downward and returns the first
    (largest) overlap where all paired lines match.
    """
    if not lines_a or not lines_b:
        return 0

    max_check = min(len(lines_a), len(lines_b))

    for i in range(max_check, 0, -1):
        a_tail = lines_a[-i:]
        b_head = lines_b[:i]
        if all(_lines_match(a, b, min_match) for a, b in zip(a_tail, b_head)):
            return i

    return 0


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
