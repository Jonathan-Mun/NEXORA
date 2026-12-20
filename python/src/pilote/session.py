"""Un tour de conversation : classification -> (plan -> moteur + Garde) ou réponse de Langage."""
import json
import os
import time
from typing import Callable

from pilote.agents.brain import plan_from_classification, run_plan
from pilote.agents.classifier import classify
from pilote.agents.language import answer
from pilote.stubs.language import say as report


def describe(outcome) -> str:
    return report(outcome.response) if outcome.response else f"Non exécuté : {outcome.detail}."


def _task_desc(task: dict) -> str:
    if task["action"] == "run_command":
        return task["params"]["command"]
    return f"{task['action']} {json.dumps(task['params'], ensure_ascii=False)}"


class Session:
    def __init__(self, gateway, engine, confirm_fn: Callable[[dict], bool], out=print):
        self.gw, self.eng, self.confirm_fn, self.out = gateway, engine, confirm_fn, out
        self.hist: list[dict] = []
        self.last_task_id: str | None = None
        self.last_desc: str | None = None

    def say(self, text: str, private: bool = False) -> None:
        self.out(f"pilote> {text}")
        # Une sortie de commande peut contenir des données privées : elle reste à l'écran.
        self.hist.append({"role": "assistant",
                          "content": "(résultat de la commande affiché à l'écran)" if private else text})

    def _run(self, c: dict) -> None:
        try:
            results = run_plan(plan_from_classification(c), self.eng, confirm=self.confirm_fn)
        except ValueError as e:
            self.say(f"Je ne peux pas exécuter cela : {e}")
            return
        for o in results.values():
            shown = bool(o.response and (o.response.get("stdout") or "").strip())
            self.say(describe(o), private=shown)
            self.last_task_id = o.task_id or self.last_task_id
        self.last_desc = _task_desc(c["tasks"][-1])

    def handle(self, text: str) -> dict:
        """Retourne les durées (ms) pour l'affichage."""
        t0 = time.perf_counter()
        # Le classificateur ne voit que les phrases de l'utilisateur : les réponses de Langage
        # (parfois fausses) ne doivent pas influencer ses décisions.
        user_msgs = [m["content"] for m in self.hist if m["role"] == "user"][-3:]
        ctx = {"pending_confirmation": False, "last_task": self.last_desc,
               "history": user_msgs, "cwd": os.getcwd()}
        c = classify(self.gw, text, ctx)
        t1 = time.perf_counter()
        kind = c["kind"]
        past = list(self.hist)                       # historique SANS le message courant
        self.hist.append({"role": "user", "content": text})

        if kind == "emergency_stop":
            self.say(report(self.eng.emergency_stop()))
        elif kind == "cancel":
            self.say(report(self.eng.cancel(self.last_task_id)) if self.last_task_id else "Rien à annuler.")
        elif kind in ("order", "correction"):
            self._run(c)
        elif kind == "mixed":
            self._run(c)
            self.say(answer(self.gw, c["chat_text"], past))
        elif kind == "chat":
            self.say(answer(self.gw, text, past))
        else:
            if "tous les fournisseurs" in c.get("error", ""):
                self.say("Le modèle est indisponible (quota ou réseau), réessayez dans une minute.")
            else:
                self.say("Je n'ai pas compris, pouvez-vous reformuler ?")
        t2 = time.perf_counter()
        return {"kind": kind, "classify_ms": int(1000 * (t1 - t0)), "rest_ms": int(1000 * (t2 - t1)),
                "error": c.get("error")}
