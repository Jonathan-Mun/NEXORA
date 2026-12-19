"""Contrat commun à tous les fournisseurs de modèles."""
from dataclasses import dataclass, field
from typing import Protocol


class GatewayError(Exception):
    """Erreur d'un fournisseur (réseau, délai, quota, réponse invalide)."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after      # secondes avant de réessayer (quota)


@dataclass
class LLMRequest:
    messages: list[dict]                 # [{"role": "user", "content": "..."}]
    max_tokens: int = 512
    temperature: float = 0.0
    json_mode: bool = False
    tags: dict = field(default_factory=dict)


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: int


class Provider(Protocol):
    name: str

    def complete(self, req: LLMRequest) -> LLMResponse: ...
