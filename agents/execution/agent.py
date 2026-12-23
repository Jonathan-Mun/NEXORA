"""Point d'entrée indépendant du module agent « execution » (v2)."""
from __future__ import annotations

from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse
from pilote.agents.execution_adapter import parse_execution_input, plan_execution


class ExecutionModule:
    name = "execution"
    model_role = "execution"

    def run(self, req: AgentRequest, gateway: Any = None, engine: Any = None) -> AgentResponse:
        action, params = parse_execution_input(req.text, req.context)
        plan = plan_execution(action, params, req.context, original_text=req.text)
        if "needs_info" in plan:
            ni = plan["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"action": action, "params": params},
            )

        if plan["blocked"]:
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="blocked",
                claimed_by_agent=plan,
                verified_by_system=True,
                objective_reached=False,
                error=plan.get("reason") or "Commande bloquée par le pré-Garde local (déléguée à pilote-guard en production).",
            )

        if engine is not None and not plan["requires_confirmation"] and plan["action"] != "write_file":
            res = engine(plan["command"], launch=plan["launch"])
            ok = str(res.get("status", "")).lower() in ("ok", "success")
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="success" if ok else "failed",
                claimed_by_agent={**plan, "dry_run": False, "executed": ok, "engine_result": res},
                verified_by_system=True,
                objective_reached=ok,
                error=res.get("error") if not ok else None,
            )

        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success",
            claimed_by_agent=plan,
            verified_by_system=True,
            objective_reached=False,
        )
