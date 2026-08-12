"""Audio playback backend orchestrator."""

from __future__ import annotations

import logging
from typing import Any

from textrun.runner import BackendResult, run_chain

logger = logging.getLogger(__name__)


def play(
    config: dict[str, Any],
    context: dict[str, Any],
    skip: set[str] | None = None,
) -> BackendResult:
    """Play an audio file using the configured backend chain.

    Args:
        config: The 'audio' section from the profile config.
        context: Runtime context with audio_path, etc.
        skip: Optional set of backend names to skip (failed earlier in this run).

    Returns:
        BackendResult indicating success/failure.
    """
    chain = config.get("chain", [])
    backends = config.get("backends", {})

    if not chain:
        return BackendResult(success=False, error="No audio backends configured")

    return run_chain(chain, backends, context, skip)
