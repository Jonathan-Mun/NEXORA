"""Contrat commun à tous les agents modulaires de NEXORA."""
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class AgentRequest:
    request_id: str
    task_id: str
    text: str
    context: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResponse:
    request_id: str
    task_id: str
    agent: str
    status: str                           # success | failed | blocked | cancelled | needs_info
    claimed_by_agent: dict[str, Any]
    verified_by_system: bool = False
    objective_reached: bool = False
    error: str | None = None
    needs_info: dict[str, Any] | None = None

    @classmethod
    def ask_user(
        cls,
        request_id: str,
        task_id: str,
        agent: str,
        question: str,
        missing_fields: list[str],
        resume_context: dict[str, Any] | None = None,
        claimed_by_agent: dict[str, Any] | None = None,
    ) -> "AgentResponse":
        """Contrat universel permettant à n'importe quel agent de demander une précision avant de terminer."""
        return cls(
            request_id=request_id,
            task_id=task_id,
            agent=agent,
            status="needs_info",
            claimed_by_agent=claimed_by_agent or {},
            verified_by_system=True,
            objective_reached=False,
            needs_info={
                "question": question,
                "missing_fields": list(missing_fields),
                "resume_context": dict(resume_context or {}),
            },
        )

    def to_protocol_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "request_id": self.request_id,
            "task_id": self.task_id,
            "agent": self.agent,
            "status": self.status,
            "claimed_by_agent": self.claimed_by_agent,
            "verified_by_system": self.verified_by_system,
            "objective_reached": self.objective_reached,
            "error": self.error,
        }
        if self.needs_info is not None:
            out["needs_info"] = self.needs_info
        return out


class AgentModule(Protocol):
    name: str
    model_role: str

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse: ...
