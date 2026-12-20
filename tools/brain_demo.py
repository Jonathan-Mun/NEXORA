"""Démo du Cerveau contre le vrai moteur. Moteur en dry-run : rien ne s'exécute vraiment."""
from pilote.agents.brain import plan_status, run_plan
from pilote.bus.client import EngineClient

plan = {"plan_id": "demo", "tasks": [
    {"id": "heure", "action": "date", "params": {}, "description": "Donner l'heure"},
    {"id": "dossier", "action": "pwd", "params": {}, "depends_on": ["heure"]},
    {"id": "liste", "action": "run_command", "params": {"command": "ls /tmp"}, "description": "Lister /tmp"},
    {"id": "interdit", "action": "run_command", "params": {"command": "sudo bash"}},
    {"id": "suite", "action": "date", "params": {}, "depends_on": ["interdit"]},
]}


def ask(resp):
    cmd = " ".join([resp["program"], *resp["args"]])
    return input(f"  Confirmer « {cmd} » ? (oui/non) ").strip().lower() in ("oui", "yes", "o")


with EngineClient() as eng:
    results = run_plan(plan, eng, confirm=ask)
for r in results.values():
    print(f"{r.id:10} {r.status:9} {r.detail}")
print("Bilan du plan :", plan_status(results))
