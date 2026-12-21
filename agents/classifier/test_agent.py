"""Tests indépendants du module agents/classifier/ (v2 + routage modulaire)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.classifier import route_to_module, validate_output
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


def test_date_and_hesitation_chat_contracts():
    date_out = validate_output({"kind": "order", "tasks": [{"action": "date", "params": {}, "description": "Date"}]}, False, False)
    assert date_out["kind"] == "order"
    assert route_to_module(date_out) == ["execution"]

    hesitation = validate_output({"kind": "chat", "tasks": []}, False, False)
    assert route_to_module(hesitation) == ["language"]


def test_route_to_module_targets():
    assert route_to_module({"kind": "emergency_stop", "tasks": []}) == ["core-guard"]
    assert route_to_module({"kind": "investigate", "goal": "RAM", "tasks": []}) == ["investigator"]
    assert route_to_module({"kind": "order", "tasks": [{"action": "open_url", "params": {"url": "https://youtube.com"}}]}) == ["browser"]
    assert route_to_module({"kind": "mixed", "tasks": [{"action": "set_volume", "params": {"percent": 20}}], "chat_text": "ok"}) == ["execution", "language"]
    assert route_to_module({"kind": "confirmation", "answer": "yes", "tasks": []}) == ["core-planner"]


def test_offline_run_stop():
    mod = ClassifierModule()
    res = mod.run(AgentRequest(request_id="REQ-1", task_id="TASK-1", text="Stop !"))
    assert res.status == "success"
    assert res.claimed_by_agent["kind"] == "emergency_stop"
    assert res.claimed_by_agent["target_modules"] == ["core-guard"]
