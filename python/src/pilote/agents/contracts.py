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
    status: str                           # success | failed | blocked | cancelled
    claimed_by_agent: dict[str, Any]
    verified_by_system: bool = False
    objective_reached: bool = False
    error: str | None = None

    def to_protocol_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "task_id": self.task_id,
            "agent": self.agent,
            "status": self.status,
            "claimed_by_agent": self.claimed_by_agent,
            "verified_by_system": self.verified_by_system,
            "objective_reached": self.objective_reached,
            "error": self.error,
        }


class AgentModule(Protocol):
    name: str
    model_role: str

    def run(self, req: AgentRequest, gateway: Any = None) -> AgentResponse: ...
