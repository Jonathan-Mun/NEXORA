"""Point d'entrée indépendant du module agent « classifier » (v2.2 modulaire)."""
from __future__ import annotations

from typing import Any

from pilote.agents.classifier import build_dispatch_plan, classify, detect_missing_info, route_to_module
from pilote.agents.contracts import AgentRequest, AgentResponse


class ClassifierModule:
    name = "classifier"
    model_role = "classifier"

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse:
        if gateway is None:
            from pilote.stubs.classifier import classify as stub_classify
            out = stub_classify(req.text, bool(req.context.get("pending_confirmation")))
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="success",
                claimed_by_agent={
                    **out,
                    "target_modules": route_to_module(out),
                    "dispatch": build_dispatch_plan(out),
                },
                verified_by_system=True,
            )

        out = classify(gateway, req.text, req.context)
        payload = {
            **out,
            "target_modules": route_to_module(out),
            "dispatch": build_dispatch_plan(out),
        }
        missing = detect_missing_info(out, req.text)
        if missing is not None:
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                question=missing["question"],
                missing_fields=missing["missing_fields"],
                resume_context=missing["resume_context"],
                claimed_by_agent=payload,
            )
        ok = out.get("kind") != "unclear" or "error" not in out
        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success" if ok else "failed",
            claimed_by_agent=payload,
            verified_by_system=ok,
            error=out.get("error"),
        )
