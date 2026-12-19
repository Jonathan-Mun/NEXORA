"""Évalue un classificateur sur tests/fixtures/classifier_cases.jsonl.
Usage : python tools/eval_classifier.py [stub|llm]"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
cases = [json.loads(l) for l in (ROOT / "tests/fixtures/classifier_cases.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
mode = sys.argv[1] if len(sys.argv) > 1 else "stub"

if mode == "llm":
    from pilote.agents.classifier import classify as _c
    from pilote.gateway.factory import build_gateway
    gw = build_gateway()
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


kind_ok = task_ok = 0
for c in cases:
    got = agent(c["text"], c["ctx"])
    exp = c["expect"]
    k = got.get("kind") == exp["kind"]
    t = k and same_tasks(exp.get("tasks", []), got.get("tasks", [])) \
        and (exp.get("answer") in (None, got.get("answer")))
    kind_ok += k
    task_ok += bool(t)
    if not t:
        print(f"ÉCHEC {c['id']:4} {c['text']!r}\n      attendu {exp}\n      obtenu  {got}")
n = len(cases)
print(f"\n{mode}: kind {kind_ok}/{n} | complet {task_ok}/{n} ({100*task_ok//n} %)")
