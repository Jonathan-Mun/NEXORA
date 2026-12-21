"""Un tour de conversation : classification -> (plan -> moteur + Garde) -> vérification/réparation,
ou réponse de Langage. La session garde le contexte : dernières actions, leur résultat, dernier échec."""
import json
import os
import re
import shlex
import subprocess
import time
import uuid
from typing import Callable

from pilote.agents.brain import plan_from_classification, run_plan
from pilote.agents.classifier import classify
from pilote.agents.investigator import investigate
from pilote.agents.language import answer
from pilote.agents.paths import folders, normalize
from pilote.agents.repair import clean, diagnose
from pilote.stubs.classifier import _norm
from pilote.stubs.language import say as report

MAX_REPAIRS = 2          # tentatives de réparation automatiques par demande
FIX_WORDS = re.compile(r"\b(corrige|corriger|repare|reparer|resous|resoudre|reessaie|reessayer|retente|refais|fix)\b")


def describe(outcome) -> str:
    return report(outcome.response) if outcome.response else f"Non exécuté : {outcome.detail}."


def _task_desc(task: dict) -> str:
    if task["action"] in ("run_command", "launch_program"):
        return task["params"]["command"]
    p = {k: (v if k != "content" else f"<{len(v)} caractères>") for k, v in task["params"].items()}
    return f"{task['action']} {json.dumps(p, ensure_ascii=False)}"


def _alive(pid, name: str) -> bool:
    """Le processus existe-t-il ? Par son pid (si encore vivant) ou par son nom (programmes qui se relancent)."""
    try:
        if isinstance(pid, int) and os.path.exists(f"/proc/{pid}"):
            with open(f"/proc/{pid}/stat", encoding="utf-8") as f:
                if f.read().rsplit(")", 1)[-1].split()[0] != "Z":          # Z = terminé, pas encore récupéré
                    return True
        return bool(name) and subprocess.run(["pgrep", "-x", name[:15]], capture_output=True, timeout=2).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def verify_launch(name: str, pid, timeout: float = 6.0, step: float = 0.5, clock=time.monotonic, sleep=time.sleep) -> bool:
    """Attend jusqu'à timeout que le processus apparaisse (un logiciel peut mettre quelques secondes à démarrer)."""
    end = clock() + timeout
    while True:
        if _alive(pid, name):
            return True
        if clock() >= end:
            return False
        sleep(step)


def _program_of(task: dict) -> str:
    p = task["params"]
    if task["action"] in ("run_command", "launch_program"):
        try:
            return os.path.basename(shlex.split(p["command"])[0])
        except (ValueError, IndexError):
            return ""
    return str(p.get("app") or p.get("browser") or "") if task["action"] == "open_app" else ""


def _failure_of(outcome, task: dict, goal: str) -> dict | None:
    """Un échec réparable : une commande qui s'est exécutée et a rendu un code de sortie non nul."""
    r = outcome.response or {}
    if outcome.status != "echouee" or task["action"] != "run_command":
        return None
    if r.get("exit_code") in (None, 0) or r.get("timeout") or r.get("cancelled"):
        return None
    return {"goal": goal, "command": task["params"]["command"], "exit_code": r["exit_code"],
            "stderr": r.get("stderr") or ""}


class Session:
    def __init__(self, gateway, engine, confirm_fn: Callable[[dict], bool], out=print, repair_gateway=None, language_gateway=None, investigator_gateway=None):
        self.gw, self.eng, self.confirm_fn, self.out = gateway, engine, confirm_fn, out
        self.repair_gw = repair_gateway or gateway
        self.lang_gw = language_gateway or gateway
        self.invest_gw = investigator_gateway or repair_gateway or gateway
        self.hist: list[dict] = []
        self.recent: list[str] = []                 # « commande -> résultat », pour le contexte du modèle
        self.last_task_id: str | None = None
        self.last_desc: str | None = None
        self.last_failure: dict | None = None

    def say(self, text: str, private: bool = False) -> None:
        self.out(f"pilote> {text}")
        # Une sortie de commande peut contenir des données privées : elle reste à l'écran et n'entre pas dans
        # l'historique (un marqueur de remplacement serait imité par le modèle).
        if not private:
            self.hist.append({"role": "assistant", "content": text})

    def _remember(self, desc: str, outcome) -> None:
        r = outcome.response or {}
        if outcome.status == "terminee":
            res = "réussi"
        elif outcome.status == "echouee" and r.get("exit_code") is not None:
            err = clean(r.get("stderr") or "", max_lines=2, max_chars=160).replace("\n", " ")
            res = f"échec (code {r['exit_code']}) {err}".strip()
        else:
            res = f"{outcome.status} {outcome.detail}".strip()
        self.recent = (self.recent + [f"{desc} -> {res}"])[-6:]

    def _execute(self, plan: dict, tasks: list[dict], goal: str, depth: int) -> None:
        """Exécute un plan, affiche chaque résultat, puis vérifie : un échec déclenche la réparation."""
        try:
            results = run_plan(plan, self.eng, confirm=self.confirm_fn)
        except ValueError as e:
            self.say(f"Je ne peux pas exécuter cela : {e}")
            return
        by_id = {t["id"]: t for t in plan["tasks"]}
        failure = None
        for tid, o in results.items():
            task = by_id[tid]
            shown = bool(o.response and (o.response.get("stdout") or "").strip())
            if o.status == "echouee" and (o.response or {}).get("exit_code"):
                self.say(f"Échec (code {o.response['exit_code']}) : "
                         f"{clean(o.response.get('stderr') or '', 3, 300) or 'aucun détail'}")
            elif o.status == "terminee" and (o.response or {}).get("detached"):
                self.say(self._launched(task, o.response))
            else:
                self.say(describe(o), private=shown)
            self.last_task_id = o.task_id or self.last_task_id
            self._remember(_task_desc(task), o)
            failure = failure or _failure_of(o, task, goal)
        self.last_desc = _task_desc(tasks[-1])
        self.last_failure = failure
        if failure and depth < MAX_REPAIRS:
            self._repair(failure, depth + 1)

    def _launched(self, task: dict, resp: dict) -> str:
        name = _program_of(task)
        if task["action"] == "open_url":
            return "Lancé."
        if verify_launch(name, resp.get("pid")):
            return f"Lancé et vérifié : {name or 'le programme'} tourne (pid {resp.get('pid')})."
        return (f"Lancé, mais je ne trouve aucun processus « {name} » : il s'est peut-être fermé aussitôt ou a échoué. "
                f"Essayez « vérifie si {name} tourne ».")

    def _repair(self, failure: dict, depth: int) -> None:
        d = diagnose(self.repair_gw, failure, self.recent)
        self.say(f"Diagnostic : {d['diagnosis']}")
        steps = d["steps"]
        if not steps:
            return
        self.say("Je propose : " + " puis ".join(f"« {s} »" for s in steps) + ". Chaque commande sera soumise au Garde.")
        tasks = [{"action": "run_command", "params": {"command": normalize(s)}, "description": "réparation"} for s in steps]
        plan = {"plan_id": str(uuid.uuid4()),
                "tasks": [{"id": f"r{i}", "action": "run_command", "params": t["params"], "description": "réparation",
                           **({"depends_on": [f"r{i - 1}"]} if i > 1 else {})} for i, t in enumerate(tasks, 1)]}
        self._execute(plan, tasks, failure["goal"], depth)

    def _step(self, command: str, launch: bool = False) -> dict:
        """Une étape de l'enquêteur : Garde (+ confirmation) puis exécution ; renvoie statut et sortie."""
        plan = {"plan_id": str(uuid.uuid4()),
                "tasks": [{"id": "e1", "action": "launch_program" if launch else "run_command",
                   "params": {"command": normalize(command)}, "description": "enquête"}]}
        try:
            o = run_plan(plan, self.eng, confirm=self.confirm_fn)["e1"]
        except ValueError as e:
            return {"status": "refuse", "output": str(e)}
        r = o.response or {}
        self._remember(command, o)
        self.last_task_id = o.task_id or self.last_task_id
        if o.status == "terminee" and r.get("detached"):
            task = {"action": "launch_program", "params": {"command": normalize(command)}}
            return {"status": "ok", "output": self._launched(task, r)}
        if o.status == "terminee":
            return {"status": "ok", "output": r.get("stdout") or r.get("stderr") or ""}
        if r.get("exit_code") is not None:
            return {"status": "echec", "output": f"code {r['exit_code']} : {r.get('stderr') or r.get('stdout') or ''}"}
        return {"status": "refuse", "output": o.detail or o.status}

    def _investigate(self, goal: str) -> None:
        home = os.path.expanduser("~")
        ctx = {"home": home, "cwd": os.getcwd(), "dossiers": folders(),
               "recent": self.recent[-4:]}
        self.say("Je procède par étapes.")
        final = investigate(self.invest_gw, goal, self._step, ctx, show=lambda c: self.out(f"        · {c}"))
        self.say(final)

    def _run(self, c: dict, goal: str) -> None:
        for t in c["tasks"]:
            if t["action"] in ("run_command", "launch_program"):
                t["params"]["command"] = normalize(t["params"]["command"])
        try:
            plan = plan_from_classification(c)
        except ValueError as e:
            self.say(f"Je ne peux pas exécuter cela : {e}")
            return
        self._execute(plan, c["tasks"], goal, 0)

    def handle(self, text: str) -> dict:
        """Retourne les durées (ms) pour l'affichage."""
        t0 = time.perf_counter()
        # « corrige le problème » : réparation directe du dernier échec, sans passer par le modèle de classification.
        if self.last_failure and len(text.split()) <= 6 and FIX_WORDS.search(_norm(text)):
            self.hist.append({"role": "user", "content": text})
            f, self.last_failure = self.last_failure, None
            self._repair(f, 1)
            return {"kind": "repair", "classify_ms": 0, "rest_ms": int(1000 * (time.perf_counter() - t0)), "error": None}
        # Le classificateur ne voit que les phrases de l'utilisateur : les réponses de Langage
        # (parfois fausses) ne doivent pas influencer ses décisions.
        user_msgs = [m["content"] for m in self.hist if m["role"] == "user"][-8:]
        # Le dernier message de Pilote (question, site proposé...) : « oui », « celui-là », « sur brave » s'y rapportent.
        last_a = next((m["content"] for m in reversed(self.hist) if m["role"] == "assistant"), "")
        asked = last_a[-300:] or None
        ctx = {"pending_confirmation": False, "last_task": self.last_desc, "history": user_msgs,
               "recent": self.recent, "last_assistant": asked, "cwd": os.getcwd(),
               "home": os.path.expanduser("~"), "dossiers": folders()}
        c = classify(self.gw, text, ctx)
        t1 = time.perf_counter()
        kind = c["kind"]
        past = list(self.hist)                       # historique SANS le message courant
        self.hist.append({"role": "user", "content": text})

        if kind == "emergency_stop":
            self.say(report(self.eng.emergency_stop()))
        elif kind == "cancel":
            self.say(report(self.eng.cancel(self.last_task_id)) if self.last_task_id else "Rien à annuler.")
        elif kind == "investigate":
            self._investigate(c["goal"])
        elif kind in ("order", "correction"):
            self._run(c, text)
        elif kind == "mixed":
            self._run(c, text)
            self.say(answer(self.lang_gw, c["chat_text"], past, self.recent))
        elif kind == "chat":
            self.say(answer(self.lang_gw, text, past, self.recent))
        else:
            if "tous les fournisseurs" in c.get("error", ""):
                self.say("Le modèle est indisponible (quota ou réseau), réessayez dans une minute.")
            else:
                self.say("Je n'ai pas compris, pouvez-vous reformuler ?")
        t2 = time.perf_counter()
        return {"kind": kind, "classify_ms": int(1000 * (t1 - t0)), "rest_ms": int(1000 * (t2 - t1)),
                "error": c.get("error")}
