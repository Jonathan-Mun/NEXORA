"""Cerveau séquentiel : valide un plan, l'ordonne par dépendances, l'exécute via le moteur.
Le Cerveau ne rapporte que ce que le moteur a répondu."""
import uuid
from dataclasses import dataclass
from typing import Callable

from pilote.agents.classifier import PARAMS, _check_params
from pilote.bus.messages import validate

EMERGENCY = "arrêt d'urgence"


class PlanError(ValueError):
    pass


@dataclass
class TaskOutcome:
    id: str
    status: str            # terminee | echouee | annulee | bloquee
    detail: str = ""
    response: dict | None = None
    task_id: str | None = None


def validate_plan(plan: dict) -> None:
    validate("plan", plan)                                  # forme (schéma)
    ids = [t["id"] for t in plan["tasks"]]
    if len(set(ids)) != len(ids):
        raise PlanError("identifiants de tâche en double")
    for t in plan["tasks"]:
        if t["action"] not in PARAMS:
            raise PlanError(f"action hors catalogue: {t['action']}")
        _check_params(t["action"], t["params"])             # paramètres exacts et typés
        for d in t.get("depends_on", []):
            if d == t["id"]:
                raise PlanError(f"{t['id']} dépend de lui-même")
            if d not in ids:
                raise PlanError(f"{t['id']}: dépendance inconnue {d}")
    order(plan)                                             # détecte les cycles


def order(plan: dict) -> list[dict]:
    """Tri topologique stable : à égalité, l'ordre d'origine est conservé."""
    remaining = {t["id"]: set(t.get("depends_on", [])) for t in plan["tasks"]}
    by_id = {t["id"]: t for t in plan["tasks"]}
    out = []
    while remaining:
        ready = [i for i, deps in remaining.items() if not deps]
        if not ready:
            raise PlanError("cycle dans les dépendances")
        i = ready[0]
        out.append(by_id[i])
        del remaining[i]
        for deps in remaining.values():
            deps.discard(i)
    return out


def plan_from_classification(c: dict) -> dict:
    """Transforme les tâches du Classificateur en plan (tâches indépendantes, ordre conservé)."""
    return {"plan_id": str(uuid.uuid4()),
            "tasks": [{"id": f"t{i}", "action": t["action"], "params": t["params"],
                       "description": t.get("description", "")}
                      for i, t in enumerate(c.get("tasks", []), 1)]}


def _interpret(tid: str, resp: dict, eng, confirm: Callable[[dict], bool] | None) -> TaskOutcome:
    d, task_id = resp.get("decision"), resp.get("task_id")
    if d == "block":
        why = resp.get("reason", "")
        status, detail = ("annulee", EMERGENCY) if EMERGENCY in why else ("bloquee", why)
        return TaskOutcome(tid, status, detail, resp, task_id)
    if d == "confirm":
        yes = bool(confirm and confirm(resp))
        resp2 = eng.confirm(resp["confirmation_id"], yes)   # toujours répondre : libère l'attente
        if not yes:
            return TaskOutcome(tid, "annulee", "refusée par l'utilisateur", resp2, task_id)
        if resp2.get("decision") != "confirmed":
            return TaskOutcome(tid, "echouee", resp2.get("reason", "confirmation non acceptée"), resp2, task_id)
        resp, d = resp2, "confirmed"
    if d in ("allow", "confirmed"):
        if resp.get("dry_run"):
            return TaskOutcome(tid, "terminee", "simulation (dry-run)", resp, task_id)
        if resp.get("detached"):
            return TaskOutcome(tid, "terminee", "lancée en arrière-plan", resp, task_id)
        if resp.get("cancelled"):
            return TaskOutcome(tid, "annulee", "interrompue", resp, task_id)
        if resp.get("executed") is False:
            return TaskOutcome(tid, "echouee", str(resp.get("error", "lancement impossible")), resp, task_id)
        if resp.get("timeout"):
            return TaskOutcome(tid, "echouee", "délai dépassé", resp, task_id)
        if resp.get("exit_code") == 0:
            return TaskOutcome(tid, "terminee", "", resp, task_id)
        return TaskOutcome(tid, "echouee", f"code de sortie {resp.get('exit_code')}", resp, task_id)
    return TaskOutcome(tid, "echouee", f"réponse inattendue du moteur: {d}", resp, task_id)


def run_plan(plan: dict, eng, confirm: Callable[[dict], bool] | None = None) -> dict[str, TaskOutcome]:
    validate_plan(plan)
    results: dict[str, TaskOutcome] = {}
    stopped = False
    for t in order(plan):
        tid = t["id"]
        if stopped:
            results[tid] = TaskOutcome(tid, "annulee", EMERGENCY)
            continue
        bad = [d for d in t.get("depends_on", []) if results[d].status != "terminee"]
        if bad:
            results[tid] = TaskOutcome(tid, "bloquee", f"dépendance non terminée: {', '.join(bad)}")
            continue
        resp = eng.submit(t["action"], t["params"], task_id=str(uuid.uuid4()))
        results[tid] = _interpret(tid, resp, eng, confirm)
        stopped = results[tid].status == "annulee" and results[tid].detail == EMERGENCY
    return results


def plan_status(results: dict[str, TaskOutcome]) -> str:
    done = [r for r in results.values() if r.status == "terminee"]
    if len(done) == len(results):
        return "completed"
    if not done:
        if any(r.status == "echouee" for r in results.values()):
            return "failed"                      # un échec réel prime sur les blocages qui en découlent
        return "blocked" if any(r.status == "bloquee" for r in results.values()) else "failed"
    return "partial"
