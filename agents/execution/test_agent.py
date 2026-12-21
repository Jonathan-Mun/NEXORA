"""Tests indépendants du module agents/execution/ (exécutables seuls)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from agent import ExecutionModule


def test_module_metadata():
    mod = ExecutionModule()
    assert mod.name == "execution"
    assert mod.model_role == "execution"


def test_module_contract_importable():
    req = AgentRequest(request_id="REQ-TEST", task_id="TASK-TEST", text="df -h")
    assert req.request_id == "REQ-TEST"
    assert req.text
