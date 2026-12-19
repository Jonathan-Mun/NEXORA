import json

import pytest

from pilote.agents.brain import (EMERGENCY, PlanError, order, plan_from_classification,
                                 plan_status, run_plan, validate_plan)
from pilote.bus.messages import validate
from pilote.config import ROOT

OK = {"decision": "allow", "dry_run": False, "executed": True, "exit_code": 0, "stdout": "", "stderr": ""}
FAIL = {**OK, "exit_code": 1}
CONFIRM = {"decision": "confirm", "confirmation_id": "c1", "program": "ls", "args": ["/tmp"]}


class FakeEngine:
    def __init__(self, script):
        self.script, self.calls, self.confirmed = script, [], []

    def submit(self, action, params=None, task_id=None):
        self.calls.append(action)
        return {**self.script[action], "task_id": task_id}

    def confirm(self, cid, yes):
        self.confirmed.append((cid, yes))
        return {**OK, "decision": "confirmed"} if yes else {"decision": "cancelled"}


def plan(*tasks):
    return {"plan_id": "p1", "tasks": list(tasks)}


def T(id, action="date", params=None, deps=()):
    return {"id": id, "action": action, "params": params or {}, "depends_on": list(deps)}


def test_exemples_de_plan():
    ex = ROOT / "protocols" / "examples"
    validate("plan", json.loads((ex / "plan.valid.json").read_text()))
    with pytest.raises(ValueError):
        validate("plan", json.loads((ex / "plan.invalid.json").read_text()))


def test_ordre_respecte_les_dependances():
    eng = FakeEngine({"date": OK, "pwd": OK})
    run_plan(plan(T("b", "pwd", deps=["a"]), T("a", "date")), eng)
    assert eng.calls == ["date", "pwd"]


def test_ordre_stable_sans_dependances():
    ids = [t["id"] for t in order(plan(T("x"), T("y", "pwd"), T("z")))]
    assert ids == ["x", "y", "z"]


def test_dependance_echouee_bloque_la_suite():
    eng = FakeEngine({"date": FAIL, "pwd": OK})
    r = run_plan(plan(T("a", "date"), T("b", "pwd", deps=["a"])), eng)
    assert (r["a"].status, r["b"].status) == ("echouee", "bloquee")
    assert eng.calls == ["date"]
    assert plan_status(r) == "failed"


def test_tache_independante_continue_apres_un_echec():
    eng = FakeEngine({"date": FAIL, "pwd": OK})
    r = run_plan(plan(T("a", "date"), T("c", "pwd")), eng)
    assert (r["a"].status, r["c"].status) == ("echouee", "terminee")
    assert plan_status(r) == "partial"


def test_refus_du_garde():
    eng = FakeEngine({"run_command": {"decision": "block", "reason": "programme interdit: sudo"}})
    r = run_plan(plan(T("a", "run_command", {"command": "sudo ls"})), eng)
    assert r["a"].status == "bloquee" and "sudo" in r["a"].detail
    assert plan_status(r) == "blocked"


def test_confirmation_acceptee():
    eng = FakeEngine({"run_command": CONFIRM})
    r = run_plan(plan(T("a", "run_command", {"command": "ls /tmp"})), eng, confirm=lambda resp: True)
    assert r["a"].status == "terminee" and eng.confirmed == [("c1", True)]


def test_confirmation_refusee():
    eng = FakeEngine({"run_command": CONFIRM})
    r = run_plan(plan(T("a", "run_command", {"command": "ls /tmp"})), eng, confirm=lambda resp: False)
    assert r["a"].status == "annulee" and eng.confirmed == [("c1", False)]


def test_sans_fonction_de_confirmation_c_est_un_refus():
    eng = FakeEngine({"run_command": CONFIRM})
    r = run_plan(plan(T("a", "run_command", {"command": "ls /tmp"})), eng)
    assert r["a"].status == "annulee" and eng.confirmed == [("c1", False)]


def test_arret_d_urgence_annule_le_reste():
    stop = {"decision": "block", "reason": f"{EMERGENCY} actif"}
    eng = FakeEngine({"date": stop, "pwd": OK})
    r = run_plan(plan(T("a", "date"), T("b", "pwd")), eng)
    assert (r["a"].status, r["b"].status) == ("annulee", "annulee")
    assert eng.calls == ["date"]


def test_dry_run_compte_comme_termine():
    eng = FakeEngine({"date": {"decision": "allow", "dry_run": True}})
    assert run_plan(plan(T("a")), eng)["a"].status == "terminee"


@pytest.mark.parametrize("bad", [
    plan(T("a", deps=["b"]), T("b", deps=["a"])),                 # cycle
    plan(T("a", deps=["zzz"])),                                   # dépendance inconnue
    plan(T("a", deps=["a"])),                                     # auto-dépendance
    plan(T("a"), T("a")),                                         # identifiant en double
    plan(T("a", "format_disque")),                                # action hors catalogue
    plan(T("a", "set_volume", {"percent": "80"})),                # mauvais type
    plan(T("A B")),                                               # identifiant invalide
    {"plan_id": "p", "tasks": []},                                # plan vide
])
def test_plans_invalides_refuses(bad):
    with pytest.raises(ValueError):
        validate_plan(bad)


def test_plan_invalide_n_appelle_pas_le_moteur():
    eng = FakeEngine({"date": OK})
    with pytest.raises(ValueError):
        run_plan(plan(T("a", "date"), T("b", "format_disque")), eng)
    assert eng.calls == []


def test_plan_depuis_le_classificateur():
    c = {"kind": "order", "tasks": [{"action": "date", "params": {}, "description": "x"},
                                    {"action": "open_folder", "params": {"folder": "documents"}}]}
    p = plan_from_classification(c)
    validate_plan(p)
    assert [t["id"] for t in order(p)] == ["t1", "t2"]


def test_statut_refus_du_garde_puis_dependante_est_blocked():
    eng = FakeEngine({"run_command": {"decision": "block", "reason": "programme interdit: sudo"}, "pwd": OK})
    r = run_plan(plan(T("a", "run_command", {"command": "sudo ls"}), T("b", "pwd", deps=["a"])), eng)
    assert (r["a"].status, r["b"].status) == ("bloquee", "bloquee")
    assert plan_status(r) == "blocked"
