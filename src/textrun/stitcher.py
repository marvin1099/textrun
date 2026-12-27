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

    matcher = SequenceMatcher(None, _normalized(prev), _normalized(cur), autojunk=False)
    best: tuple[int, int, int] | None = None  # (a, b, size)
    for m in matcher.get_matching_blocks():
        if m.size == 0:
            continue
        if best is None or m.size > best[2] or (m.size == best[2] and m.a > best[0]):
            best = (m.a, m.b, m.size)

    if best is None:
        return None
    a, b, size = best
    min_size = max(min_abs, round(min(len(prev), len(cur)) * min_fraction))
    if size < min_size:
        return None
    return a - b


def stitch_frames(
    frames: list[list[str]],
    edge_lines: int = 2,
    *,
    confirmed_rows: list[str] | None = None,
) -> list[str]:
    """Align all frames on a shared document timeline and merge them.

    Each frame's start position is computed by chaining pairwise offsets
    between consecutive frames. This handles deep overlaps where a new
    frame reaches back into content that was already deduplicated away
    from the accumulated tail (common with small scroll steps).

    The top/bottom ``edge_lines`` of each frame are often cut off mid-line
    and OCR to garbage. They are treated as weak evidence: interior lines
    fill document slots first, and edge lines only fill slots no frame saw
    cleanly (e.g. the true start/end of the document).
    Confirmed rows from live reading take priority, keeping its cursor stable.
    """
    if not frames:
        return []

    frames = [_attach_blank_rows(frame) for frame in frames]
    positions: list[int] = [0]
    for i in range(1, len(frames)):
        offset = find_frame_offset(frames[i - 1], frames[i])
        if offset is not None and 0 <= offset <= len(frames[i - 1]):
            logger.info(
                "Frames %d->%d: offset %d (%d new lines)",
                i,
                i + 1,
                offset,
                len(frames[i]) - len(frames[i - 1]) + offset,
            )
            positions.append(positions[i - 1] + offset)
        else:
            logger.info("Frames %d->%d: no overlap, appending", i, i + 1)
            positions.append(positions[i - 1] + len(frames[i - 1]))

    total = max(positions[i] + len(frames[i]) for i in range(len(frames)))
    doc: list[str | None] = [None] * total

    def is_strong(frame: list[str], k: int) -> bool:
        if len(frame) <= edge_lines * 2:
            return False
        return edge_lines <= k < len(frame) - edge_lines

    # Fill slots from interior (strong) lines first, then edge (weak) lines,
    # so cut-off text never displaces a cleanly captured version.
    for strong_pass in (True, False):
        for i, frame in enumerate(frames):
            for k, line in enumerate(frame):
                if is_strong(frame, k) != strong_pass:
                    continue
                idx = positions[i] + k
                existing = doc[idx]
                if existing is None or (not existing.strip() and line.strip()):
                    doc[idx] = line
                else:
                    doc[idx] = _merge_spacing(existing, line)

    if confirmed_rows:
        doc[: len(confirmed_rows)] = confirmed_rows
    return [row for line in doc for row in (line or "").split("\n")]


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
        self.frames: list[list[str]] = []
        self.positions: list[int] = [0]
        self.fed = 0
        self.doc: list[str | None] = []

    def _is_strong(self, frame_index: int, k: int, n: int) -> bool:
        # Bottom edge always unsure; top edge unsure except on frame 0
        return k < n - self.edge_lines and (frame_index == 0 or k >= self.edge_lines)

    def add_frame(self, lines: list[str]) -> str:
        """Add a captured frame, return newly confirmed text ('' if none)."""
        if not lines:
            return ""
        lines = _attach_blank_rows(lines)
        if self.frames:
            offset = find_frame_offset(self.frames[-1], lines)
            if offset is not None and 0 <= offset <= len(self.frames[-1]):
                self.positions.append(self.positions[-1] + offset)
            else:
                logger.info("Live: no overlap, appending frame")
                self.positions.append(self.positions[-1] + len(self.frames[-1]))
        self.frames.append(lines)

        total = max(self.positions[i] + len(f) for i, f in enumerate(self.frames))
        doc: list[str | None] = [None] * total
        strong = [False] * total

        def fill(frame_index: int, want_strong: bool) -> None:
            frame = self.frames[frame_index]
            for k, line in enumerate(frame):
                if self._is_strong(frame_index, k, len(frame)) != want_strong:
                    continue
                idx = self.positions[frame_index] + k
                existing = doc[idx]
                if existing is None or (
                    want_strong and line.strip() and not existing.strip()
                ):
                    doc[idx] = line
                    if want_strong:
                        strong[idx] = True
                else:
                    doc[idx] = _merge_spacing(existing, line)

        for i in range(len(self.frames)):
            fill(i, True)
        for i in range(len(self.frames)):
            fill(i, False)

        # A later frame may improve the tail, but must not shift reader rows
        # that have already been published (including their section spacing).
        doc[: self.fed] = self.doc[: self.fed]
        self.doc = doc

        # Only hand out up to the last strongly-captured line, minus holdback
        safe_end = len(doc) - self.holdback
        while safe_end > 0 and not strong[safe_end - 1]:
            safe_end -= 1
        safe_end = max(safe_end, self.fed)

        delta_lines = [
            line if line is not None else "" for line in doc[self.fed : safe_end]
        ]
        self.fed = safe_end
        if not delta_lines:
            return ""
        return "\n".join(delta_lines) + "\n"

    def final_text(self) -> str:
        """Stitch the remaining rows without changing the published prefix."""
        confirmed = [row or "" for row in self.doc[: self.fed]]
        return "\n".join(
            stitch_frames(self.frames, self.edge_lines, confirmed_rows=confirmed)
        )

    @property
    def fed_chars(self) -> int:
        return self.fed

    def flush_tail(self) -> str:
        """Return all not-yet-confirmed text, including held-back lines.

        Called when capture ends: edges and holdback no longer need
        protection because no further frame will correct them.
        """
        doc = getattr(self, "doc", None) or []
        delta_lines = [line if line is not None else "" for line in doc[self.fed :]]
        self.fed = len(doc)
        if not any(line.strip() for line in delta_lines):
            return ""
        return "\n".join(delta_lines) + "\n"
