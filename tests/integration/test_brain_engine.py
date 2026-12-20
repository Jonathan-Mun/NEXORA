"""Nécessite le moteur lancé (tools/dev.sh engine), dry-run ou --execute."""
import pytest

from pilote.agents.brain import run_plan
from pilote.bus.client import EngineClient, EngineError


@pytest.fixture
def eng():
    c = EngineClient()
    try:
        c.connect()
    except EngineError:
        pytest.skip("moteur non lancé")
    yield c
    c.close()


def test_plan_reel_avec_blocage_et_dependance(eng):
    plan = {"plan_id": "it1", "tasks": [
        {"id": "a", "action": "date", "params": {}},
        {"id": "b", "action": "run_command", "params": {"command": "sudo bash"}},
        {"id": "c", "action": "pwd", "params": {}, "depends_on": ["b"]},
    ]}
    r = run_plan(plan, eng)
    assert r["a"].status == "terminee"
    assert r["b"].status == "bloquee"
    assert r["c"].status == "bloquee" and "b" in r["c"].detail
    assert eng.status(r["a"].task_id)["status"] == "terminee"     # le journal Rust est cohérent
