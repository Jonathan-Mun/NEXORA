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
        from pilote.agents.paths import normalize
        normalized = normalize(req.text)
        return AgentResponse(
            req.request_id,
            req.task_id,
            agent_name,
            "success",
            {"input": req.text, "normalized_command": normalized, "dry_run": True},
            verified_by_system=True,
        )

    if agent_name == "repair":
        from pilote.agents.repair import by_rule, diagnose
        command = str(req.context.get("command", "sudo apt install vlc"))
        if offline or gateway is None:
            ruled = by_rule(command, req.text)
            out = {**ruled, "source": "règle"} if ruled else {"diagnosis": "Aucune règle locale : relancer sans --offline.", "steps": [], "source": "règle-absente"}
            return AgentResponse(req.request_id, req.task_id, agent_name, "success", out, verified_by_system=True)
        failure = {
            "goal": req.context.get("goal", req.text),
            "command": command,
            "exit_code": req.context.get("exit_code", 1),
            "stderr": req.text,
        }
        out = diagnose(gateway, failure, req.context.get("recent", []))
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
        return AgentResponse(
            req.request_id,
            req.task_id,
            agent_name,
            "success",
            {"objective": req.text, "status": "stub_pret", "next": "Implémenter agents/browser/agent.py"},
            verified_by_system=False,
        )

    if agent_name == "investigator":
        if offline or gateway is None:
            return AgentResponse(
                req.request_id,
                req.task_id,
                agent_name,
                "success",
                {"command": "ps aux --sort=-%mem | head -n 8", "mode": "offline-stub"},
                verified_by_system=False,
            )
        from pilote.agents.investigator import investigate
        def dry_run(command: str, launch: bool = False) -> dict[str, str]:
            return {"status": "ok", "output": f"[simulation] {'launch' if launch else 'run'}: {command}"}
        final = investigate(gateway, req.text, engine or dry_run, req.context)
        return AgentResponse(req.request_id, req.task_id, agent_name, "success", {"final": final})

    raise ValueError(f"Agent inconnu : {agent_name}. Disponibles : {', '.join(list_agents())}")
