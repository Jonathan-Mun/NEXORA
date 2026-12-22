"""Registre modulaire dynamique des agents NEXORA.
Découvre automatiquement chaque dossier agents/<nom>/manifest.json afin que
l'ajout d'un nouvel agent ne nécessite aucune modification des autres modules.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse
from pilote.config import ROOT


def discover_manifests() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    agents_dir = ROOT / "agents"
    if not agents_dir.is_dir():
        return out
    for manifest in sorted(agents_dir.glob("*/manifest.json")):
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("id"):
                out[str(data["id"])] = data
        except (OSError, ValueError):
            continue
    return out


def list_agents() -> list[str]:
    discovered = set(discover_manifests().keys())
    builtins = {"classifier", "execution", "investigator", "repair", "language", "vision", "browser"}
    return sorted(discovered | builtins)


def run_agent(
    agent_name: str,
    text: str,
    context: dict[str, Any] | None = None,
    gateway: Any = None,
    engine: Any = None,
    offline: bool = False,
) -> AgentResponse:
    req = AgentRequest(
        request_id=f"REQ-{uuid.uuid4().hex[:8].upper()}",
        task_id=f"TASK-{uuid.uuid4().hex[:8].upper()}",
        text=text,
        context=context or {},
    )

    if agent_name == "classifier":
        from pilote.agents.classifier import build_dispatch_plan, route_to_module
        if offline or gateway is None:
            from pilote.stubs.classifier import classify as stub_classify
            out = stub_classify(req.text, bool(req.context.get("pending_confirmation")))
            payload = {**out, "target_modules": route_to_module(out), "dispatch": build_dispatch_plan(out)}
            return AgentResponse(req.request_id, req.task_id, agent_name, "success", payload, verified_by_system=True)
        from pilote.agents.classifier import classify, detect_missing_info
        out = classify(gateway, req.text, req.context)
        payload = {**out, "target_modules": route_to_module(out), "dispatch": build_dispatch_plan(out)}
        missing = detect_missing_info(out, req.text)
        if missing is not None:
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=agent_name,
                question=missing["question"],
                missing_fields=missing["missing_fields"],
                resume_context=missing["resume_context"],
                claimed_by_agent=payload,
            )
        ok = out.get("kind") != "unclear" or "error" not in out
        return AgentResponse(
            req.request_id,
            req.task_id,
            agent_name,
            "success" if ok else "failed",
            payload,
            verified_by_system=ok,
            error=out.get("error"),
        )

    if agent_name == "execution":
        from pilote.agents.execution_adapter import parse_execution_input, plan_execution
        action, params = parse_execution_input(req.text, req.context)
        plan = plan_execution(action, params, req.context, original_text=req.text)
        if "needs_info" in plan:
            ni = plan["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=agent_name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"action": action, "params": params},
            )
        if plan["blocked"]:
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "blocked",
                plan,
                verified_by_system=True,
                objective_reached=False,
                error=plan.get("reason") or "Commande bloquée par le pré-Garde local (déléguée à pilote-guard en production).",
            )
        if engine is not None and not plan["requires_confirmation"] and plan["action"] != "write_file":
            res = engine(plan["command"], launch=plan["launch"])
            ok = str(res.get("status", "")).lower() in ("ok", "success")
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "success" if ok else "failed",
                {**plan, "dry_run": False, "executed": ok, "engine_result": res},
                verified_by_system=True,
                objective_reached=ok,
                error=res.get("error") if not ok else None,
            )
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", plan, verified_by_system=True)

    if agent_name == "repair":
        from pilote.agents.repair_adapter import diagnose_safely
        active_gw = None if offline else gateway
        out = diagnose_safely(req.text, str(req.context.get("command", "")), gateway=active_gw, context=req.context)
        if "needs_info" in out:
            ni = out["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=agent_name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"command": req.context.get("command", "")},
            )
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", out, verified_by_system=True)

    if agent_name == "language":
        if offline or gateway is None:
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "success",
                {"text": "[mode offline] Agent langage prêt. Relancez sans --offline pour appeler le modèle."},
                verified_by_system=True,
            )
        from pilote.agents.language import answer
        reply = answer(
            gateway,
            req.text,
            req.context.get("history", []),
            recent=req.context.get("recent", []),
            verified_results=req.context.get("verified_results"),
        )
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", {"text": reply}, verified_by_system=True)

    if agent_name == "vision":
        from pilote.agents.vision import plan_vision_rois
        out = plan_vision_rois(req.request_id, req.text, req.context)
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", out, verified_by_system=True)

    if agent_name == "browser":
        from pilote.agents.browser import parse_browser_input, plan_browser_action
        action, params = parse_browser_input(req.text, req.context)
        plan = plan_browser_action(action, params, original_text=req.text)
        if "needs_info" in plan:
            ni = plan["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=agent_name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"action": action, "params": params},
            )
        if plan.get("blocked"):
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "blocked",
                plan,
                verified_by_system=True,
                objective_reached=False,
                error=plan.get("error"),
            )
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", plan, verified_by_system=True)

    if agent_name == "investigator":
        from pilote.agents.investigator_adapter import build_diagnostic_plan
        plan = build_diagnostic_plan(req.text)
        if "needs_info" in plan:
            ni = plan["needs_info"]
            return AgentResponse.ask_user(
                request_id=req.request_id,
                task_id=req.task_id,
                agent=agent_name,
                question=ni["question"],
                missing_fields=ni["missing_fields"],
                resume_context=ni.get("resume_context"),
                claimed_by_agent={"goal": req.text},
            )
        if not offline and gateway is not None:
            from pilote.agents.investigator import investigate
            def dry_run(command: str, launch: bool = False) -> dict[str, str]:
                return {
                    "status": "ok",
                    "output": (
                        f"[SIMULATION - aucune donnée réelle collectée] {'launch' if launch else 'run'}: {command}. "
                        "Ne pas inventer de fichiers, tailles, processus ni résultats."
                    ),
                }
            try:
                final = investigate(gateway, req.text, engine or dry_run, req.context)
                final_str = str(final or "")
                low = final_str.lower()
                if "tous les fournisseurs ont échoué" in low or "quota atteint" in low:
                    return AgentResponse(
                        req.request_id,
                        req.task_id,
                        agent_name,
                        "success",
                        {**plan, "source": "local_fallback", "model_error": final_str[:220]},
                        verified_by_system=True,
                        objective_reached=False,
                    )
                if engine is None:
                    return AgentResponse(
                        req.request_id,
                        req.task_id,
                        agent_name,
                        "success",
                        {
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
                    req.request_id,
                    req.task_id,
                    agent_name,
                    "success",
                    {**plan, "final": final, "source": "model"},
                    verified_by_system=True,
                    objective_reached=True,
                )
            except Exception as exc:
                return AgentResponse(
                    req.request_id,
                    req.task_id,
                    agent_name,
                    "success",
                    {**plan, "source": "local_fallback", "model_error": str(exc)[:140]},
                    verified_by_system=True,
                )
        if engine is not None:
            trace = [{**s, "result": engine(s["command"], launch=False)} for s in plan["steps"]]
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "success",
                {**plan, "dry_run": False, "steps": trace, "source": "local_rules"},
                verified_by_system=True,
                objective_reached=True,
            )
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", {**plan, "source": "local_rules"}, verified_by_system=True)

    raise ValueError(f"Agent inconnu : {agent_name}. Disponibles : {', '.join(list_agents())}")
