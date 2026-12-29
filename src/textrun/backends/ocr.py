"""OCR backend orchestrator."""

from __future__ import annotations

import logging
from typing import Any

from textrun.runner import BackendResult, run_chain

logger = logging.getLogger(__name__)


def extract_text(
    config: dict[str, Any],
    context: dict[str, Any],
    skip: set[str] | None = None,
) -> BackendResult:
    """Extract text from an image using the configured backend chain.

    Args:
        config: The 'ocr' section from the profile config.
        context: Runtime context with image_path, language, etc.
        skip: Optional set of backend names to skip (failed earlier in this run).

    Returns:
        BackendResult with output containing extracted text.
    """
    chain = config.get("chain", [])
    backends = config.get("backends", {})

    if not chain:
        return BackendResult(success=False, error="No OCR backends configured")

    layout = config.get("layout", True)
    # Both Tesseract modes repair split rows, with separate text formatting.
    backends = {
        name: {
            **backend,
            "library": "textrun.ocr_layout",
            "function": "tesseract_layout" if layout else "tesseract_plain",
        }
        if (
            backend.get("type") == "library"
            and backend.get("library") == "pytesseract"
            and backend.get("function") == "image_to_string"
        )
        else backend
        for name, backend in backends.items()
    }
    return run_chain(chain, backends, {**context, "ocr_layout": layout}, skip)
