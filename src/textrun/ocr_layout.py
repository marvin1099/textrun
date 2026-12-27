"""Rebuild visual text rows and section breaks from Tesseract word boxes."""

from __future__ import annotations

import csv
import logging
import re
from dataclasses import dataclass
from statistics import median, median_low
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Line:
    paragraph: tuple[str, str, str]
    text: str
    left: int
    top: int
    right: int
    bottom: int


def tesseract_layout(
    image: Any,
    lang: str | None = None,
    config: str = "",
    nice: int = 0,
    output_type: str = "string",
    timeout: float = 0,
) -> str:
    """Recognize rows, retrying automatic segmentation if it split a column."""
    import pytesseract

    def recognize(options: str) -> list[_Line]:
        return _read_lines(
            pytesseract.image_to_data(
                image=image,
                lang=lang,
                config=options,
                nice=nice,
                output_type=output_type,
                timeout=timeout,
            )
        )

    lines = recognize(config)
    if not re.search(r"(?:^|\s)--?psm(?:[=\s]|$)", config):
        fragments = _split_rows(lines)
        if fragments >= 3:
            try:
                retry = recognize(f"{config} --psm 6".strip())
            except RuntimeError as exc:
                logger.debug("Tesseract single-block retry failed: %s", exc)
            else:
                if (
                    len(retry) >= (len(lines) - fragments) * 0.7
                    and _split_rows(retry) < fragments
                ):
                    logger.debug(
                        "Repaired %d split OCR rows with Tesseract PSM 6", fragments
                    )
                    lines = retry
    return _format_lines(lines)


def _read_lines(tsv: str) -> list[_Line]:
    rows = csv.DictReader(tsv.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    lines: dict[tuple[str, str, str, str], list[tuple[str, int, int, int, int]]] = {}
    for row in rows:
        word = row["text"].strip()
        if row["level"] != "5" or not word:
            continue
        key = row["page_num"], row["block_num"], row["par_num"], row["line_num"]
        left, top = int(row["left"]), int(row["top"])
        width, height = int(row["width"]), int(row["height"])
        lines.setdefault(key, []).append((word, left, top, left + width, top + height))

    visual_rows = []
    for (page, block, paragraph, _), boxes in lines.items():
        words, left, top, right, bottom = zip(*boxes)
        visual_rows.append(
            _Line(
                (page, block, paragraph),
                " ".join(words),
                min(left),
                min(top),
                max(right),
                max(bottom),
            )
        )
    return visual_rows


def _split_rows(lines: list[_Line]) -> int:
    """Count short left-hand fragments paired with a close row in another block."""
    split = 0
    for left in lines:
        height = left.bottom - left.top
        if len(left.text) > 4 or height <= 0:
            continue
        if any(
            right.paragraph[:2] != left.paragraph[:2]
            and right.paragraph[0] == left.paragraph[0]
            and len(right.text) >= len(left.text)
            and 0 <= right.left - left.right <= 0.6 * height
            and min(left.bottom, right.bottom) - max(left.top, right.top) >= 0.7 * height
            for right in lines
        ):
            split += 1
    return split


def text_from_tsv(tsv: str) -> str:
    """Keep OCR reading order and infer blank rows from relative spacing."""
    return _format_lines(_read_lines(tsv))


def _format_lines(visual_rows: list[_Line]) -> str:
    if not visual_rows:
        return ""

    height = median(row.bottom - row.top for row in visual_rows)
    neighbors = list(zip(visual_rows, visual_rows[1:]))
    ordinary_gaps = [
        row.top - previous.bottom
        for previous, row in neighbors
        if (
            row.paragraph == previous.paragraph
            and 0 <= row.top - previous.bottom <= 2 * height
        )
    ]
    typical_gap = median_low(ordinary_gaps) if ordinary_gaps else height / 2
    gap_threshold = max(height, typical_gap + height * 0.6)

    text = [visual_rows[0].text]
    for previous, row in neighbors:
        gap = row.top - previous.bottom
        new_paragraph = row.paragraph != previous.paragraph
        indented = row.left - previous.left >= height
        different_column = (
            row.paragraph[:2] != previous.paragraph[:2]
            and row.top <= previous.top
            and (row.left >= previous.right or row.right <= previous.left)
        )
        if (
            gap >= gap_threshold
            or (new_paragraph and indented and gap >= typical_gap / 2)
            or different_column
            or row.paragraph[0] != previous.paragraph[0]
        ):
            text.append("")
        text.append(row.text)
    return "\n".join(text)
