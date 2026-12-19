import json

import pytest

from pilote.bus.messages import make_message, validate
from pilote.config import ROOT

EX = ROOT / "protocols" / "examples"


@pytest.mark.parametrize("kind", ["messages", "task", "events"])
def test_exemples_valides_passent(kind):
    validate(kind, json.loads((EX / f"{kind}.valid.json").read_text()))


@pytest.mark.parametrize("kind", ["messages", "task", "events"])
def test_exemples_invalides_echouent(kind):
    with pytest.raises(ValueError):
        validate(kind, json.loads((EX / f"{kind}.invalid.json").read_text()))


def test_make_message_est_valide():
    m = make_message("classifier", "classification", {"is_order": True},
                     "22222222-2222-4222-8222-222222222222")
    assert m["version"] == 1


def test_uuid_invalide_refuse():
    m = json.loads((EX / "messages.valid.json").read_text())
    m["message_id"] = "pas-un-uuid"
    with pytest.raises(ValueError):
        validate("messages", m)
