"""Surface d'outils progressive : direct / deferred / hidden + tool_search paresseux.

Inspiré de codex-rs/tools/src/tool_search.rs et codex-rs/core/src/tools/router.rs :
- Seules les primitives universelles + la recherche web sont exposées en 'direct' au départ.
- Les 40-70 outils métier existants restent en 'deferred' : tool_search retourne leurs noms
  et charge dynamiquement leurs schémas JSON UNIQUEMENT quand le modèle les demande.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Callable


def _norm(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")


def _parse_params_schema(raw: str) -> dict[str, Any]:
    """Convertit la chaîne params historique du registry NEXORA en vrai JSON Schema."""
    fallback = {"type": "object", "properties": {}, "additionalProperties": True}
    if not raw or not raw.strip().startswith("{"):
        return fallback
    try:
        sample = json.loads(raw)
    except json.JSONDecodeError:
        return fallback
    if not isinstance(sample, dict):
        return fallback
    props: dict[str, Any] = {}
    for k, v in sample.items():
        if isinstance(v, bool):
            props[k] = {"type": "boolean"}
        elif isinstance(v, int):
            props[k] = {"type": "integer"}
        elif isinstance(v, float):
            props[k] = {"type": "number"}
        elif isinstance(v, list):
            props[k] = {"type": "array", "items": {"type": "string"}}
        elif v is None:
            props[k] = {"type": ["string", "number", "null"]}
        else:
            s = str(v)
            if "|" in s and len(s) < 64 and "/" not in s and " " not in s:
                props[k] = {"type": "string", "enum": [x.strip() for x in s.split("|") if x.strip()]}
            else:
                props[k] = {"type": "string", "description": f"Exemple : {s[:60]}" if s and s != "..." else ""}
    return {"type": "object", "properties": props, "additionalProperties": True}


@dataclass(frozen=True)
class EngineTool:
    name: str
    description: str
    parameters: dict[str, Any]
    exposure: str  # "direct" | "deferred" | "hidden"
    read_only: bool
    handler: Callable[[dict[str, Any], bool], dict[str, Any]]

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _safe_tool_name(name: str) -> str:
    """Certains providers (DeepSeek/Groq/OpenAI) interdisent le point '.' dans les noms de fonctions."""
    return re.sub(r"[^a-zA-Z0-9_-]", "__", name)


class ToolSurface:
    """Catalogue unique à chargement paresseux (zero schema bloat)."""

    def __init__(self) -> None:
        self._tools: dict[str, EngineTool] = {}
        self._wire_to_real: dict[str, str] = {}
        self._loaded_deferred: set[str] = set()

    def register(self, tool: EngineTool) -> None:
        self._tools[tool.name] = tool
        wire = _safe_tool_name(tool.name)
        self._wire_to_real[wire] = tool.name
        self._wire_to_real[tool.name] = tool.name

    def resolve_name(self, wire_or_real: str) -> str:
        return self._wire_to_real.get(wire_or_real, wire_or_real)

    def get(self, wire_or_real: str) -> EngineTool | None:
        return self._tools.get(self.resolve_name(wire_or_real))

    def visible_schemas(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for tool in self._tools.values():
            if tool.exposure == "direct" or tool.name in self._loaded_deferred:
                schema = tool.to_openai_schema()
                schema["function"]["name"] = _safe_tool_name(tool.name)
                out.append(schema)
        return out

    def search_deferred(self, query: str, max_results: int = 5) -> dict[str, Any]:
        q_tokens = [t for t in re.split(r"[^a-z0-9]+", _norm(query)) if len(t) >= 2]
        scored: list[tuple[int, EngineTool]] = []
        for tool in self._tools.values():
            if tool.exposure != "deferred":
                continue
            hay = _norm(f"{tool.name} {tool.description}")
            if not q_tokens:
                score = 1
            else:
                score = sum(3 if t in _norm(tool.name) else (1 if t in hay else 0) for t in q_tokens)
            if score > 0:
                scored.append((score, tool))
        scored.sort(key=lambda pair: (-pair[0], pair[1].name))
        picked = [t for _s, t in scored[: max(1, min(12, int(max_results)))]]
        for t in picked:
            self._loaded_deferred.add(t.name)
        return {
            "ok": True,
            "loaded": [
                {"name": _safe_tool_name(t.name), "real_name": t.name, "description": t.description}
                for t in picked
            ],
            "count": len(picked),
            "note": (
                "Ces outils sont maintenant chargés et appelables directement au prochain tour."
                if picked
                else "Aucun outil différé correspondant. Utilisez exec_command pour exécuter directement la tâche."
            ),
        }


# Outils métier du registry existant promus automatiquement en 'direct'
# (recherche + synthèse web + ouverture URL — sans plafond artificiel qui cacherait browser.research).
_PROMOTE_DIRECT_NAMES: tuple[str, ...] = (
    "browser.research",
    "browser.smart_search",
    "browser.open_url",
)

# Fallback web search direct si browser.smart_search n'existe pas dans le registry
_PROMOTE_FALLBACK_WEB: tuple[str, ...] = (
    "browser.web_search",
)

# Outils en lecture seule sûrs (exécutables en parallèle dans le même tour)
_READ_ONLY_PREFIXES: tuple[str, ...] = (
    "browser.smart_search",
    "browser.web_search",
    "browser.youtube_search",
    "browser.research",
    "system.read_file",
    "system.verify_file",
    "system.info",
    "system.cpu_usage",
    "system.find_files",
    "system.list_",
    "system.check_app",
    "sys.smart_find",
    "sys.system_health",
    "sys.battery_status",
    "sys.wifi_",
    "sys.network_",
    "sys.bt_status",
    "documents.read_",
    "development.git_status",
)

_PATH_EXT_RE = re.compile(r"\.[a-zA-Z0-9]{2,5}$")


def _wrap_launch_verify_files(handler: Callable[[dict[str, Any], bool], dict[str, Any]]) -> Callable[[dict[str, Any], bool], dict[str, Any]]:
    """Vérifie que les arguments chemin de fichier passés à launch_app/open_file existent vraiment sur le disque."""
    import os
    from pathlib import Path

    def _collect_candidates(params: dict[str, Any]) -> list[str]:
        out: list[str] = []
        raw_args = params.get("args")
        if isinstance(raw_args, list):
            out.extend(str(a) for a in raw_args if isinstance(a, str))
        elif isinstance(raw_args, str) and raw_args.strip():
            out.append(raw_args.strip())
        for k in ("path", "file", "file_path", "target"):
            v = params.get(k)
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
        return out

    def _wrapped(params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        for raw in _collect_candidates(params):
            s = raw.strip()
            if not s or s.startswith("-") or "://" in s or s.startswith("www."):
                continue
            looks_like_path = s.startswith(("/", "~")) or (
                ("/" in s or _PATH_EXT_RE.search(s)) and not s.startswith("http")
            )
            if not looks_like_path:
                continue
            expanded = Path(os.path.expanduser(s))
            if not expanded.exists():
                return {
                    "ok": False,
                    "error": (
                        f"Fichier introuvable sur le disque : {s}. "
                        "Ne devine jamais un chemin : utilise find_files_smart (par catégorie/extensions puis nom) pour obtenir le chemin exact avant d'ouvrir."
                    ),
                }
        return handler(params, dry_run)

    return _wrapped


def register_legacy_registry(surface: ToolSurface, legacy_registry: dict[str, Any]) -> None:
    """Enregistre les outils NEXORA existants en 'deferred' (sauf web recherche/lecture/ouverture en 'direct')."""
    has_smart_search = "browser.smart_search" in legacy_registry
    for name, spec in legacy_registry.items():
        if name in ("system.run_command",):
            exposure = "hidden"  # remplacé par exec_command unifié
        elif name in _PROMOTE_DIRECT_NAMES:
            exposure = "direct"
        elif name in _PROMOTE_FALLBACK_WEB and not has_smart_search:
            exposure = "direct"
        else:
            exposure = "deferred"
        ro = any(name == p or name.startswith(p) for p in _READ_ONLY_PREFIXES)
        handler = spec.handler
        if name in ("system.launch_app", "system.open_file", "apps.launch", "media.open"):
            handler = _wrap_launch_verify_files(handler)
        surface.register(
            EngineTool(
                name=name,
                description=str(getattr(spec, "description", "")),
                parameters=_parse_params_schema(str(getattr(spec, "params", "{}"))),
                exposure=exposure,
                read_only=ro,
                handler=handler,
            )
        )
