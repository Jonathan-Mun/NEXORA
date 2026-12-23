"""Execution Manager Phase 3 : validation, permissions, dépendances et reprises bornées."""
from __future__ import annotations

from typing import Any

from pilote.integrations.contracts import (
    IntegrationResult,
    IntegrationTask,
    evaluate_permission,
)
from pilote.integrations.registry import IntegrationRegistry


class ExecutionManager:
    """Orchestre les tâches structurées produites par le Planner."""

    def __init__(
        self,
        registry: IntegrationRegistry,
        *,
        max_retries: int = 1,
        auto_allow_moderate: bool = True,
    ) -> None:
        self.registry = registry
        self.max_retries = max(0, min(int(max_retries), 2))
        self.auto_allow_moderate = auto_allow_moderate

    def validate_task(self, task: IntegrationTask) -> tuple[bool, str]:
        cap = self.registry.get_capability(task.capability_id())
        if cap is None:
            return False, f"Capacité inconnue ou non enregistrée : « {task.capability_id()} »."
        missing = [p for p in cap.required_params if task.params.get(p) in (None, "")]
        if missing:
            return False, f"Paramètre(s) manquant(s) pour « {cap.id} » : {', '.join(missing)}."
        return True, ""

    def execute_task(self, task: IntegrationTask) -> IntegrationResult:
        cap = self.registry.get_capability(task.capability_id())
        engine = self.registry.get_engine(task.engine)
        if cap is None or engine is None:
            return IntegrationResult.fail(
                task.engine,
                "unknown_capability",
                f"Capacité inconnue : « {task.capability_id()} ».",
                verification_result="rejected",
            )

        ok, err_msg = self.validate_task(task)
        if not ok:
            return IntegrationResult.fail(
                task.engine,
                "missing_params",
                err_msg,
                status="needs_info",
                verification_result="rejected",
            )

        perm = evaluate_permission(cap, task, auto_allow_moderate=self.auto_allow_moderate)
        if perm["decision"] == "block":
            return IntegrationResult.fail(
                task.engine,
                "permission_blocked",
                perm["reason"],
                status="blocked",
                verification_result="blocked_by_guard",
            )
        if perm["decision"] == "confirm":
            return IntegrationResult(
                status="pending",
                source=task.engine,
                data={"capability": cap.id, "params": dict(task.params), "risk_level": perm["risk_level"]},
                error={"code": "confirmation_required", "message": perm["reason"], "recoverable": True},
                requires_confirmation=True,
                verification={"performed": True, "result": "awaiting_user_confirmation"},
            )

        # Reprise bornée uniquement si l'opération est idempotente ET l'erreur est récupérable
        attempts = 1 + (self.max_retries if cap.idempotent else 0)
        last_res: IntegrationResult | None = None
        for _ in range(attempts):
            try:
                res = engine.execute(task)
            except Exception as exc:
                res = IntegrationResult.fail(
                    task.engine,
                    "engine_exception",
                    str(exc)[:200],
                    recoverable=False,
                    verification_result="exception",
                )
            last_res = res
            if res.status == "success":
                return res
            if not (cap.idempotent and res.error and res.error.get("recoverable")):
                return res
        return last_res or IntegrationResult.fail(task.engine, "unknown", "Aucun résultat retourné.")

    def execute_plan(
        self,
        tasks: list[IntegrationTask],
        *,
        completed_ids: set[str] | None = None,
    ) -> dict[str, Any]:
        """Exécute une liste de tâches en respectant depends_on et s'arrête sur confirmation."""
        already_done = set(completed_ids or ())
        results: dict[str, IntegrationResult] = {}
        ordered_out: list[dict[str, Any]] = []
        pending_task: IntegrationTask | None = None
        remaining: list[IntegrationTask] = []

        for idx, task in enumerate(tasks):
            unmet = [
                d
                for d in task.depends_on
                if d not in already_done and (d not in results or results[d].status != "success")
            ]
            if unmet:
                res = IntegrationResult.fail(
                    task.engine,
                    "dependency_unmet",
                    f"Dépendance non satisfaite : {', '.join(unmet)}",
                    status="blocked",
                    verification_result="skipped_dependency",
                )
                results[task.task_id] = res
                ordered_out.append({"task_id": task.task_id, "capability": task.capability_id(), **res.to_dict()})
                continue

            res = self.execute_task(task)
            results[task.task_id] = res
            ordered_out.append({"task_id": task.task_id, "capability": task.capability_id(), **res.to_dict()})
            if res.status == "pending" and res.requires_confirmation:
                pending_task = task
                remaining = list(tasks[idx + 1 :])
                break

        overall = "success"
        if pending_task is not None:
            overall = "pending"
        elif any(r.status == "error" for r in results.values()):
            overall = "error"
        elif any(r.status == "needs_info" for r in results.values()):
            overall = "needs_info"
        elif results and all(r.status == "blocked" for r in results.values()):
            overall = "blocked"

        return {
            "status": overall,
            "results": ordered_out,
            "pending_task": pending_task.to_dict() if pending_task else None,
            "remaining_tasks": [t.to_dict() for t in remaining],
        }
