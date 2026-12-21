"""CLI de test indépendant et chat dédié par agent NEXORA.

Exemples :
  python -m pilote.agents.standalone --list
  python -m pilote.agents.standalone --agent classifier --text "Ouvre Téléchargements" --offline
  python -m pilote.agents.standalone --agent classifier --interactive
  python -m pilote.agents.standalone --agent repair --text "dpkg was interrupted" --command "sudo apt install vlc"
"""
import argparse
import json
import re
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
        history: list[dict[str, str]] = []
        pending_resume: dict | None = None
        hint = "Tapez 'reset' pour effacer la mémoire, 'quit' pour sortir." if args.agent == "language" else "Tapez 'quit' pour sortir."
        print(f"NEXORA — Chat indépendant [{args.agent} | {mode}]. {hint}")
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
            if text == "reset":
                history.clear()
                pending_resume = None
                print("Mémoire de conversation effacée.")
                continue
            call_ctx = {**ctx, "history": list(history)} if args.agent == "language" else dict(ctx)
            query = text
            if pending_resume is not None:
                call_ctx["resume_from"] = pending_resume
                call_ctx["user_clarification"] = text
                orig = str((pending_resume.get("resume_context") or {}).get("original_text", "")).strip()
                if orig and args.agent == "classifier":
                    patched = re.sub(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]*\.{2,}", text, orig)
                    query = patched if patched != orig else f"{orig} (précision utilisateur : {text})"
                pending_resume = None
            resp = run_agent(args.agent, query, context=call_ctx, gateway=gw, offline=args.offline)
            if args.agent == "language" and resp.status == "success":
                reply = str(resp.claimed_by_agent.get("text", ""))
                history.append({"role": "user", "content": text})
                history.append({"role": "assistant", "content": reply})
                if len(history) > 30:
                    history = history[-30:]
            print(json.dumps(resp.to_protocol_dict(), ensure_ascii=False, indent=2))
            if resp.status == "needs_info" and resp.needs_info:
                pending_resume = resp.needs_info
                print(f"[INFO REQUISE] {resp.needs_info.get('question', '')}")
        return 0

    if not args.text:
        parser.error("Fournissez --text ou --interactive.")

    resp = run_agent(args.agent, args.text, context=ctx, gateway=gw, offline=args.offline)
    print(json.dumps(resp.to_protocol_dict(), ensure_ascii=False, indent=2))
    return 0 if resp.status == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
