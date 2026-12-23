"""Contrats communs Phase 3 (Capability, IntegrationTask, IntegrationResult, permissions)."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

RiskLevel = Literal["low", "moderate", "high", "critical"]
ResultStatus = Literal["success", "error", "pending", "blocked", "needs_info"]

RISK_ORDER = {"low": 0, "moderate": 1, "high": 2, "critical": 3}

# Clés sensibles interdites dans les résultats transmis au LLM.
_SECRET_KEYS = frozenset({"password", "passwd", "secret", "cookie", "cookies", "token", "access_token", "api_key", "authorization", "set-cookie"})


def sanitize_for_llm(obj: Any) -> Any:
    """Supprime récursivement mots de passe, cookies et tokens avant retour au LLM."""
    if isinstance(obj, dict):
        return {
            k: "[masqué]" if str(k).lower() in _SECRET_KEYS else sanitize_for_llm(v)
            for k, v in obj.items()
        }
    if isinstance(obj, list):
        return [sanitize_for_llm(x) for x in obj]
    return obj


@dataclass(frozen=True)
class Capability:
    id: str                         # ex: "browser.inspect_session"
    engine: str                     # ex: "browser"
    task: str                       # ex: "inspect_session"
    description: str
    risk_level: RiskLevel = "low"
    requires_confirmation: bool = False
    requires_auth: bool = False
    idempotent: bool = True         # False pour clic, submit, envoi message, create_issue
    required_params: tuple[str, ...] = ()
    optional_params: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IntegrationTask:
    engine: str
    task: str
    params: dict[str, Any] = field(default_factory=dict)
    constraints: dict[str, Any] = field(default_factory=dict)
    output: list[str] = field(default_factory=list)
    task_id: str = "t1"
    depends_on: list[str] = field(default_factory=list)
    confirmed: bool = False

    def capability_id(self) -> str:
        return f"{self.engine}.{self.task}"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class IntegrationResult:
    status: ResultStatus
    source: str
    data: Any = None
    error: dict[str, Any] | None = None
    requires_confirmation: bool = False
    verification: dict[str, Any] = field(default_factory=lambda: {"performed": False, "result": "not_checked"})
    actions: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "status": self.status,
            "source": self.source,
            "verification": dict(self.verification),
        }
        if self.data is not None:
            out["data"] = sanitize_for_llm(self.data)
        if self.error is not None:
            out["error"] = dict(self.error)
        if self.requires_confirmation:
            out["requires_confirmation"] = True
        if self.actions:
            out["actions"] = list(self.actions)
        return out

    @classmethod
    def fail(
        cls,
        source: str,
        code: str,
        message: str,
        *,
        recoverable: bool = False,
        status: ResultStatus = "error",
        verification_result: str = "failed",
    ) -> "IntegrationResult":
        return cls(
            status=status,
            source=source,
            error={"code": code, "message": message, "recoverable": recoverable},
            verification={"performed": True, "result": verification_result},
        )


class IntegrationEngine(Protocol):
    engine_id: str
    version: str

    def initialize(self) -> None: ...
    def get_capabilities(self) -> list[Capability]: ...
    def execute(self, task: IntegrationTask) -> IntegrationResult: ...
    def get_status(self) -> dict[str, Any]: ...
    def shutdown(self) -> None: ...


def evaluate_permission(cap: Capability, task: IntegrationTask, *, auto_allow_moderate: bool = True) -> dict[str, Any]:
    """Politique de permissions centrale : le Planner ne peut jamais la contourner."""
    if cap.risk_level == "critical":
        return {
            "decision": "block",
            "reason": f"Opération critique « {cap.id} » bloquée par la politique de sécurité.",
            "risk_level": cap.risk_level,
        }
    needs_confirm = cap.requires_confirmation or cap.risk_level == "high" or (
        cap.risk_level == "moderate" and not auto_allow_moderate
    )
    if needs_confirm and not task.confirmed:
        return {
            "decision": "confirm",
            "reason": f"Confirmation requise pour « {cap.id} » (niveau de risque : {cap.risk_level}).",
            "risk_level": cap.risk_level,
        }
    return {"decision": "allow", "reason": "autorisé", "risk_level": cap.risk_level}
