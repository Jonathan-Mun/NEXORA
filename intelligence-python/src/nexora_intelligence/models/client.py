"""Client LLM unifié compatible OpenAI (Gemini, Groq, OpenRouter...) avec fallback."""
from __future__ import annotations

import os
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_a: Any, **_kw: Any) -> None:
        return None


class LLMError(RuntimeError):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class LLMRequest:
    messages: list[dict[str, str]]
    max_tokens: int = 1200
    temperature: float = 0.0
    json_mode: bool = False


@dataclass
class LLMResponse:
    text: str
    provider: str
    model: str
    latency_ms: int


@dataclass
class ProviderSpec:
    name: str
    base_url: str
    api_key_env: str
    model: str
    enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)


class OpenAICompatibleClient:
    def __init__(self, spec: ProviderSpec, timeout: float = 30.0) -> None:
        self.spec = spec
        self.timeout = timeout
        self.url = spec.base_url.rstrip("/") + "/chat/completions"

    def api_key(self) -> str:
        return os.environ.get(self.spec.api_key_env, "").strip()

    def complete(self, req: LLMRequest) -> LLMResponse:
        if httpx is None:
            raise LLMError("httpx non installé")
        key = self.api_key()
        if not key:
            raise LLMError(f"{self.spec.name}: variable {self.spec.api_key_env} absente")
        if not self.spec.model:
            raise LLMError(f"{self.spec.name}: modèle non configuré")

        body: dict[str, Any] = {
            "model": self.spec.model,
            "messages": req.messages,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
        }
        if req.json_mode:
            body["response_format"] = {"type": "json_object"}
        body.update(self.spec.extra)

        t0 = time.perf_counter()
        headers = {"Authorization": f"Bearer {key}"}
        with httpx.Client(timeout=self.timeout) as client:
            try:
                r = client.post(self.url, json=body, headers=headers)
            except httpx.HTTPError as exc:
                raise LLMError(f"{self.spec.name}: erreur réseau ({type(exc).__name__})") from exc
            if r.status_code == 400 and req.json_mode and "response_format" in body:
                body.pop("response_format")
                try:
                    r = client.post(self.url, json=body, headers=headers)
                except httpx.HTTPError as exc:
                    raise LLMError(f"{self.spec.name}: erreur réseau ({type(exc).__name__})") from exc
        if r.status_code == 429:
            try:
                wait = float(r.headers.get("retry-after", "30"))
            except ValueError:
                wait = 30.0
            raise LLMError(f"{self.spec.name}: quota atteint (429)", retry_after=wait)
        if r.status_code >= 400:
            raise LLMError(f"{self.spec.name}: HTTP {r.status_code} {r.text[:180]!r}")
        try:
            content = r.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"{self.spec.name}: réponse invalide") from exc
        if not isinstance(content, str) or not content.strip():
            raise LLMError(f"{self.spec.name}: réponse vide")
        return LLMResponse(
            text=content,
            provider=self.spec.name,
            model=self.spec.model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
        )


class FallbackLLMRouter:
    """Chaîne de fournisseurs chargée depuis config/models.toml."""

    def __init__(self, clients: list[OpenAICompatibleClient]) -> None:
        self.clients = clients
        self.last_used: str = ""

    @classmethod
    def from_config(cls, repo_root: Path, role: str = "planner") -> "FallbackLLMRouter":
        env_file = os.environ.get("NEXORA_ENV_FILE") or str(repo_root / ".env")
        if Path(env_file).is_file():
            load_dotenv(env_file)
        cfg_path = repo_root / "config/models.toml"
        if not cfg_path.is_file():
            return cls([])
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        timeout = float((data.get("gateway") or {}).get("timeout_seconds") or 30)
        order = list((data.get("roles") or {}).get(role) or (data.get("gateway") or {}).get("order") or [])
        providers = data.get("providers") or {}
        clients: list[OpenAICompatibleClient] = []
        for name in order:
            p = providers.get(name)
            if not isinstance(p, dict) or not p.get("enabled", True):
                continue
            if p.get("kind") != "openai_compatible":
                continue
            spec = ProviderSpec(
                name=name,
                base_url=str(p.get("base_url") or ""),
                api_key_env=str(p.get("api_key_env") or ""),
                model=str(p.get("model") or ""),
                enabled=bool(p.get("enabled", True)),
                extra=dict(p.get("extra") or {}),
            )
            clients.append(OpenAICompatibleClient(spec, timeout=timeout))
        return cls(clients)

    def complete(self, req: LLMRequest) -> LLMResponse:
        if not self.clients:
            raise LLMError("Aucun fournisseur LLM configuré dans config/models.toml")
        errs: list[str] = []
        for c in self.clients:
            try:
                resp = c.complete(req)
                self.last_used = f"{resp.provider}/{resp.model}"
                return resp
            except LLMError as exc:
                errs.append(str(exc))
        raise LLMError("Tous les fournisseurs ont échoué : " + " | ".join(errs[:3]))
