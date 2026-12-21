"""CLI de test indépendant et chat dédié par agent NEXORA.

Exemples :
  python -m pilote.agents.standalone --list
  python -m pilote.agents.standalone --agent classifier --text "Ouvre Téléchargements" --offline
  python -m pilote.agents.standalone --agent classifier --interactive
  python -m pilote.agents.standalone --agent repair --text "dpkg was interrupted" --command "sudo apt install vlc"
"""
import argparse
import json
import sys

from pilote.agents.registry import discover_manifests, list_agents, run_agent
from pilote.gateway.factory import build_gateway


def _build_gw(agent: str, offline: bool):
    if offline or agent in ("vision", "execution", "browser"):
        return None
    role = "classifier" if agent == "classifier" else agent
    return build_gateway(role=role)


def main() -> int:
    parser = argparse.ArgumentParser(description="Tester chaque agent NEXORA de manière indépendante")
    parser.add_argument("--list", action="store_true", help="Lister les modules agents découverts")
    parser.add_argument("--agent", help="Identifiant de l'agent à tester")
    parser.add_argument("--text", help="Message unique à envoyer à l'agent")
    parser.add_argument("--command", default="", help="Commande concernée (utile pour repair)")
    parser.add_argument("--offline", action="store_true", help="Utiliser les stubs/règles locales sans API")
    parser.add_argument("--interactive", action="store_true", help="Ouvrir une boucle de chat dédiée à cet agent")
    args = parser.parse_args()

    if args.list:
        manifests = discover_manifests()
        for name in list_agents():
            m = manifests.get(name, {})
            print(f"{name:14} | {m.get('status', 'builtin'):11} | {m.get('owner', '-'):10} | {m.get('name', name)}")
        return 0

    if not args.agent:
        parser.error("--agent est requis (ou utilisez --list).")

    if args.agent not in list_agents():
        parser.error(f"Agent inconnu : {args.agent}. Choix : {', '.join(list_agents())}")

    gw = _build_gw(args.agent, args.offline)
    ctx = {"command": args.command} if args.command else {}

    if args.interactive:
        mode = "OFFLINE" if (args.offline or gw is None) else "MODÈLE"
        print(f"NEXORA — Chat indépendant [{args.agent} | {mode}]. Tapez 'quit' pour sortir.")
        while True:
            try:
                text = input(f"{args.agent}> ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                break
            if not text:
                continue
            if text in ("quit", "exit"):
                break
            resp = run_agent(args.agent, text, context=ctx, gateway=gw, offline=args.offline)
            print(json.dumps(resp.to_protocol_dict(), ensure_ascii=False, indent=2))
        return 0

    if not args.text:
        parser.error("Fournissez --text ou --interactive.")

    resp = run_agent(args.agent, args.text, context=ctx, gateway=gw, offline=args.offline)
    print(json.dumps(resp.to_protocol_dict(), ensure_ascii=False, indent=2))
    return 0 if resp.status == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
