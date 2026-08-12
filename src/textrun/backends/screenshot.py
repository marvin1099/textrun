"""Screenshot backend orchestrator."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from textrun.runner import BackendResult, run_chain

logger = logging.getLogger(__name__)


def capture(
    config: dict[str, Any],
    context: dict[str, Any],
    skip: set[str] | None = None,
) -> BackendResult:
    """Capture a screenshot using the configured backend chain.

    Args:
        config: The 'screenshot' section from the profile config.
        context: Runtime context with output_path, etc.
        skip: Optional set of backend names to skip (failed earlier in this run).

    Returns:
        BackendResult with output containing the screenshot path.
    """
    chain = config.get("chain", [])
    backends = config.get("backends", {})

    if not chain:
        return BackendResult(success=False, error="No screenshot backends configured")

    output_path = context.get("output_path", "/tmp/textrun/screenshot.png")
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    ctx = {**context, "output_path": output_path}
    result = run_chain(chain, backends, ctx, skip)

    if result.success and not result.output:
        result.output = output_path

    return result
