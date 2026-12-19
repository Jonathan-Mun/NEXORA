"""Squelette bout en bout en mode texte : saisie -> classificateur -> moteur -> Langage.
Chaque stub sera remplacé par le vrai agent, un par un."""
import time

from pilote.bus.client import EngineClient, EngineError
from pilote.stubs.classifier import classify
from pilote.stubs.language import say


def main() -> None:
    pending: str | None = None      # confirmation_id en attente
    last_task: str | None = None
    try:
        eng = EngineClient()
        eng.connect()
    except EngineError as e:
        print(f"Erreur : {e}")
        return
    print("Pilote (mode texte, agents factices). « quit » pour quitter.")
    with eng:
        while True:
            try:
                text = input("vous> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text in ("quit", "exit"):
                break
            if text == "reprends":
                print("pilote>", say(eng.resume()))
                continue

            t0 = time.perf_counter()
            c = classify(text, pending is not None)
            t1 = time.perf_counter()
            try:
                if c["kind"] == "confirmation":
                    resp = eng.confirm(pending, c["answer"] == "yes")
                    pending = None
                    print("pilote>", say(resp))
                elif c["kind"] == "emergency_stop":
                    pending = None
                    print("pilote>", say(eng.emergency_stop()))
                elif c["kind"] == "cancel":
                    print("pilote>", say(eng.cancel(last_task)) if last_task else "Rien à annuler.")
                elif c["kind"] == "order":
                    for task in c["tasks"]:
                        resp = eng.submit(task["action"], task["params"])
                        last_task = resp.get("task_id")
                        if resp.get("decision") == "confirm":
                            pending = resp["confirmation_id"]
                        print("pilote>", say(resp))
                else:
                    print("pilote> (conversation : Langage n'est pas encore branché)")
            except EngineError as e:
                print(f"Erreur moteur : {e}")
                break
            t2 = time.perf_counter()
            print(f"        [classification {1000*(t1-t0):.0f} ms | moteur {1000*(t2-t1):.0f} ms]")


if __name__ == "__main__":
    main()
