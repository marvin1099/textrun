"""TTS backend orchestrator."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from textrun.runner import BackendResult, run_chain

logger = logging.getLogger(__name__)


def synthesize(
    config: dict[str, Any],
    context: dict[str, Any],
    skip: set[str] | None = None,
) -> BackendResult:
    """Convert text to speech using the configured backend chain.

    Args:
        config: The 'tts' section from the profile config.
        context: Runtime context with text, output_path, etc.
        skip: Optional set of backend names to skip (failed earlier in this run).

    Returns:
        BackendResult with output containing the audio file path.
    """
    chain = config.get("chain", [])
    backends = config.get("backends", {})

    if not chain:
        return BackendResult(success=False, error="No TTS backends configured")

    output_path = context.get("tts_output_path", "/tmp/textrun/tts_output.wav")
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    ctx = {
        **context,
        "output_path": output_path,
        "stdin_text": context.get("text", ""),
    }
    result = run_chain(chain, backends, ctx, skip)

    if result.success and not result.output and not result.direct_audio:
        result.output = output_path

    return result
