"""Point d'entrée indépendant du module agent « investigator ».
Ce fichier sert de façade isolée : il permet de développer et tester « investigator »
sans importer ni modifier les autres agents.
"""
from __future__ import annotations

from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse


class InvestigatorModule:
    name = "investigator"
    model_role = "investigator"

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse:
        # Délégation vers l'implémentation actuelle (pilote.agents.investigator)
        from pilote.agents.registry import run_agent

        return run_agent(self.name, req.text, context=req.context, gateway=gateway)
