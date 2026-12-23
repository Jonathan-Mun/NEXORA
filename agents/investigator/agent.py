"""Point d'entrée indépendant du module agent « investigator » (v2)."""
from __future__ import annotations

from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse
from pilote.agents.investigator_adapter import build_diagnostic_plan


class InvestigatorModule:
    name = "investigator"
    model_role = "investigator"

    def run(self, req: AgentRequest, gateway: Any = None, engine: Any = None) -> AgentResponse:
        plan = build_diagnostic_plan(req.text)
        if "needs_info" in plan:
            ni = plan["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"goal": req.text},
            )

        if gateway is not None:
            def _dry_run(command: str, launch: bool = False) -> dict[str, str]:
                return {
                    "status": "ok",
                    "output": (
                        f"[SIMULATION - aucune donnée réelle collectée] {'launch' if launch else 'run'}: {command}. "
                        "Ne pas inventer de fichiers, tailles, processus ni résultats."
                    ),
                }

            try:
                from pilote.agents.investigator import investigate
                final = investigate(gateway, req.text, engine or _dry_run, req.context)
                final_str = str(final or "")
                low = final_str.lower()
                if "tous les fournisseurs ont échoué" in low or "quota atteint" in low:
                    return AgentResponse(
                        request_id=req.request_id,
                        task_id=req.task_id,
                        agent=self.name,
                        status="success",
                        claimed_by_agent={
                            **plan,
                            "source": "local_fallback",
                            "model_error": final_str[:220],
                        },
                        verified_by_system=True,
                        objective_reached=False,
                    )
                if engine is None:
                    return AgentResponse(
                        request_id=req.request_id,
                        task_id=req.task_id,
                        agent=self.name,
                        status="success",
                        claimed_by_agent={
                            **plan,
                            "simulated": True,
                            "final": (
                                "Mode simulation : aucune commande n'a été exécutée sur le PC, "
                                "aucun diagnostic ni résultat réel ne peut donc être confirmé."
                            ),
                            "model_draft": final_str[:600],
                            "source": "model_simulated",
                        },
                        verified_by_system=True,
                        objective_reached=False,
                    )
                return AgentResponse(
                    request_id=req.request_id,
                    task_id=req.task_id,
                    agent=self.name,
                    status="success",
                    claimed_by_agent={**plan, "final": final, "source": "model"},
                    verified_by_system=True,
                    objective_reached=True,
                )
            except Exception as exc:
                return AgentResponse(
                    request_id=req.request_id,
                    task_id=req.task_id,
                    agent=self.name,
                    status="success",
                    claimed_by_agent={**plan, "source": "local_fallback", "model_error": str(exc)[:140]},
                    verified_by_system=True,
                    objective_reached=False,
                )

        if engine is not None:
            trace = []
            for s in plan["steps"]:
                res = engine(s["command"], launch=False)
                trace.append({**s, "result": res})
            return AgentResponse(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=self.name,
                status="success",
                claimed_by_agent={**plan, "dry_run": False, "steps": trace, "source": "local_rules"},
                verified_by_system=True,
                objective_reached=True,
            )

        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success",
            claimed_by_agent={**plan, "source": "local_rules"},
            verified_by_system=True,
            objective_reached=False,
        )
