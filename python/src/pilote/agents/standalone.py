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
                if text.lower() in ("annule", "annuler", "laisse tomber", "cancel"):
                    pending_resume = None
                    print("Demande en attente annulée.")
                    continue
                if text.startswith("{"):
                    pending_resume = None
                else:
                    call_ctx["resume_from"] = pending_resume
                    call_ctx["user_clarification"] = text
                    rctx = pending_resume.get("resume_context") or {}
                    orig = str(rctx.get("original_text", "")).strip()
                    if args.agent in ("classifier", "browser") and orig:
                        m_mail = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text)
                        replacement = m_mail.group(0) if m_mail else text
                        patched = re.sub(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]*\.{2,}", replacement, orig)
                        query = patched if patched != orig else f"{orig} (précision utilisateur : {text})"
                    elif args.agent == "execution" and rctx.get("action"):
                        r_action = rctx["action"]
                        r_params = dict(rctx.get("params") or {})
                        missing_fields = list(pending_resume.get("missing_fields") or [])
                        if missing_fields == ["content"]:
                            r_params["content"] = text
                        elif missing_fields == ["path"]:
                            r_params["path"] = text
                        elif missing_fields == ["folder"]:
                            r_params["folder"] = text
                        elif missing_fields == ["app"]:
                            r_params["app"] = text
                        elif missing_fields == ["percent_or_delta"]:
                            m_num = re.search(r"([+-]?\d{1,3})", text)
                            if m_num:
                                r_params.pop("percent", None)
                                r_params.pop("delta", None)
                                if text.lstrip().startswith(("+", "-")) or any(w in text.lower() for w in ("baisse", "monte", "diminue", "augmente")):
                                    v = int(m_num.group(1))
                                    r_params["delta"] = -abs(v) if "baisse" in text.lower() or "diminue" in text.lower() else v
                                else:
                                    r_params["percent"] = int(m_num.group(1))
                        call_ctx["action"] = r_action
                        call_ctx["params"] = r_params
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
