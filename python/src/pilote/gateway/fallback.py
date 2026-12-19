"""Passerelle : essaie les fournisseurs dans l'ordre ; un fournisseur en quota est mis en pause."""
import time
from typing import Callable

from pilote.gateway.base import GatewayError, LLMRequest, LLMResponse, Provider


class Gateway:
    def __init__(self, providers: list[Provider], clock: Callable[[], float] = time.monotonic):
        if not providers:
            raise ValueError("au moins un fournisseur est requis")
        self.providers, self._clock = providers, clock
        self._paused_until: dict[str, float] = {}

    def complete(self, req: LLMRequest) -> LLMResponse:
        errors, now = [], self._clock()
        candidates = [p for p in self.providers if self._paused_until.get(p.name, 0) <= now]
        for p in candidates or self.providers:      # tous en pause : on réessaie quand même
            try:
                return p.complete(req)
            except GatewayError as e:
                errors.append(str(e))
                if e.retry_after:
                    self._paused_until[p.name] = self._clock() + e.retry_after
        raise GatewayError("tous les fournisseurs ont échoué: " + " | ".join(errors))
