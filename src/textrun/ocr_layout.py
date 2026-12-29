"""Rebuild visual text rows and section breaks from OCR geometry."""

from __future__ import annotations

import csv
import logging
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from statistics import median, median_low
from typing import Any

logger = logging.getLogger(__name__)

_EXPLICIT_PSM = re.compile(r"(?:^|\s)--?psm(?:[=\s]|$)")


@dataclass(frozen=True)
class _Line:
    paragraph: tuple[str, str, str]
    text: str
    left: float
    top: float
    right: float
    bottom: float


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

    lines, _ = _repair_segmentation(recognize, config)
    return _format_lines(lines)


def tesseract_plain(
    image: Any,
    lang: str | None = None,
    config: str = "",
    nice: int = 0,
    output_type: str = "string",
    timeout: float = 0,
) -> str:
    """Keep Tesseract's native text output, repairing split rows if needed."""
    import pytesseract

    options = dict(image=image, lang=lang, nice=nice, timeout=timeout)
    text = pytesseract.image_to_string(**options, config=config, output_type=output_type)
    if not isinstance(text, str) or _EXPLICIT_PSM.search(config):
        return text

    # A column incorrectly split down the middle often leaves the same tiny
    # prefixes on separate lines. Only then pay for a geometry check.
    rows = (line.strip() for line in text.splitlines())
    short_rows = Counter(row for row in rows if row.isalnum() and len(row) <= 4)
    if max(short_rows.values(), default=0) < 3:
        return text

    def recognize(options_config: str) -> list[_Line]:
        return _read_lines(pytesseract.image_to_data(**options, config=options_config))

    try:
        _, repaired_config = _repair_segmentation(recognize, config)
        if repaired_config != config:
            return pytesseract.image_to_string(
                **options, config=repaired_config, output_type=output_type
            )
    except RuntimeError as exc:
        logger.debug("Could not verify or repair split plain OCR rows: %s", exc)
    return text


def _repair_segmentation(
    recognize: Callable[[str], list[_Line]], config: str
) -> tuple[list[_Line], str]:
    lines = recognize(config)
    if _EXPLICIT_PSM.search(config):
        return lines, config
    fragments = _split_rows(lines)
    if fragments < 3:
        return lines, config

    retry_config = f"{config} --psm 6".strip()
    try:
        retry = recognize(retry_config)
    except RuntimeError as exc:
        logger.debug("Tesseract single-block retry failed: %s", exc)
        return lines, config
    if len(retry) >= (len(lines) - fragments) * 0.7 and _split_rows(retry) < fragments:
        logger.debug("Repaired %d split OCR rows with Tesseract PSM 6", fragments)
        return retry, retry_config
    return lines, config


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


def text_from_boxes(boxed_lines: list[tuple[str, list[list[float]]]]) -> str:
    """Infer section breaks from line boxes in RapidOCR's reading order."""
    lines = []
    for text, box in boxed_lines:
        x, y = zip(*box)
        # RapidOCR does not assign block or paragraph IDs.
        lines.append(_Line(("", "", ""), text, min(x), min(y), max(x), max(y)))
    return _format_lines(lines)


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
