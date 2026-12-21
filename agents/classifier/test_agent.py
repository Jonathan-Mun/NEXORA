"""Tests indépendants du module agents/classifier/ (v2.2 : tous les agents NEXORA)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.classifier import build_dispatch_plan, route_to_module, validate_output
from pilote.agents.contracts import AgentRequest
from agent import ClassifierModule


def test_module_metadata():
    mod = ClassifierModule()
    assert mod.name == "classifier"
    assert mod.model_role == "classifier"


def test_move_to_trash_preserves_or_expands_home():
    raw = {"kind": "order", "tasks": [{"action": "move_to_trash", "params": {"path": "~/Documents/test.txt"}, "description": "Corbeille"}]}
    kept = validate_output(raw, pending=False, has_last_task=False, home=None)
    assert kept["tasks"][0]["params"]["path"] == "~/Documents/test.txt"

    expanded = validate_output(raw, pending=False, has_last_task=False, home="/home/ruth")
    assert expanded["tasks"][0]["params"]["path"] == "/home/ruth/Documents/test.txt"


def test_set_volume_accepts_absolute_or_relative_delta():
    abs_out = validate_output({"kind": "order", "tasks": [{"action": "set_volume", "params": {"percent": 40}}]}, False, False)
    assert abs_out["tasks"][0]["params"] == {"percent": 40}

    rel_out = validate_output({"kind": "order", "tasks": [{"action": "set_volume", "params": {"delta": -10}}]}, False, False)
    assert rel_out["tasks"][0]["params"] == {"delta": -10}


def test_vision_browser_and_repair_tasks_validation():
    import pilote.agents.classifier as cls_mod
    old_apps = cls_mod.APPS
    cls_mod.APPS = set(old_apps) | {"brave"}
    try:
        raw = {
            "kind": "order",
            "tasks": [
                {"action": "open_app", "params": {"app": "brave"}, "description": "Ouvrir Brave"},
                {"action": "open_url", "params": {"url": "https://www.chess.com", "browser": "brave"}, "description": "Chess.com"},
                {"action": "browser_task", "params": {"goal": "Se déconnecter et reconnecter le compte Google"}, "description": "Compte"},
                {"action": "browser_task", "params": {"goal": "Lancer une partie 10+0"}, "description": "Partie"},
                {"action": "vision_task", "params": {"goal": "Lire le score affiché à l'écran"}, "description": "Lecture"},
                {"action": "repair_task", "params": {"goal": "Réparer dpkg", "command": "sudo apt install vlc", "error": "dpkg was interrupted"}, "description": "Réparation"},
            ],
        }
        validated = validate_output(raw, pending=False, has_last_task=False)
    finally:
        cls_mod.APPS = old_apps

    # Garde-fou local : le compte Google doit automatiquement demander confirmation.
    assert validated["tasks"][2]["params"]["requires_confirmation"] is True
    assert route_to_module(validated) == ["execution", "browser", "vision", "repair"]

    dispatch = build_dispatch_plan(validated)
    assert dispatch[1]["depends_on"] == ["t1"]
    assert dispatch[2]["depends_on"] == ["t2"]
    assert dispatch[2]["requires_confirmation"] is True
    assert dispatch[3]["depends_on"] == ["t3"]
    assert dispatch[4]["agent"] == "vision"
    assert dispatch[5]["agent"] == "repair"
    assert dispatch[5]["requires_confirmation"] is True


def test_route_to_module_all_kinds():
    assert route_to_module({"kind": "emergency_stop", "tasks": []}) == ["core-guard"]
    assert route_to_module({"kind": "investigate", "goal": "RAM", "tasks": []}) == ["investigator"]
    assert route_to_module({"kind": "chat", "tasks": []}) == ["language"]
    assert route_to_module({"kind": "mixed", "tasks": [{"action": "set_volume", "params": {"delta": -10}}], "chat_text": "ok"}) == ["execution", "language"]
    assert route_to_module({"kind": "confirmation", "answer": "yes", "tasks": []}) == ["core-planner"]


def test_offline_run_stop():
    mod = ClassifierModule()
    res = mod.run(AgentRequest(request_id="REQ-1", task_id="TASK-1", text="Stop !"))
    assert res.status == "success"
    assert res.claimed_by_agent["kind"] == "emergency_stop"
    assert res.claimed_by_agent["target_modules"] == ["core-guard"]
    assert res.claimed_by_agent["dispatch"][0]["agent"] == "core-guard"
