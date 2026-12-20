"""Évalue un classificateur sur tests/fixtures/classifier_cases.jsonl.
Usage : python tools/eval_classifier.py [stub|llm]
Les pannes de passerelle (réseau, quota) sont comptées à part : elles ne mesurent pas le modèle."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
cases = [json.loads(l) for l in (ROOT / "tests/fixtures/classifier_cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
mode = sys.argv[1] if len(sys.argv) > 1 else "stub"

if mode == "llm":
    from pilote.agents.classifier import classify as _c
    from pilote.gateway.factory import build_gateway
    gw = build_gateway(order=[sys.argv[2]] if len(sys.argv) > 2 else None)
    agent = lambda text, ctx: _c(gw, text, ctx)
else:
    from pilote.stubs.classifier import classify as _s
    agent = lambda text, ctx: _s(text, ctx.get("pending_confirmation", False))


def same_tasks(exp, got):
    if len(exp) != len(got):
        return False
    for e, g in zip(exp, got):
        if e["action"] != g.get("action"):
            return False
        if any(g.get("params", {}).get(k) != v for k, v in e.get("params", {}).items()):
            return False
    return True


kind_ok = task_ok = infra = done = 0
lat, infra_ids = [], []
try:
    for c in cases:
        if mode == "llm":
            time.sleep(4)                        # reste sous le quota gratuit
        for wait in (0, 20, 40, 60):
            if wait:
                print(f"  quota atteint, pause {wait} s puis nouvel essai ({c['id']})")
                time.sleep(wait)
            t0 = time.perf_counter()
            got = agent(c["text"], c["ctx"])
            if "429" not in got.get("error", ""):
                break
        lat.append(time.perf_counter() - t0)
        if got.get("error", "").startswith("tous les fournisseurs"):
            infra += 1
            infra_ids.append(c["id"])
            print(f"PANNE {c['id']:4} {got['error']}")
            continue
        done += 1
        exp = got_exp = c["expect"]
        k = got.get("kind") == exp["kind"]
        t = k and same_tasks(exp.get("tasks", []), got.get("tasks", [])) \
            and (exp.get("answer") in (None, got.get("answer")))
        kind_ok += k
        task_ok += bool(t)
        if not t:
            print(f"ÉCHEC {c['id']:4} {c['text']!r}\n      attendu {exp}\n      obtenu  {got}")
except KeyboardInterrupt:
    print("\n(interrompu : score partiel)")

if lat:
    print(f"\nlatence moyenne {1000*sum(lat)/len(lat):.0f} ms | max {1000*max(lat):.0f} ms")
if infra:
    print(f"{infra} cas non évalués à cause de pannes de passerelle : {', '.join(infra_ids)}")
if done:
    print(f"{mode}: kind {kind_ok}/{done} | complet {task_ok}/{done} ({100*task_ok//done} %)  [{len(cases)} cas au total]")
