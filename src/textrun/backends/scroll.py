"""Scroll backend orchestrator."""

from __future__ import annotations

import logging
from typing import Any

from textrun.runner import BackendResult, run_chain

logger = logging.getLogger(__name__)


def scroll(config: dict[str, Any], context: dict[str, Any]) -> BackendResult:
    """Scroll down using the configured backend chain.

    Args:
        config: The 'scroll' section from the profile config.
        context: Runtime context with scroll_amount, etc.

    Returns:
        BackendResult indicating success/failure.
    """
    chain = config.get("chain", [])
    backends = config.get("backends", {})

    if not chain:
        return BackendResult(success=False, error="No scroll backends configured")

    return run_chain(chain, backends, context)
