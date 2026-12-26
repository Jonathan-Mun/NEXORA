"""Interface CLI / JSON du moteur agentique NEXORA V4.0.

Exemples :
  python3 -m nexora_intelligence.engine.cli --execute --show-events
  python3 -m nexora_intelligence.engine.cli --execute --json --prompt "Vérifie ma RAM et mes processus"
  python3 -m nexora_intelligence.engine.cli --execute --sandbox off --approval on-request
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from nexora_intelligence.engine.agent_loop import create_default_loop
from nexora_intelligence.engine.unified_exec import bwrap_available


def _interactive_confirm(action: str, reason: str, prefix_rule: list[str], human_only: bool) -> str:
    tag = "ACTION CRITIQUE" if human_only else "Confirmation"
    pref = f" | règle réutilisable : {' '.join(prefix_rule)}" if (prefix_rule and not human_only) else ""
    choices = "[o=oui / N=non]" if human_only else "[o=une fois / t=toujours ce préfixe / N=non]"
    sys.stderr.write(f"\n[{tag}] {action} — {reason}{pref}\nContinuer ? {choices} : ")
    sys.stderr.flush()
    try:
        line = sys.stdin.readline().strip().lower()
    except EOFError:
        return "deny"
    if line in ("t", "toujours", "prefix") and not human_only:
        return "prefix"
    if line in ("o", "oui", "y", "yes"):
        return "once"
    return "deny"


def _print_event(ev: dict[str, Any]) -> None:
    kind = ev.get("type")
    if kind == "llm_call":
        tok_str = f" | ~{ev['est_tokens']} tok" if ev.get("est_tokens") else ""
        sys.stderr.write(f"  [tour {ev.get('step')}] {ev.get('tool_count')} outil(s){tok_str}\n")
    elif kind == "tool_start":
        args = json.dumps(ev.get("arguments") or {}, ensure_ascii=False)
        if len(args) > 140:
            args = args[:140] + "..."
        sys.stderr.write(f"  -> {ev.get('name')} {args}\n")
    elif kind == "tool_result":
        st = "OK" if ev.get("ok") else "ERR"
        extra = ""
        if ev.get("exit_code") is not None:
            extra += f" exit={ev['exit_code']}"
        if ev.get("changed_files"):
            extra += f" modifiés={len(ev['changed_files'])}"
        if ev.get("error"):
            extra += f" | {str(ev['error'])[:120]}"
        elif not ev.get("ok") and ev.get("output_preview"):
            extra += f" | {str(ev['output_preview'])[:140]}"
        elif ev.get("ok") and ev.get("output_len"):
            extra += f" ({ev['output_len']} chars)"
        sys.stderr.write(f"  <- [{st}] {ev.get('name')} ({ev.get('duration_ms')} ms){extra}\n")
    sys.stderr.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="NEXORA V4.0 — Moteur Agentique Unifié")
    parser.add_argument("--execute", action="store_true", help="Active l'exécution réelle (sinon dry-run)")
    parser.add_argument("--sandbox", choices=["auto", "bwrap", "off"], default="auto")
    parser.add_argument("--approval", choices=["on-request", "never", "always"], default="on-request")
    parser.add_argument("--max-steps", type=int, default=16)
    parser.add_argument("--show-events", action="store_true")
    parser.add_argument("--json", action="store_true", help="Sortie JSON structurée (UI / TTS)")
    parser.add_argument("--prompt", type=str, default=None, help="Exécute une seule demande et quitte")
    args = parser.parse_args(argv)

    root = Path(os.environ.get("NEXORA_ROOT") or Path.cwd()).resolve()
    on_event = _print_event if (args.show_events and not args.json) else None
    confirm_fn = None if args.json else _interactive_confirm

    loop = create_default_loop(
        root,
        sandbox_mode=args.sandbox,
        approval_policy=args.approval,
        max_steps=args.max_steps,
        confirm_fn=confirm_fn,
        on_event=on_event,
    )

    history: list[dict[str, Any]] = []
    if args.prompt:
        res = loop.run_turn(args.prompt, history=history, dry_run=not args.execute)
        if args.json:
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
        else:
            print(res["reply"])
        return 0 if res.get("ok") else 1

    sb = "bwrap" if (args.sandbox in ("auto", "bwrap") and bwrap_available()) else "off"
    print(f"NEXORA V4.5 (Dialogue naturel d'égal à égal + outils vérifiés) — mode={'EXÉCUTION RÉELLE' if args.execute else 'DRY-RUN'} | sandbox={sb}")
    print("Tapez 'quit' pour quitter.")
    while True:
        try:
            prompt = input("nexora-v4> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not prompt:
            continue
        if prompt in ("quit", "exit"):
            break
        res = loop.run_turn(prompt, history=history, dry_run=not args.execute)
        if args.json:
            sys.stdout.write(json.dumps(res, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        else:
            print(res["reply"])
        history.append({"role": "user", "content": prompt})
        history.append({"role": "assistant", "content": res["reply"]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
