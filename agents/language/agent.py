"""Point d'entrée indépendant du module agent « language » (chat conversationnel v2)."""
from __future__ import annotations

from typing import Any

from pilote.agents.contracts import AgentRequest, AgentResponse
from pilote.agents.language import HISTORY, answer


class LanguageModule:
    name = "language"
    model_role = "language"

    def __init__(self) -> None:
        self.history: list[dict[str, str]] = []

    def reset_history(self) -> None:
        self.history.clear()

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse:
        ctx = req.context or {}
        history = list(ctx.get("history")) if isinstance(ctx.get("history"), list) else self.history
        recent = ctx.get("recent") if isinstance(ctx.get("recent"), list) else None
        verified = ctx.get("verified_results") if isinstance(ctx.get("verified_results"), list) else None

        if gateway is None:
            reply = "[mode offline] Agent langage prêt. Relancez sans --offline pour converser avec le modèle."
        else:
            reply = answer(gateway, req.text, history, recent=recent, verified_results=verified)
            if "history" not in ctx:
                self.history.append({"role": "user", "content": req.text})
                self.history.append({"role": "assistant", "content": reply})
                if len(self.history) > HISTORY:
                    self.history = self.history[-HISTORY:]

        return AgentResponse(
            request_id=req.request_id,
            task_id=req.task_id,
            agent=self.name,
            status="success",
            claimed_by_agent={"text": reply, "history_length": len(history)},
            verified_by_system=True,
        )
