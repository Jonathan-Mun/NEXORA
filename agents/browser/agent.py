"""Point d'entrée indépendant du module agent « browser » (v2)."""
from __future__ import annotations

from typing import Any

from pilote.agents.browser import parse_browser_input, plan_browser_action
from pilote.agents.contracts import AgentRequest, AgentResponse


class BrowserModule:
    name = "browser"
    model_role = "browser"

    def run(self, req: AgentRequest, gateway: Any = None, driver: Any = None) -> AgentResponse:
        action, params = parse_browser_input(req.text, req.context)
        plan = plan_browser_action(action, params, original_text=req.text)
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
        if plan.get("blocked"):
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="blocked",
                claimed_by_agent=plan,
                verified_by_system=True,
                objective_reached=False,
                error=plan.get("error"),
            )
        if driver is not None and not plan["requires_confirmation"]:
            res = driver(plan)
            ok = str(res.get("status", "")).lower() in ("ok", "success")
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="success" if ok else "failed",
                claimed_by_agent={**plan, "dry_run": False, "executed": ok, "driver_result": res},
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
