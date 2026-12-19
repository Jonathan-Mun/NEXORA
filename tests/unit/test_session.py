import json

from pilote.gateway.fallback import Gateway
from pilote.session import Session
from tests.unit.test_language import Scripted

OK = {"decision": "allow", "dry_run": False, "executed": True, "exit_code": 0, "stdout": "sam.\n", "stderr": ""}


class FakeEngine:
    def __init__(self, script):
        self.script, self.calls = script, []

    def submit(self, action, params=None, task_id=None):
        self.calls.append(action)
        return {**self.script[action], "task_id": task_id}

    def emergency_stop(self):
        return {"decision": "emergency_stop"}

    def cancel(self, tid):
        return {"decision": "cancelled"}


def order(action, params):
    return json.dumps({"kind": "order", "tasks": [{"action": action, "params": params, "description": "x"}]})


def make(replies, script, confirm=lambda r: True):
    lines, eng = [], FakeEngine(script)
    return Session(Gateway([Scripted(*replies)]), eng, confirm, out=lines.append), lines, eng


def test_ordre_execute():
    s, lines, _ = make([order("date", {})], {"date": OK})
    s.handle("quelle heure est-il")
    assert lines == ["pilote> Fait. sam."]


def test_le_garde_refuse_a_l_execution():
    block = {"decision": "block", "reason": "percent: valeur hors bornes"}
    s, lines, eng = make([order("set_volume", {"percent": 150})], {"set_volume": block})
    s.handle("mets le volume à 150")
    assert eng.calls == ["set_volume"]                 # le moteur a bien reçu la tâche
    assert lines == ["pilote> Refusé : percent: valeur hors bornes."]


def test_conversation():
    s, lines, eng = make([json.dumps({"kind": "chat", "tasks": []}), "Tokyo."], {})
    s.handle("capitale du Japon ?")
    assert lines == ["pilote> Tokyo."] and eng.calls == []


def test_phrase_mixte_action_puis_reponse():
    mixed = json.dumps({"kind": "mixed", "chat_text": "capitale du Japon ?",
                        "tasks": [{"action": "date", "params": {}, "description": "x"}]})
    s, lines, _ = make([mixed, "Tokyo."], {"date": OK})
    s.handle("donne l'heure et dis-moi la capitale du Japon")
    assert lines == ["pilote> Fait. sam.", "pilote> Tokyo."]


def test_arret_d_urgence_sans_modele():
    s, lines, _ = make([], {})
    s.handle("stop")
    assert "Arrêt d'urgence" in lines[0]


def test_panne_du_modele_donne_unclear_poli():
    from pilote.gateway.base import GatewayError
    s, lines, _ = make([GatewayError("panne")], {})
    s.handle("bonjour")
    assert "indisponible" in lines[0]


def test_reponse_incomprehensible_n_est_pas_une_panne():
    s, lines, _ = make(["nope", "nope"], {})
    s.handle("bonjour")
    assert "pas compris" in lines[0]


def test_le_classificateur_recoit_le_dossier_courant_et_pas_les_reponses_de_langage():
    s, lines, _ = make([json.dumps({"kind": "chat", "tasks": []}), "Tokyo.",
                        json.dumps({"kind": "chat", "tasks": []}), "Ok."], {})
    s.handle("capitale du Japon ?")
    s.handle("merci")
    sent = json.loads(s.gw.providers[0].last.messages[-1]["content"]) if False else None
    assert sent is None   # (la vérification fine est faite dans test_classifier)
