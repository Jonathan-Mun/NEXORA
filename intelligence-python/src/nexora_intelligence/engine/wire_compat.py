"""Adaptateur multi-providers & sanitisation filaire (inspiré chat-wire-compat).

Gère :
- Le tool calling natif OpenAI-compatible (DeepSeek V4, Groq, Gemini, OpenRouter, locaux).
- Le fallback transparent si un modèle renvoie des appels d'outils en JSON texte ou refuse 'tools'.
- La sanitisation par endpoint :
    * retire reasoning_effort / service_tier / store / verbosity quand non supportés
    * retire reasoning_content sur les messages assistant avec tool_calls pour les providers stricts
      (ex: Groq), tout en le conservant pour DeepSeek en mode thinking multi-tours.
"""
from __future__ import annotations

import json
import os
import re
import time
import tomllib
import uuid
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


# Champs souvent rejetés par les endpoints Chat Completions tiers
_STRIP_UNSUPPORTED_FIELDS: tuple[str, ...] = (
    "service_tier",
    "store",
    "verbosity",
)

# Endpoints qui rejettent reasoning_content echoed sur les messages assistant tool_calls
_PROVIDERS_REJECTING_REASONING_CONTENT: tuple[str, ...] = (
    "groq",
    "api.groq.com",
    "openai",
    "api.openai.com",
    "generativelanguage.googleapis.com",
    "together",
    "fireworks",
)

# Endpoints qui exigent ou tolèrent reasoning_content (DeepSeek thinking multi-tours)
_PROVIDERS_KEEPING_REASONING_CONTENT: tuple[str, ...] = (
    "deepseek",
    "api.deepseek.com",
)


class WireError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after


@dataclass
class ToolCallItem:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""


@dataclass
class WireResponse:
    text: str
    tool_calls: list[ToolCallItem] = field(default_factory=list)
    reasoning_content: str | None = None
    provider: str = ""
    model: str = ""
    latency_ms: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    raw_message: dict[str, Any] = field(default_factory=dict)

    def to_assistant_message(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant"}
        if self.text:
            msg["content"] = self.text
        else:
            msg["content"] = "" if not self.tool_calls else None
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in self.tool_calls
            ]
        if self.reasoning_content:
            msg["reasoning_content"] = self.reasoning_content
        return msg


@dataclass
class WireProviderSpec:
    name: str
    base_url: str
    api_key_env: str
    model: str
    enabled: bool = True
    extra: dict[str, Any] = field(default_factory=dict)
    supports_native_tools: bool = True


def _is_deepseek_target(name: str, base_url: str, model: str) -> bool:
    blob = f"{name} {base_url} {model}".lower()
    return any(tok in blob for tok in _PROVIDERS_KEEPING_REASONING_CONTENT)


def _rejects_reasoning_content(name: str, base_url: str) -> bool:
    blob = f"{name} {base_url}".lower()
    if any(tok in blob for tok in _PROVIDERS_KEEPING_REASONING_CONTENT):
        return False
    return any(tok in blob for tok in _PROVIDERS_REJECTING_REASONING_CONTENT)


def sanitize_messages_for_provider(
    messages: list[dict[str, Any]],
    *,
    provider_name: str = "",
    base_url: str = "",
    model: str = "",
) -> list[dict[str, Any]]:
    """Nettoie les messages selon les quirks exacts du provider (pattern chat-wire-compat)."""
    is_deepseek = _is_deepseek_target(provider_name, base_url, model)
    strip_rc = _rejects_reasoning_content(provider_name, base_url) or not is_deepseek
    cleaned: list[dict[str, Any]] = []
    for raw in messages:
        if not isinstance(raw, dict):
            continue
        msg = dict(raw)
        if strip_rc and "reasoning_content" in msg:
            msg.pop("reasoning_content", None)
        # Sur DeepSeek avec tool_calls en mode thinking, reasoning_content absent ne doit pas être null
        if is_deepseek and msg.get("role") == "assistant" and msg.get("reasoning_content") is None:
            msg.pop("reasoning_content", None)
        # Normalise content None uniquement si tool_calls présent
        if msg.get("content") is None and not msg.get("tool_calls"):
            msg["content"] = ""
        # Assure que function.arguments est bien une chaîne JSON valide
        if isinstance(msg.get("tool_calls"), list):
            fixed_tcs = []
            for tc in msg["tool_calls"]:
                if not isinstance(tc, dict):
                    continue
                tc_copy = dict(tc)
                fn = tc_copy.get("function")
                if isinstance(fn, dict):
                    fn_copy = dict(fn)
                    args = fn_copy.get("arguments")
                    if isinstance(args, dict):
                        fn_copy["arguments"] = json.dumps(args, ensure_ascii=False)
                    elif args is None:
                        fn_copy["arguments"] = "{}"
                    tc_copy["function"] = fn_copy
                fixed_tcs.append(tc_copy)
            msg["tool_calls"] = fixed_tcs
        cleaned.append(msg)
    return cleaned


def sanitize_body_for_provider(
    body: dict[str, Any],
    *,
    provider_name: str = "",
    base_url: str = "",
    model: str = "",
) -> dict[str, Any]:
    """Supprime les métadonnées OpenAI Responses incompatibles avec Chat Completions."""
    out = dict(body)
    for key in _STRIP_UNSUPPORTED_FIELDS:
        out.pop(key, None)
    # DeepSeek V4 et certains endpoints tiers refusent reasoning_effort s'il vient d'un autre profil
    if _is_deepseek_target(provider_name, base_url, model):
        out.pop("reasoning_effort", None)
    # Ne pas envoyer parallel_tool_calls si aucun outil n'est présent
    if not out.get("tools"):
        out.pop("tool_choice", None)
        out.pop("parallel_tool_calls", None)
    return out


def _safe_parse_args(raw: Any) -> tuple[dict[str, Any], str]:
    if isinstance(raw, dict):
        return raw, json.dumps(raw, ensure_ascii=False)
    if not isinstance(raw, str) or not raw.strip():
        return {}, "{}"
    txt = raw.strip()
    try:
        parsed = json.loads(txt)
        if isinstance(parsed, dict):
            return parsed, txt
        return {"value": parsed}, txt
    except json.JSONDecodeError:
        # Tentative d'extraction du premier objet JSON équilibré
        start = txt.find("{")
        end = txt.rfind("}")
        if start != -1 and end > start:
            try:
                parsed = json.loads(txt[start : end + 1])
                if isinstance(parsed, dict):
                    return parsed, txt[start : end + 1]
            except json.JSONDecodeError:
                pass
        return {"_raw": txt}, txt


def extract_fallback_tool_calls(text: str, allowed_names: set[str] | None = None) -> tuple[list[ToolCallItem], str]:
    """Extrait des tool_calls JSON si un modèle sans function calling natif les écrit dans le texte."""
    if not text or ("{" not in text):
        return [], text
    stripped = text.strip()
    # Repère bloc json ou objet direct
    candidates: list[str] = []
    for m in re.finditer(r"(?:json\s+)?(\{[\s\S]*?\})\s*(?:$|\n)", stripped):
        candidates.append(m.group(1))
    if stripped.startswith("{") and stripped.endswith("}"):
        candidates.insert(0, stripped)

    for cand in candidates:
        try:
            obj = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        raw_calls: list[dict[str, Any]] = []
        if isinstance(obj.get("tool_calls"), list):
            raw_calls = [c for c in obj["tool_calls"] if isinstance(c, dict)]
        elif isinstance(obj.get("tool"), str):
            raw_calls = [{"name": obj["tool"], "arguments": obj.get("arguments") or obj.get("input") or obj.get("params") or {}}]
        elif isinstance(obj.get("action"), str) and any(k in obj for k in ("arguments", "input", "params", "args")):
            raw_calls = [{"name": obj["action"], "arguments": obj.get("arguments") or obj.get("input") or obj.get("params") or obj.get("args") or {}}]
        if not raw_calls:
            continue
        calls: list[ToolCallItem] = []
        for rc in raw_calls:
            fn = rc.get("function") if isinstance(rc.get("function"), dict) else rc
            name = str(fn.get("name") or rc.get("name") or "").strip()
            if not name:
                continue
            if allowed_names is not None and name not in allowed_names:
                continue
            args, raw_args = _safe_parse_args(fn.get("arguments") if "arguments" in fn else rc.get("arguments", {}))
            calls.append(ToolCallItem(id=str(rc.get("id") or f"call_{uuid.uuid4().hex[:10]}"), name=name, arguments=args, raw_arguments=raw_args))
        if calls:
            return calls, ""
    return [], text


def parse_chat_completion_response(
    payload: dict[str, Any],
    *,
    provider: str = "",
    model: str = "",
    latency_ms: int = 0,
    allowed_tool_names: set[str] | None = None,
) -> WireResponse:
    choice = (payload.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    raw_content = msg.get("content")
    text = raw_content.strip() if isinstance(raw_content, str) else ""
    reasoning_content = msg.get("reasoning_content")
    if not isinstance(reasoning_content, str) or not reasoning_content.strip():
        reasoning_content = None

    tool_calls: list[ToolCallItem] = []
    for raw_tc in (msg.get("tool_calls") or []):
        if not isinstance(raw_tc, dict):
            continue
        fn = raw_tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        args, raw_args = _safe_parse_args(fn.get("arguments"))
        tool_calls.append(
            ToolCallItem(
                id=str(raw_tc.get("id") or f"call_{uuid.uuid4().hex[:10]}"),
                name=name,
                arguments=args,
                raw_arguments=raw_args,
            )
        )

    if not tool_calls and text:
        fallback_calls, remaining_text = extract_fallback_tool_calls(text, allowed_names=allowed_tool_names)
        if fallback_calls:
            tool_calls = fallback_calls
            text = remaining_text

    usage = payload.get("usage") or {}
    return WireResponse(
        text=text,
        tool_calls=tool_calls,
        reasoning_content=reasoning_content,
        provider=provider,
        model=model,
        latency_ms=latency_ms,
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
        raw_message=msg,
    )


class WireClient:
    """Client HTTP OpenAI-compatible avec retry automatique sur champs rejetés."""

    def __init__(self, spec: WireProviderSpec, timeout: float = 60.0) -> None:
        self.spec = spec
        self.timeout = timeout
        self.url = spec.base_url.rstrip("/") + "/chat/completions"

    def api_key(self) -> str:
        return os.environ.get(self.spec.api_key_env, "").strip()

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] = "auto",
        max_tokens: int = 2048,
        temperature: float = 0.0,
        json_mode: bool = False,
    ) -> WireResponse:
        if httpx is None:
            raise WireError("httpx non installé")
        key = self.api_key()
        if not key:
            raise WireError(f"{self.spec.name}: variable {self.spec.api_key_env} absente")
        if not self.spec.model:
            raise WireError(f"{self.spec.name}: modèle non configuré")

        clean_msgs = sanitize_messages_for_provider(
            messages,
            provider_name=self.spec.name,
            base_url=self.spec.base_url,
            model=self.spec.model,
        )
        body: dict[str, Any] = {
            "model": self.spec.model,
            "messages": clean_msgs,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode and not tools:
            body["response_format"] = {"type": "json_object"}
        if tools and self.spec.supports_native_tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        body.update(self.spec.extra)
        body = sanitize_body_for_provider(
            body,
            provider_name=self.spec.name,
            base_url=self.spec.base_url,
            model=self.spec.model,
        )

        allowed_names: set[str] | None = None
        if tools:
            allowed_names = {
                str((t.get("function") or {}).get("name") or "")
                for t in tools
                if isinstance(t, dict)
            }
            allowed_names.discard("")

        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        t0 = time.perf_counter()

        with httpx.Client(timeout=self.timeout) as client:
            r = self._post_with_compat_retry(client, body, headers)

        if r.status_code == 429:
            try:
                wait = float(r.headers.get("retry-after", "30"))
            except ValueError:
                wait = 30.0
            raise WireError(
                f"{self.spec.name}: quota atteint (429), réessaie dans {max(1, int(round(wait)))}s",
                status_code=429,
                retry_after=wait,
            )
        if r.status_code >= 400:
            raise WireError(f"{self.spec.name}: HTTP {r.status_code} {r.text[:240]!r}", status_code=r.status_code)

        try:
            payload = r.json()
        except ValueError as exc:
            raise WireError(f"{self.spec.name}: JSON invalide reçu") from exc

        resp = parse_chat_completion_response(
            payload,
            provider=self.spec.name,
            model=self.spec.model,
            latency_ms=int((time.perf_counter() - t0) * 1000),
            allowed_tool_names=allowed_names,
        )
        if not resp.text and not resp.tool_calls:
            raise WireError(f"{self.spec.name}: réponse vide (ni texte ni tool_call)")
        return resp

    def _shrink_messages_for_413(self, body: dict[str, Any]) -> bool:
        msgs = body.get("messages")
        if not isinstance(msgs, list) or len(msgs) <= 2:
            return False
        changed = False
        keep_tail = 1 if len(msgs) <= 4 else 2
        limit = max(1, len(msgs) - keep_tail)
        for i in range(1, limit):
            m = msgs[i]
            if not isinstance(m, dict):
                continue
            c = m.get("content")
            if isinstance(c, str) and len(c) > 260:
                m["content"] = c[:140] + "\n...[compacté]...\n" + c[-80:]
                changed = True
        # Si toujours énorme, compacter aussi les sorties tool récentes
        if not changed:
            for m in msgs[1:]:
                if isinstance(m, dict) and m.get("role") in ("tool", "assistant"):
                    c = m.get("content")
                    if isinstance(c, str) and len(c) > 600:
                        m["content"] = c[:300] + "\n...[tronqué TPM]...\n" + c[-200:]
                        changed = True
        return changed

    def _post_with_compat_retry(self, client: Any, body: dict[str, Any], headers: dict[str, str]) -> Any:
        current = dict(body)
        if isinstance(body.get("messages"), list):
            current["messages"] = [dict(m) if isinstance(m, dict) else m for m in body["messages"]]
        retried_tool_use_failed = False
        retried_429 = False
        for _attempt in range(4):
            try:
                r = client.post(self.url, json=current, headers=headers)
            except httpx.HTTPError as exc:
                raise WireError(f"{self.spec.name}: erreur réseau ({type(exc).__name__})") from exc
            if r.status_code == 429 and not retried_429:
                try:
                    wait = float(r.headers.get("retry-after", "0"))
                except ValueError:
                    wait = 0.0
                if 0 < wait <= 5.0:
                    retried_429 = True
                    time.sleep(wait)
                    continue
                return r
            if r.status_code == 413:
                if self._shrink_messages_for_413(current):
                    continue
                return r
            if r.status_code != 400:
                return r
            low = r.text.lower()
            changed = False
            if "tool_use_failed" in low and not retried_tool_use_failed:
                retried_tool_use_failed = True
                current["temperature"] = 0.0
                current.pop("parallel_tool_calls", None)
                msgs = list(current.get("messages") or [])
                msgs.append({
                    "role": "system",
                    "content": "Rappel technique : si tu appelles un outil, renvoie des arguments JSON strictement valides (guillemets et barres obliques correctement échappés).",
                })
                current["messages"] = msgs
                changed = True
            if not changed:
                for opt in ("response_format", "reasoning_effort", "parallel_tool_calls", "tool_choice", "tools"):
                    if opt in current and opt in low:
                        current.pop(opt, None)
                        if opt == "tools":
                            current.pop("tool_choice", None)
                        changed = True
                        break
            if not changed and "reasoning_content" in low:
                for m in current.get("messages") or []:
                    if isinstance(m, dict) and "reasoning_content" in m:
                        m.pop("reasoning_content", None)
                        changed = True
            if not changed:
                return r
        return r


class WireRouter:
    """Routeur multi-providers chargé depuis config/models.toml."""

    def __init__(self, clients: list[WireClient]) -> None:
        self.clients = clients
        self.last_used: str = ""

    @classmethod
    def from_config(cls, repo_root: Path, role: str = "planner", timeout: float | None = None) -> "WireRouter":
        env_file = os.environ.get("NEXORA_ENV_FILE") or str(repo_root / ".env")
        if Path(env_file).is_file():
            load_dotenv(env_file)
        cfg_path = repo_root / "config" / "models.toml"
        if not cfg_path.is_file():
            return cls([])
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        cfg_timeout = float(timeout or (data.get("gateway") or {}).get("timeout_seconds") or 60)
        order = list((data.get("roles") or {}).get(role) or (data.get("gateway") or {}).get("order") or [])
        providers = data.get("providers") or {}
        clients: list[WireClient] = []
        for name in order:
            p = providers.get(name)
            if not isinstance(p, dict) or not p.get("enabled", True):
                continue
            if p.get("kind") != "openai_compatible":
                continue
            spec = WireProviderSpec(
                name=name,
                base_url=str(p.get("base_url") or ""),
                api_key_env=str(p.get("api_key_env") or ""),
                model=str(p.get("model") or ""),
                enabled=bool(p.get("enabled", True)),
                extra=dict(p.get("extra") or {}),
                supports_native_tools=bool(p.get("supports_native_tools", True)),
            )
            clients.append(WireClient(spec, timeout=max(cfg_timeout, 45.0)))
        return cls(clients)

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] = "auto",
        max_tokens: int = 2048,
        temperature: float = 0.0,
        json_mode: bool = False,
    ) -> WireResponse:
        if not self.clients:
            raise WireError("Aucun fournisseur LLM configuré dans config/models.toml")
        errs: list[str] = []
        for c in self.clients:
            try:
                resp = c.chat(
                    messages,
                    tools=tools,
                    tool_choice=tool_choice,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    json_mode=json_mode,
                )
                self.last_used = f"{resp.provider}/{resp.model}"
                return resp
            except WireError as exc:
                errs.append(str(exc))
        raise WireError("Tous les fournisseurs ont échoué : " + " | ".join(errs[:3]))
