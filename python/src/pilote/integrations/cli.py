"""CLI autonome Phase 3 : inspecter les moteurs ou tester un moteur seul."""
from __future__ import annotations

import argparse
import json
import sys

from pilote.integrations import ExecutionManager, build_default_registry
from pilote.integrations.contracts import IntegrationTask


def main() -> int:
    parser = argparse.ArgumentParser(description="NEXORA Phase 3 — Registre et test autonome des moteurs")
    parser.add_argument("--status", action="store_true", help="Afficher l'état réel de chaque moteur Phase 3")
    parser.add_argument("--capabilities", action="store_true", help="Lister les capacités exposées au Planner")
    parser.add_argument("--engine", help="Tester un moteur seul (browser, youtube, spotify, whatsapp, github)")
    parser.add_argument("--task", help="Nom de la tâche du moteur (ex: search_repositories)")
    parser.add_argument("--params", default="{}", help="Paramètres JSON de la tâche")
    parser.add_argument("--confirm", action="store_true", help="Marquer la tâche comme confirmée")
    args = parser.parse_args()

    reg = build_default_registry()
    if args.capabilities:
        print(json.dumps(reg.describe_for_planner(), indent=2, ensure_ascii=False))
        return 0

    if args.engine and args.task:
        mgr = ExecutionManager(reg)
        params = json.loads(args.params)
        res = mgr.execute_task(IntegrationTask(engine=args.engine, task=args.task, params=params, confirmed=args.confirm))
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        return 0 if res.status in ("success", "pending") else 1

    print(json.dumps(reg.get_status_all(), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
