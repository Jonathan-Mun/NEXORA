"""Faux fournisseur pour tester sans réseau : réponses programmées, pannes simulées."""
from pilote.gateway.base import GatewayError, LLMRequest, LLMResponse


class FakeProvider:
    def __init__(self, name: str = "fake", reply: str = "(réponse simulée)", fail_times: int = 0):
        self.name, self.reply, self.fail_times, self.calls = name, reply, fail_times, 0

    def complete(self, req: LLMRequest) -> LLMResponse:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise GatewayError(f"{self.name}: panne simulée")
        return LLMResponse(text=self.reply, provider=self.name, model="fake", latency_ms=1)
