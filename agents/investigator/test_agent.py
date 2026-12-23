"""Tests indépendants du module agents/investigator/ (v2 : règles lecture seule, sécurité, needs_info)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from pilote.agents.investigator_adapter import is_safe_readonly_command
from agent import InvestigatorModule


def test_module_metadata():
    mod = InvestigatorModule()
    assert mod.name == "investigator"
    assert mod.model_role == "investigator"


def test_diagnostic_disk_ram_network_services():
    mod = InvestigatorModule()
    disk = mod.run(AgentRequest("I1", "T1", "combien de Go libres il reste sur mon disque ?"))
    assert disk.status == "success"
    assert disk.claimed_by_agent["command"] == "df -h"
    assert disk.claimed_by_agent["read_only"] is True

    ram = mod.run(AgentRequest("I2", "T2", "quel processus consomme le plus de RAM ?"))
    assert "free -h" in [s["command"] for s in ram.claimed_by_agent["steps"]]

    net = mod.run(AgentRequest("I3", "T3", "vérifie ma connexion réseau"))
    assert any("ip -brief addr" in s["command"] for s in net.claimed_by_agent["steps"])

    wifi = mod.run(AgentRequest("I3B", "T3B", "Vérifier pourquoi le Wi-Fi se déconnecte"))
    assert any("ip -brief addr" in s["command"] for s in wifi.claimed_by_agent["steps"])

    combo = mod.run(AgentRequest("I3C", "T3C", "Vérifier le Wi-Fi puis trouver les fichiers .mp4"))
    cmds = [s["command"] for s in combo.claimed_by_agent["steps"]]
    assert any("ip -brief addr" in c for c in cmds)
    assert any(".mp4" in c for c in cmds)

    svc = mod.run(AgentRequest("I4", "T4", "quels services systemd sont en échec ?"))
    assert "systemctl --failed --no-pager" in svc.claimed_by_agent["command"]


def test_safety_filter_rejects_shell_injection_and_rm():
    assert not is_safe_readonly_command("rm -rf ~/Documents")
    assert not is_safe_readonly_command("echo $(whoami)")
    assert not is_safe_readonly_command("cat `ls`")
    assert is_safe_readonly_command("ps aux --sort=-%mem | head -n 8")


def test_vague_goal_returns_needs_info():
    mod = InvestigatorModule()
    res = mod.run(AgentRequest("I5", "T5", "vérifie"))
    assert res.status == "needs_info"
    assert "diagnostic_target" in res.needs_info["missing_fields"]


def test_engine_callback_executes_readonly_plan():
    mod = InvestigatorModule()
    seen = []
    def fake_engine(cmd, launch=False):
        seen.append((cmd, launch))
        return {"status": "ok", "output": "ok"}
    res = mod.run(AgentRequest("I6", "T6", "espace disque libre"), engine=fake_engine)
    assert res.status == "success"
    assert res.objective_reached is True
    assert len(seen) >= 1
    assert all(launch is False for _, launch in seen)
