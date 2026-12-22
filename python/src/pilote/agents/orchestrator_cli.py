"""Interface CLI interactive de l'écosystème NEXORA complet (sans audio ni vision).

Exemples :
  python -m pilote.agents.orchestrator_cli --offline
  python -m pilote.agents.orchestrator_cli --show-events
  python -m pilote.agents.orchestrator_cli --text "baisse le volume de 15%" --offline
"""
from __future__ import annotations

import argparse
import json
import sys

from pilote.agents.orchestrator import EcosystemOrchestrator
from pilote.gateway.factory import build_gateway


def _build_gateways(offline: bool) -> dict:
    if offline:
        return {}
    gws = {}
    for role in ("classifier", "language", "investigator", "repair"):
        try:
            gws[role] = build_gateway(role=role)
        except Exception:
            gws[role] = None
    return gws


def main() -> int:
    parser = argparse.ArgumentParser(description="Tester l'écosystème inter-agents NEXORA")
    parser.add_argument("--text", help="Message unique à envoyer à l'écosystème")
    parser.add_argument("--offline", action="store_true", help="Mode hors-ligne sans appels API")
    parser.add_argument("--show-events", action="store_true", help="Afficher la trace des messages inter-agents")
    parser.add_argument("--json", action="store_true", help="Afficher la réponse JSON complète")
    args = parser.parse_args()

    orch = EcosystemOrchestrator(gateways=_build_gateways(args.offline), offline=args.offline)

    def _display(out: dict) -> None:
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return
        total_ms = out.get("total_ms", 0)
        models = ", ".join(out.get("models_used") or []) or "local / sans modèle"
        print(f"NEXORA [{out['status']} | {total_ms} ms | modèles: {models}] > {out['reply']}")
        if args.show_events and out.get("events"):
            for e in out["events"]:
                extra = []
                if e.get("model"):
                    extra.append(f"modèle={e['model']}")
                if "duration_ms" in e:
                    extra.append(f"{e['duration_ms']} ms")
                suffix = f" ({', '.join(extra)})" if extra else ""
                print(f"  · {e['from']} -> {e['to']} [{e['event']}] {e.get('detail', '')}{suffix}")

    if args.text:
        _display(orch.handle(args.text))
        return 0

    mode = "OFFLINE" if args.offline else "MODÈLE"
    print(f"NEXORA — Écosystème complet [{mode}] (audio & vision en attente). Tapez 'reset' ou 'quit'.")
    while True:
        try:
            text = input("nexora> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not text:
            continue
        if text in ("quit", "exit"):
            break
        if text == "reset":
            orch.reset()
            print("Contexte et mémoire de l'écosystème réinitialisés.")
            continue
        _display(orch.handle(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
