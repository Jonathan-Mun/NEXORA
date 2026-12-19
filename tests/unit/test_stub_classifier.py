import pytest

from pilote.stubs.classifier import classify


@pytest.mark.parametrize("text,action,params", [
    ("Ouvre Téléchargements", "open_folder", {"folder": "downloads"}),
    ("mets le volume à 30", "set_volume", {"percent": 30}),
    ("quelle heure est-il ?", "date", {}),
    ("lance ls /tmp", "run_command", {"command": "ls /tmp"}),
])
def test_ordres(text, action, params):
    c = classify(text)
    assert c["kind"] == "order"
    assert c["tasks"][0]["action"] == action
    assert c["tasks"][0]["params"] == params


def test_oui_sans_confirmation_en_attente_n_est_pas_un_ordre():
    assert classify("oui")["kind"] == "chat"


def test_oui_avec_confirmation_en_attente():
    assert classify("oui", pending_confirmation=True) == {"kind": "confirmation", "answer": "yes"}
    assert classify("non", pending_confirmation=True)["answer"] == "no"


def test_arret_urgence():
    assert classify("stop")["kind"] == "emergency_stop"


def test_conversation():
    assert classify("quelle est la capitale du Japon ?")["kind"] == "chat"
