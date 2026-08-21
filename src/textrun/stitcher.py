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
        logger.info("Merging frame: %d overlapping lines dropped", overlap)
        return existing + new_lines[overlap:]

    logger.info(
        "Merging frame: no overlap found, appending all %d lines", len(new_lines)
    )
    return existing + new_lines

    return existing + new_lines


def _normalize(line: str) -> str:
    """Normalize a line for comparison (strip, collapse whitespace)."""
    return " ".join(line.split())


def _lines_match(a: str, b: str, threshold: float = 0.9) -> bool:
    """Check if two lines are close enough to be considered the same."""
    a_s, b_s = _normalize(a), _normalize(b)
    if a_s == b_s:
        return True
    if not a_s or not b_s:
        return False
    return SequenceMatcher(None, a_s, b_s).ratio() > threshold


def _overlap_score(a_tail: list[str], b_head: list[str], min_match: float) -> float:
    """Weighted match score between a_tail and b_head (0.0 to 1.0).

    Exact matches (after normalization) count fully; fuzzy matches count
    half. This keeps true alignments ahead of shifted alignments of
    repetitive text, where lines look similar at any offset.
    """
    if not a_tail:
        return 0.0
    score = 0.0
    for a, b in zip(a_tail, b_head):
        a_s, b_s = _normalize(a), _normalize(b)
        if a_s == b_s:
            score += 1.0
        elif a_s and b_s and SequenceMatcher(None, a_s, b_s).ratio() >= min_match:
            score += 0.5
    return score / len(a_tail)


def find_overlap(
    lines_a: list[str],
    lines_b: list[str],
    min_match: float = 0.9,
    min_fraction: float = 0.6,
) -> int:
    """Find how many lines from the end of lines_a overlap with the start of lines_b.

    Scores every candidate overlap size and returns the best-scoring one
    (largest wins ties). The weighted scoring plus fractional threshold
    tolerates OCR noise (misreads, merged/split lines, blank line
    differences) inside the overlap instead of rejecting it entirely.
    """
    if not lines_a or not lines_b:
        return 0

    max_check = min(len(lines_a), len(lines_b))
    best_i, best_score = 0, min_fraction

    for i in range(max_check, 0, -1):
        score = _overlap_score(lines_a[-i:], lines_b[:i], min_match)
        if score >= best_score:
            best_i, best_score = i, score

    if best_i:
        logger.debug("Overlap %d lines (score %.2f)", best_i, best_score)
    return best_i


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
