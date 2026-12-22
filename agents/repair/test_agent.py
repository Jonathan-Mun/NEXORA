"""Tests indépendants du module agents/repair/ (v2 : règles étendues, filtre sécurité, needs_info)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from pilote.agents.repair_adapter import local_repair_rules, sanitize_steps
from agent import RepairModule


def test_module_metadata():
    mod = RepairModule()
    assert mod.name == "repair"
    assert mod.model_role == "repair"


def test_dpkg_interrupted_and_apt_lock():
    mod = RepairModule()
    r1 = mod.run(AgentRequest("P1", "T1", "E: dpkg was interrupted, you must manually run dpkg --configure -a", context={"command": "sudo apt install vlc"}))
    assert r1.status == "success"
    assert "sudo dpkg --configure -a" in r1.claimed_by_agent["steps"]
    assert r1.claimed_by_agent["requires_confirmation"] is True

    # Compatibilité avec pilote.agents.repair.by_rule (rule:legacy) ou local_repair_rules (rule:apt_lock).
    r2 = mod.run(AgentRequest("P2", "T2", "E: Could not get lock /var/lib/dpkg/lock-frontend"))
    assert r2.status == "success"
    assert len(r2.claimed_by_agent["steps"]) >= 1
    assert r2.claimed_by_agent["source"] in ("rule:legacy", "rule:apt_lock")

    # Vérifie explicitement la règle locale étendue (lecture seule, sans confirmation).
    local = local_repair_rules("", "E: Could not get lock /var/lib/dpkg/lock-frontend")
    assert local is not None
    assert any("ps aux" in s for s in local["steps"])
    assert local["requires_confirmation"] is False


def test_python_module_disk_full_and_port_rules():
    mod = RepairModule()
    py = mod.run(AgentRequest("P3", "T3", "ModuleNotFoundError: No module named 'pytest'"))
    assert any("pip install pytest" in s for s in py.claimed_by_agent["steps"])
    assert py.claimed_by_agent["requires_confirmation"] is True

    df = mod.run(AgentRequest("P4", "T4", "OSError: [Errno 28] No space left on device"))
    assert "df -h" in df.claimed_by_agent["steps"]

    port = mod.run(AgentRequest("P5", "T5", "Error: listen EADDRINUSE: address already in use :::3000"))
    assert any("ss -tulnp" in s for s in port.claimed_by_agent["steps"])


def test_sanitize_steps_strips_destructive_and_caps_at_3():
    clean, conf = sanitize_steps(["rm -rf ~/Documents", "df -h", "sudo apt update", "ls", "pwd"])
    assert not any("rm -rf" in s for s in clean)
    assert len(clean) == 3
    assert conf is True


def test_vague_error_returns_needs_info():
    mod = RepairModule()
    res = mod.run(AgentRequest("P6", "T6", "erreur"))
    assert res.status == "needs_info"
    assert "command" in res.needs_info["missing_fields"]
    assert "error" in res.needs_info["missing_fields"]
