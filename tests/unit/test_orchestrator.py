"""Tests bout-en-bout de l'écosystème inter-agents NEXORA (offline, sans audio ni vision)."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "python" / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pilote.agents.contracts import AgentResponse
from pilote.agents.orchestrator import EcosystemOrchestrator


def _fake_classifier_resp(classification: dict, plan: list[dict]):
    return AgentResponse(
        request_id="REQ-C",
        task_id="t0",
        agent="classifier",
        status="success",
        # Vrai contrat émis par pilote.agents.registry.run_agent("classifier")
        claimed_by_agent={**classification, "dispatch": plan, "target_modules": [t.get("agent") for t in plan]},
        verified_by_system=True,
    )


def test_order_execution_and_engine_callback():
    calls = []
    def fake_engine(cmd: str, launch: bool = False):
        calls.append((cmd, launch))
        return {"status": "ok", "output": "done"}

    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "order", "tasks": [{"action": "set_volume", "params": {"delta": -15}}]},
                [{"id": "t1", "agent": "execution", "action": "set_volume", "depends_on": [], "requires_confirmation": False, "params": {"delta": -15}}],
            )
        from pilote.agents.execution_adapter import parse_execution_input, plan_execution
        act, params = parse_execution_input(text, context)
        p = plan_execution(act, params, context, original_text=text)
        res = engine(p["command"], launch=p["launch"])
        return AgentResponse("R", "t1", "execution", "success", {**p, "dry_run": False, "executed": True, "engine_result": res}, verified_by_system=True, objective_reached=True)

    orch = EcosystemOrchestrator(engine=fake_engine, offline=False)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        out = orch.handle("baisse le volume de 15%")
    assert out["status"] == "success"
    assert len(calls) == 1 and "-15%" in calls[0][0]
    assert any(e["event"] == "dispatched" and e["to"] == "execution" for e in out["events"])


def test_needs_info_resume_and_continue_dag():
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [
                    {"id": "t1", "agent": "execution", "action": "write_file", "depends_on": [], "requires_confirmation": False, "params": {"path": "todo.txt"}},
                    {"id": "t2", "agent": "browser", "action": "open_url", "depends_on": ["t1"], "requires_confirmation": False, "params": {"url": "https://www.chess.com", "browser": "brave"}},
                ],
            )
        if agent_name == "execution":
            obj = json.loads(text)
            if not obj["params"].get("content"):
                return AgentResponse.ask_user("R", "t1", "execution", "Quel texte écrire ?", ["content"], {"action": "write_file", "params": obj["params"]})
            return AgentResponse("R", "t1", "execution", "success", {"action": "write_file", "dry_run": True, **obj["params"]}, verified_by_system=True)
        if agent_name == "browser":
            return AgentResponse("R", "t2", "browser", "success", {"action": "open_url", "url": "https://www.chess.com"}, verified_by_system=True)
        raise AssertionError(agent_name)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        r1 = orch.handle("crée todo.txt")
        assert r1["status"] == "needs_info"
        assert "Quel texte" in r1["reply"]
        r2 = orch.handle("acheter du pain")
    assert r2["status"] == "success"
    assert [t["agent"] for t in r2["tasks"]] == ["execution", "browser"]


def test_confirmation_pause_cancel_and_confirm():
    seen_exec = []
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [{"id": "t1", "agent": "browser", "action": "browser_task", "depends_on": [], "requires_confirmation": True, "params": {"goal": "Envoyer mail", "site": "https://mail.google.com"}}],
            )
        seen_exec.append(agent_name)
        return AgentResponse("R", "t1", "browser", "success", {"action": "browser_task"}, verified_by_system=True)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        r1 = orch.handle("envoie le mail")
        assert r1["status"] == "awaiting_confirmation"
        assert not seen_exec
        r_no = orch.handle("non")
        assert r_no["status"] == "success" and "annulée" in r_no["reply"].lower()
        assert not seen_exec

        r2 = orch.handle("envoie le mail")
        assert r2["status"] == "awaiting_confirmation"
        r_yes = orch.handle("oui")
        assert r_yes["status"] == "success"
        assert seen_exec == ["browser"]


def test_execution_failure_handoffs_to_repair_and_skips_dependents():
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [
                    {"id": "t1", "agent": "execution", "action": "run_command", "depends_on": [], "requires_confirmation": False, "params": {"command": "sudo apt install vlc"}},
                    {"id": "t2", "agent": "browser", "action": "open_url", "depends_on": ["t1"], "requires_confirmation": False, "params": {"url": "https://example.com"}},
                ],
            )
        if agent_name == "execution":
            return AgentResponse("R", "t1", "execution", "failed", {"action": "run_command", "command": "sudo apt install vlc"}, verified_by_system=True, error="dpkg was interrupted")
        if agent_name == "repair":
            return AgentResponse("R", "t1_repair", "repair", "success", {"diagnosis": "dpkg interrompu", "steps": ["sudo dpkg --configure -a"], "requires_confirmation": True}, verified_by_system=True)
        raise AssertionError(f"Ne devrait pas appeler {agent_name}")

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        out = orch.handle("installe vlc")
    assert out["status"] == "failed"
    assert any(e["event"] == "handoff_repair" and e["to"] == "repair" for e in out["events"])
    assert any(t["agent"] == "repair" for t in out["tasks"])
    assert any(t["agent"] == "browser" and t["status"] == "skipped" for t in out["tasks"])


def test_mixed_forwards_verified_results_to_language_and_skips_vision():
    captured_verified = []
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "mixed", "chat_text": "Quelle est la capitale du Japon ?", "tasks": []},
                [
                    {"id": "t1", "agent": "execution", "action": "date", "depends_on": [], "requires_confirmation": False, "params": {}},
                    {"id": "t2", "agent": "vision", "action": "vision_task", "depends_on": [], "requires_confirmation": False, "params": {"goal": "clique"}},
                ],
            )
        if agent_name == "execution":
            return AgentResponse("R", "t1", "execution", "success", {"action": "date", "output": "2026-12-22"}, verified_by_system=True, objective_reached=True)
        if agent_name == "language":
            captured_verified.extend(context.get("verified_results") or [])
            return AgentResponse("R", "t_lang", "language", "success", {"text": "Tokyo."}, verified_by_system=True)
        raise AssertionError(agent_name)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        out = orch.handle("quelle heure est-il, clique ici et capitale du japon ?")
    assert out["status"] == "success"
    assert "Tokyo." in out["reply"]
    assert "date" in out["reply"] or "simulation" in out["reply"]
    assert any(t["agent"] == "vision" and t["status"] == "skipped" for t in out["tasks"])
    assert len(captured_verified) == 1
    assert captured_verified[0]["agent"] == "execution"
    assert captured_verified[0]["verified_by_system"] is True


def test_classifier_needs_info_resume_patches_email_and_runs_full_plan():
    seen_cls = []
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            seen_cls.append(text)
            if "monique@gmail...." in text:
                return AgentResponse.ask_user(
                    request_id="R-C1",
                    task_id="t1",
                    agent="classifier",
                    question="Adresse complète ?",
                    missing_fields=["recipient_email"],
                    resume_context={"original_text": text},
                )
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [
                    {"id": "t1", "agent": "execution", "action": "open_folder", "depends_on": [], "requires_confirmation": False, "params": {"folder": "telechargements"}},
                    {"id": "t2", "agent": "browser", "action": "browser_task", "depends_on": [], "requires_confirmation": True, "params": {"goal": f"Mail: {text}"}},
                ],
            )
        return AgentResponse("R", "t", agent_name, "success", {"action": "open_folder", "params": {"folder": "downloads"}, "dry_run": True}, verified_by_system=True)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        r1 = orch.handle("envoie mail à monique@gmail.... et ouvre Téléchargements")
        assert r1["status"] == "needs_info"
        r2 = orch.handle("monique@gmail.com")
    assert r2["status"] == "awaiting_confirmation"
    assert any("monique@gmail.com" in s and "...." not in s for s in seen_cls)
    assert any(t["agent"] == "execution" and t["status"] == "success" for t in r2["tasks"])

    seen_tld = []
    def fake_run_tld(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            seen_tld.append(text)
            if "monique@gmail...." in text:
                return AgentResponse.ask_user("R-C2", "t1", "classifier", "Adresse complète ?", ["recipient_email"], {"original_text": text})
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [{"id": "t1", "agent": "browser", "action": "browser_task", "depends_on": [], "requires_confirmation": True, "params": {"goal": text}}],
            )
        raise AssertionError(agent_name)

    orch2 = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run_tld):
        assert orch2.handle("envoie mail à monique@gmail....")["status"] == "needs_info"
        assert orch2.handle("ajoute .com a la fin")["status"] == "awaiting_confirmation"
    assert any("monique@gmail.com" in s and "...." not in s for s in seen_tld), seen_tld


def test_two_confirmations_run_strictly_in_order_and_cancel_only_skips_dependents():
    executed = []
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "order", "tasks": []},
                [
                    {"id": "t1", "agent": "execution", "action": "run_command", "depends_on": [], "requires_confirmation": True, "params": {"command": "sudo apt install vlc"}},
                    {"id": "t2", "agent": "browser", "action": "browser_task", "depends_on": [], "requires_confirmation": True, "params": {"goal": "Envoyer un mail"}},
                ],
            )
        executed.append(agent_name)
        return AgentResponse("R", "t", agent_name, "success", {"action": agent_name}, verified_by_system=True)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        r1 = orch.handle("installe vlc et envoie un mail")
        assert r1["status"] == "awaiting_confirmation" and r1["pending"]["task_id"] == "t1"
        # Refuser t1 doit annuler t1 ET demander immédiatement confirmation pour t2 dans l'ordre
        r2 = orch.handle("noo")
        assert r2["status"] == "awaiting_confirmation" and r2["pending"]["task_id"] == "t2"
        r3 = orch.handle("oui")
        assert r3["status"] == "success"
        assert executed == ["browser"]
        assert any(t["task_id"] == "t1" and t["status"] == "cancelled" for t in r3["tasks"])
        assert any(t["task_id"] == "t2" and t["status"] == "success" for t in r3["tasks"])


def test_language_runs_last_even_when_listed_first():
    order = []
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        if agent_name == "classifier":
            return _fake_classifier_resp(
                {"kind": "mixed", "chat_text": "Explique le ciel bleu", "tasks": []},
                [
                    {"id": "t1", "agent": "language", "action": "reply", "depends_on": [], "requires_confirmation": False, "params": {}},
                    {"id": "t2", "agent": "execution", "action": "set_volume", "depends_on": [], "requires_confirmation": False, "params": {"delta": -10}},
                ],
            )
        order.append(agent_name)
        if agent_name == "language":
            assert any(v["agent"] == "execution" for v in (context.get("verified_results") or []))
            return AgentResponse("R", "t1", "language", "success", {"text": "Diffusion de Rayleigh."}, verified_by_system=True)
        return AgentResponse("R", "t2", "execution", "success", {"action": "set_volume", "dry_run": True}, verified_by_system=True)

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        out = orch.handle("pourquoi le ciel est bleu et baisse le son de 10%")
    assert order == ["execution", "language"]
    assert "volume" in out["reply"]
    assert "Diffusion de Rayleigh." in out["reply"]


def test_emergency_stop_clears_pending_confirmation():
    def fake_run(agent_name, text, context=None, gateway=None, offline=False, engine=None):
        return _fake_classifier_resp(
            {"kind": "order", "tasks": []},
            [{"id": "t1", "agent": "browser", "action": "browser_task", "depends_on": [], "requires_confirmation": True, "params": {"goal": "Payer"}}],
        )

    orch = EcosystemOrchestrator(offline=True)
    with patch("pilote.agents.orchestrator.run_agent", side_effect=fake_run):
        r1 = orch.handle("paye la facture")
        assert r1["status"] == "awaiting_confirmation"
    r_stop = orch.handle("STOP ARRETE TOUT")
    assert r_stop["status"] == "emergency_stop"
    assert orch.pending_confirmation is None
    assert orch.pending_needs_info is None
