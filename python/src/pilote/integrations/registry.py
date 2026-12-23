"""Registre central des moteurs d'intégration Phase 3."""
from __future__ import annotations

from typing import Any

from pilote.integrations.contracts import Capability, IntegrationEngine


class IntegrationRegistry:
    def __init__(self) -> None:
        self._engines: dict[str, IntegrationEngine] = {}
        self._capabilities: dict[str, Capability] = {}

    def register(self, engine: IntegrationEngine) -> None:
        eid = engine.engine_id
        self._engines[eid] = engine
        for cap in engine.get_capabilities():
            self._capabilities[cap.id] = cap

    def get_engine(self, engine_id: str) -> IntegrationEngine | None:
        return self._engines.get(engine_id)

    def get_capability(self, capability_id: str) -> Capability | None:
        return self._capabilities.get(capability_id)

    def list_engines(self) -> list[str]:
        return sorted(self._engines.keys())

    def list_capabilities(self, engine_id: str | None = None) -> list[Capability]:
        caps = list(self._capabilities.values())
        if engine_id:
            caps = [c for c in caps if c.engine == engine_id]
        return sorted(caps, key=lambda c: c.id)

    def describe_for_planner(self) -> list[dict[str, Any]]:
        """Expose uniquement les capacités fonctionnelles au Planner (sans détails internes)."""
        return [
            {
                "id": c.id,
                "engine": c.engine,
                "task": c.task,
                "description": c.description,
                "risk_level": c.risk_level,
                "requires_confirmation": c.requires_confirmation,
                "required_params": list(c.required_params),
                "optional_params": list(c.optional_params),
            }
            for c in self.list_capabilities()
        ]

    def get_status_all(self) -> dict[str, dict[str, Any]]:
        return {eid: eng.get_status() for eid, eng in sorted(self._engines.items())}
