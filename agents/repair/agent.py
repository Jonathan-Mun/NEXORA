"""Point d'entrée indépendant du module agent « repair » (v2)."""
from __future__ import annotations

from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse
from pilote.agents.repair_adapter import diagnose_safely


class RepairModule:
    name = "repair"
    model_role = "repair"

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse:
        out = diagnose_safely(req.text, str(req.context.get("command", "")), gateway=gateway, context=req.context)
        if "needs_info" in out:
            ni = out["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"command": req.context.get("command", "")},
            )
        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success",
            claimed_by_agent=out,
            verified_by_system=True,
            objective_reached=False,
        )
