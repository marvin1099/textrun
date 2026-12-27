"""Text deduplication and stitching across OCR frames."""

from __future__ import annotations

import logging
from difflib import Match, SequenceMatcher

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


def _normalized(lines: list[str]) -> list[str]:
    return [_normalize(line) for line in lines]


def _attach_blank_rows(lines: list[str]) -> list[str]:
    """Attach whitespace to the next text row so it cannot shift alignment."""
    rows: list[str] = []
    blanks: list[str] = []
    for line in lines:
        if not line.strip():
            blanks.append(line)
        else:
            rows.append("\n".join([*blanks, line]))
            blanks.clear()
    return rows + blanks


def _merge_spacing(row: str, other: str) -> str:
    """Keep a break seen in either frame when both agree on the row's text."""
    prefix, _, _ = other.rpartition("\n")
    if other.count("\n") > row.count("\n") and _lines_match(row, other):
        return prefix + "\n" + row.rsplit("\n", 1)[-1]
    return row


def find_frame_offset(
    prev: list[str], cur: list[str], min_fraction: float = 0.1, min_abs: int = 3
) -> int | None:
    """Find offset o where cur[k] corresponds to prev[o + k], else None.

    Uses the largest exact matching block of normalized lines, which
    (unlike positional pairing) tolerates inserted/dropped blank lines
    and other OCR instability between frames.
    """
    if not prev or not cur:
        return None

    min_size = max(min_abs, round(min(len(prev), len(cur)) * min_fraction))
    return _best_offset(_matching_blocks(prev, cur), min_size)


def _matching_blocks(prev: list[str], cur: list[str]) -> list[Match]:
    matcher = SequenceMatcher(None, _normalized(prev), _normalized(cur), autojunk=False)
    return [match for match in matcher.get_matching_blocks() if match.size]


def _best_offset(matches: list[Match], min_size: int) -> int | None:
    if not matches:
        return None
    best = max(matches, key=lambda match: (match.size, match.a))
    if best.size < min_size:
        return None
    return best.a - best.b


def _gapped_overlap(
    prev: list[str], cur: list[str], matches: list[Match], edge_lines: int
) -> bool:
    """Distinguish a changed row count inside the overlap from a stray match."""
    if len({match.a - match.b for match in matches}) < 2:
        return False
    first, last = matches[0], matches[-1]
    old_tail = len(prev) - last.a - last.size
    new_tail = len(cur) - last.b - last.size
    # A true scroll overlap reaches the old bottom and the new top. Require
    # several distinct anchors so repeated headings alone can't justify a cut.
    edge_slack = edge_lines + 2
    anchors = {
        _normalize(row)
        for match in matches
        for row in prev[match.a : match.a + match.size]
        if row.strip()
    }
    return (
        first.a >= first.b
        and first.b <= edge_slack
        and old_tail <= edge_slack
        and new_tail >= old_tail
        and len(anchors) >= 3
        and any(match.size >= 2 for match in matches)
    )


def stitch_frames(
    frames: list[list[str]],
    edge_lines: int = 2,
    *,
    confirmed_rows: list[str] | None = None,
) -> list[str]:
    """Merge captured rows, favoring rows away from the screenshot edges."""
    stitcher = LiveStitcher(edge_lines=edge_lines)
    for frame in frames:
        if frame:
            stitcher._merge_frame(_attach_blank_rows(frame))
    doc = stitcher.doc
    if confirmed_rows:
        doc[: len(confirmed_rows)] = confirmed_rows
    return [row for line in doc for row in line.split("\n")]


def stitch_text(frames: list[str]) -> str:
    """Stitch multiple OCR text frames into a single document.

    Args:
        frames: List of text strings, one per captured frame.

    Returns:
        Deduplicated, stitched text.
    """
    return "\n".join(stitch_frames([f.splitlines() for f in frames]))


class LiveStitcher:
    """Incremental stitcher returning confirmed-stable text deltas.

    Feed frames as they are captured; after each frame it returns the
    text that is safe to speak: interior lines only (edges are often cut
    off), minus a holdback of the last lines which later frames may still
    correct. The first frame's top lines count as certain (true document
    start).
    """

    def __init__(self, edge_lines: int = 2, holdback: int = 2):
        self.edge_lines = edge_lines
        self.holdback = holdback
        self.fed = 0
        self.doc: list[str] = []
        self._strong: list[bool] = []
        self._previous: list[str] = []
        self._start = 0

    def add_frame(self, lines: list[str]) -> str:
        """Add a captured frame, return newly confirmed text ('' if none)."""
        if not lines:
            return ""
        self._merge_frame(_attach_blank_rows(lines))

        # Only hand out up to the last strongly-captured line, minus holdback
        safe_end = len(self.doc) - self.holdback
        while safe_end > self.fed and not self._strong[safe_end - 1]:
            safe_end -= 1
        delta_lines = self.doc[self.fed : safe_end]
        self.fed = max(self.fed, safe_end)
        if not delta_lines:
            return ""
        return "\n".join(delta_lines) + "\n"

    def _merge_frame(self, lines: list[str]) -> None:
        previous = self._previous
        start = len(self.doc)
        first_row = 0
        if previous:
            matches = _matching_blocks(previous, lines)
            if (
                self._start + len(previous) >= len(self.doc)
                and _gapped_overlap(previous, lines, matches, self.edge_lines)
            ):
                start, first_row = self._switch_at_anchor(lines, matches)
            else:
                minimum = max(3, round(min(len(previous), len(lines)) * 0.1))
                offset = _best_offset(matches, minimum)
                if offset is not None and 0 <= offset <= len(previous):
                    start = self._start + offset

        for row in range(first_row, len(lines)):
            index = start + row
            if index < self.fed:
                continue
            text = lines[row]
            strong = row < len(lines) - self.edge_lines and (
                not previous or row >= self.edge_lines
            )
            if index == len(self.doc):
                self.doc.append(text)
                self._strong.append(strong)
            elif (strong and not self._strong[index]) or not self.doc[index].strip():
                self.doc[index] = _merge_spacing(text, self.doc[index])
                self._strong[index] = strong
            else:
                self.doc[index] = _merge_spacing(self.doc[index], text)
        self._previous = lines
        self._start = start

    def _switch_at_anchor(self, lines: list[str], matches: list[Match]) -> tuple[int, int]:
        """Switch frames at a matching row when their overlap has unequal lengths."""
        keep_until = self.fed
        for left, right in zip(matches, matches[1:]):
            old_end, new_end = left.a + left.size, left.b + left.size
            if old_end == right.a or new_end != right.b:
                continue
            # The new frame may have omitted text outright. Retain the old
            # span unless those rows were folded into nearby recognized text.
            nearby = " ".join(_normalized(lines[max(0, new_end - 2) : new_end + 2]))
            if any(
                row and row not in nearby
                for row in _normalized(self._previous[old_end : right.a])
            ):
                keep_until = max(keep_until, self._start + right.a)

        anchors = [
            (self._start + match.a + i, match.b + i)
            for match in matches
            for i in range(match.size)
        ]
        old, new = next(
            (
                (old, new)
                for old, new in anchors
                if old + 1 >= keep_until and new + 1 >= self.edge_lines
            ),
            anchors[-1],
        )
        # Already-spoken rows are immutable. If the last anchor is in that
        # prefix, resume at the first unpublished row using its local offset.
        cut = max(old + 1, self.fed)
        del self.doc[cut:]
        del self._strong[cut:]
        start = old - new
        return start, cut - start

    def final_text(self) -> str:
        """Stitch the remaining rows without changing the published prefix."""
        return "\n".join(self.doc)

    @property
    def fed_chars(self) -> int:
        return self.fed

    def flush_tail(self) -> str:
        """Return all not-yet-confirmed text, including held-back lines.

        Called when capture ends: edges and holdback no longer need
        protection because no further frame will correct them.
        """
        delta_lines = self.doc[self.fed :]
        self.fed = len(self.doc)
        if not any(line.strip() for line in delta_lines):
            return ""
        return "\n".join(delta_lines) + "\n"
