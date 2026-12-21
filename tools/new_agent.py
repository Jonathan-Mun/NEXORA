"""Crée un nouveau module agent indépendant dans agents/<nom>/.
Usage : python tools/new_agent.py <nom> --owner Partenaire --role "Description"
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    parser = argparse.ArgumentParser(description="Créer un nouveau module agent NEXORA")
    parser.add_argument("name", help="Nom court de l'agent (lettres minuscules, chiffres, _)")
    parser.add_argument("--owner", default="Libre")
    parser.add_argument("--role", default="Nouvel agent indépendant NEXORA.")
    args = parser.parse_args()

    slug = args.name.strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]{1,24}", slug):
        raise SystemExit("Nom invalide : utilisez des minuscules/chiffres/_ (ex: browser, monitor).")

    target = ROOT / "agents" / slug
    if target.exists():
        raise SystemExit(f"Le module agents/{slug}/ existe déjà.")
    target.mkdir(parents=True)

    cls_name = "".join(p.capitalize() for p in slug.split("_")) + "Module"
    (target / "manifest.json").write_text(
        json.dumps(
            {
                "id": slug,
                "name": f"Agent {slug}",
                "owner": args.owner,
                "status": "planned",
                "language": "python",
                "model_role": slug,
                "entrypoint": f"agents/{slug}/agent.py",
                "test": f"agents/{slug}/test_agent.py",
                "shared_contracts": ["task.schema.json", "result.schema.json"],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    (target / "README.md").write_text(
        f"# Agent {slug}\n\n{args.role}\n\nTester seul : `python -m pytest agents/{slug}/test_agent.py -q`\n",
        encoding="utf-8",
    )
    (target / "agent.py").write_text(
        f'''"""Module indépendant : {slug}."""
from typing import Any
from pilote.agents.contracts import AgentRequest, AgentResponse


class {cls_name}:
    name = "{slug}"
    model_role = "{slug}"

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse:
        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success",
            claimed_by_agent={{"echo": req.text}},
            verified_by_system=False,
        )
''',
        encoding="utf-8",
    )
    (target / "test_agent.py").write_text(
        f'''"""Tests isolés du module {slug}."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
AGENT_DIR = Path(__file__).resolve().parent
SRC = ROOT / "python" / "src"
for p in (SRC, AGENT_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from pilote.agents.contracts import AgentRequest
from agent import {cls_name}


def test_{slug}_runs():
    mod = {cls_name}()
    res = mod.run(AgentRequest("REQ-1", "TASK-1", "ping"))
    assert res.agent == "{slug}"
    assert res.status == "success"
''',
        encoding="utf-8",
    )
    print(f"Module créé : agents/{slug}/ (manifest.json, README.md, agent.py, test_agent.py)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
