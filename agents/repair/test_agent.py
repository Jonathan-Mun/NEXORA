"""Tests indépendants du module agents/repair/ (exécutables seuls)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from agent import RepairModule


def test_module_metadata():
    mod = RepairModule()
    assert mod.name == "repair"
    assert mod.model_role == "repair"


def test_module_contract_importable():
    req = AgentRequest(request_id="REQ-TEST", task_id="TASK-TEST", text="dpkg was interrupted")
    assert req.request_id == "REQ-TEST"
    assert req.text
