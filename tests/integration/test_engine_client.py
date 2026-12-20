"""Nécessite le moteur lancé (tools/dev.sh engine). Ignoré sinon."""
import pytest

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


def test_date_autorisee(eng):
    assert eng.submit("date")["decision"] == "allow"


def test_sudo_bloque(eng):
    assert eng.submit("sudo")["decision"] == "block"


def test_confirmation_puis_refus(eng):
    r = eng.submit("run_command", {"command": "kill 99999999"})
    assert r["decision"] == "confirm"
    assert eng.confirm(r["confirmation_id"], False)["decision"] == "cancelled"
    assert eng.status(r["task_id"])["status"] == "annulee"
