"""Result Processor : distingue résultat déclaré, résultat vérifié et objectif atteint."""
from __future__ import annotations

from typing import Any


def normalize_result(
    request_id: str,
    task_id: str,
    agent: str,
    status: str,
    claimed_by_agent: dict[str, Any],
    verified_by_system: bool = False,
    objective_reached: bool = False,
    error: str | None = None,
) -> dict[str, Any]:
    allowed = {"success", "failed", "blocked", "cancelled"}
    safe_status = status if status in allowed else "failed"
    return {
        "request_id": request_id,
        "task_id": task_id,
        "agent": agent,
        "status": safe_status,
        "claimed_by_agent": claimed_by_agent,
        "verified_by_system": bool(verified_by_system),
        "objective_reached": bool(objective_reached) if verified_by_system else False,
        "error": error,
    }
