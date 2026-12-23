"""Architecture unifiée Classifier + Task Graph Planner LLM pour NEXORA (v11).

Compatible nativement avec pilote.gateway.base.Provider / _TrackingGateway :
    resp = gateway.complete(LLMRequest(messages=..., max_tokens=..., temperature=0.0, json_mode=True))
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pilote.gateway.base import LLMRequest

VALID_SCOPES = {"external_web", "local_machine", "both", "chat"}
VALID_FRESHNESS = {"realtime", "recent", "evergreen"}
VALID_PROFILES = {"news_web", "general_web", "technical", "academic", "media", "repo", "local"}
VALID_KINDS = {"integration", "agent", "reply"}
LOCAL_AGENTS = {"investigator", "repair", "executor", "execution", "language"}

_DAYS_FR = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
_MONTHS_FR = [
    "", "janvier", "février", "mars", "avril", "mai", "juin",
    "juillet", "août", "septembre", "octobre", "novembre", "décembre",
]

_PLACEHOLDER_HOSTS = ("example.com", "example.org", "exemple.com", "mon-site.com", "your-domain")


def french_now_label(now: datetime | None = None) -> str:
    dt = now or datetime.now()
    return f"{_DAYS_FR[dt.weekday()]} {dt.day} {_MONTHS_FR[dt.month]} {dt.year}, {dt.hour:02d}:{dt.minute:02d}"


@dataclass
class ContextSnapshot:
    raw_prompt: str
    now_label: str
    iso_date: str
    history: list[dict[str, str]] = field(default_factory=list)
    session_state: dict[str, Any] = field(default_factory=dict)
    capabilities: list[str] = field(default_factory=list)
    capability_specs: list[dict[str, Any]] = field(default_factory=list)

    def _format_capabilities(self) -> str:
        if self.capability_specs:
            lines: list[str] = []
            for c in self.capability_specs:
                cid = str(c.get("id") or "")
                if not cid:
                    continue
                req = list(c.get("required_params") or [])
                opt = list(c.get("optional_params") or [])
                desc = str(c.get("description") or "").replace("\n", " ").strip()[:120]
                p_txt = f"req={req} opt={opt}" if (req or opt) else ""
                lines.append(f"- {cid} ({p_txt}): {desc}")
            return "\n".join(lines)
        return ", ".join(sorted(self.capabilities))

    def to_prompt_block(self) -> str:
        hist_lines: list[str] = []
        for msg in self.history[-8:]:
            role = str(msg.get("role") or "user")
            content = str(msg.get("content") or "").replace("\n", " ").strip()
            if len(content) > 280:
                content = content[:277] + "..."
            if content:
                hist_lines.append(f"- {role}: {content}")
        hist_text = "\n".join(hist_lines) if hist_lines else "(aucun historique)"

        st = {k: v for k, v in self.session_state.items() if v not in (None, "", [], {})}
        st_text = json.dumps(st, ensure_ascii=False)[:1000] if st else "{}"

        return (
            f"DATE RÉELLE: {self.now_label} (ISO: {self.iso_date})\n"
            f"ÉTAT DE SESSION: {st_text}\n"
            f"HISTORIQUE RÉCENT:\n{hist_text}\n"
            f"CAPACITÉS DISPONIBLES:\n{self._format_capabilities()}\n"
            f"PROMPT ACTUEL: {self.raw_prompt}"
        )


@dataclass
class PlannedStep:
    id: str
    kind: str
    target: str
    params: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    bind_as: str = ""
    parallel: bool = False
    goal: str = ""
    expected_output: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "target": self.target,
            "params": self.params,
            "depends_on": self.depends_on,
            "bind_as": self.bind_as,
            "parallel": self.parallel,
            "goal": self.goal,
            "expected_output": self.expected_output,
        }


@dataclass
class ExecutionPlan:
    rewritten_request: str
    target_scope: str
    freshness: str
    source_profile: str
    confidence: float
    steps: list[PlannedStep] = field(default_factory=list)
    fallback_used: bool = False
    raw_model: str = ""
    warnings: list[str] = field(default_factory=list)
    error: str = ""

    def to_contract_dict(self) -> dict[str, Any]:
        return {
            "rewritten_request": self.rewritten_request,
            "target_scope": self.target_scope,
            "freshness": self.freshness,
            "source_profile": self.source_profile,
            "confidence": round(self.confidence, 2),
            "steps": [s.to_dict() for s in self.steps],
            "fallback_used": self.fallback_used,
            "warnings": self.warnings,
            **({"error": self.error} if self.error else {}),
        }


PLANNER_SYSTEM_PROMPT = """Tu es le Classifier et Task Graph Planner central de NEXORA.
Ta mission : comprendre L'INTENTION RÉELLE du prompt (même court, elliptique, avec fautes ou multi-étapes), résoudre toute référence au contexte/historique/date réelle, et produire UN OBJET JSON STRICT décrivant le plan d'exécution ordonné.

RÈGLES ABSOLUES :
1. Réponds UNIQUEMENT en JSON valide (aucun texte avant ni après, pas de balises markdown).
2. Résous toujours les pronoms et ellipses avec HISTORIQUE RÉCENT et ÉTAT DE SESSION :
   - ex: après "Le Real madrid joue aujourd'hui ?", "bah verifie mme sur internet" devient "Vérifier sur internet si le Real Madrid joue aujourd'hui (DATE RÉELLE)".
   - ex: après un `find_media`, "télécharge les 5" utilise `from_ref="$state.last_media_results[:5]"`.
   - ex: après un dépôt GitHub consulté, "de quoi parle ce dépôt ?" utilise `deep_research.inspect_github_repo`.
3. Utilise la DATE RÉELLE pour toute question temporelle ("aujourd'hui", "demain", "dernier", "actuel", "cette semaine", "2026"...).
4. Choisis `target_scope` avec précision :
   - `external_web` : faits externes, actualités, sport, météo, versions de logiciels/noyaux, recherche web, médias, dépôts GitHub. INTERDIT d'utiliser `investigator` pour cela.
   - `local_machine` : diagnostic de LA machine de l'utilisateur ("mon PC", "ma RAM", "mon disque", "quel noyau j'utilise", "mes processus", "ma batterie"). Utiliser `kind="agent", target="investigator"`.
   - `both` : combine action web ET action locale.
   - `chat` : pure salutation, remerciement, blague, discussion générale sans fait récent à vérifier ni action.
5. Choisis `freshness` et `source_profile` :
   - `realtime` + `news_web` : match du jour, horaires, météo, actualités du jour, prix/cours.
   - `recent` + `news_web` ou `technical` : nouvelle version (ex: noyau Linux 7.0, Rust 1.85), annonces récentes.
   - `evergreen` + `academic` : articles scientifiques, arXiv, cours de fond.
   - `evergreen` + `media` : photos, fonds d'écran, images, livres, musiques libres.
   - `evergreen` + `repo` : dépôts GitHub, README, releases.
6. Dès qu'il y a un fait vérifiable, une actualité ou une recherche web, utilise `deep_research.search` avec 2 requêtes précises `queries` (FR + EN si pertinent, avec la date exacte si `realtime`).
7. Découpe TOUJOURS les prompts multi-étapes en `steps` ordonnées avec `depends_on`, `bind_as` et `from_ref` :
   - ex: "Trouve moi une photo de naruto puis télécharge les 5 et met dans le dossier Naruto"
     -> s1: `downloader.find_media` (`query="naruto"`, `kind="wallpaper"`, `max_results=5`, `bind_as="media"`)
     -> s2: `downloader.download_file` (`from_ref="$media.results[:5]"`, `subdir="Naruto"`, `parallel=true`, `depends_on=["s1"]`)
   - Mets un nom de dossier simple dans `subdir` (jamais de `..` ni `/`).
   - N'invente JAMAIS une URL (`example.com`, `<url>`).
8. N'utilise que des `target` présents dans CAPACITÉS DISPONIBLES (ou `investigator` pour `local_machine`, ou `reply` pour `chat`).

SCHÉMA JSON EXACT :
{
  "rewritten_request": "demande autonome complète",
  "target_scope": "external_web | local_machine | both | chat",
  "freshness": "realtime | recent | evergreen",
  "source_profile": "news_web | general_web | technical | academic | media | repo | local",
  "confidence": 0.92,
  "steps": [
    {
      "id": "s1",
      "kind": "integration | agent | reply",
      "target": "moteur.capacite ou investigator ou reply",
      "params": {},
      "depends_on": [],
      "bind_as": "",
      "parallel": false,
      "goal": "but précis de cette sous-tâche",
      "expected_output": "données attendues"
    }
  ]
}

EXEMPLES :
- Prompt: "Le Real madrid joue aujourd'hui ?" (date: 23 décembre 2026)
  -> {"rewritten_request":"Vérifier si le Real Madrid joue un match aujourd'hui le 23 décembre 2026","target_scope":"external_web","freshness":"realtime","source_profile":"news_web","confidence":0.97,"steps":[{"id":"s1","kind":"integration","target":"deep_research.search","params":{"queries":["Real Madrid match 23 décembre 2026","Real Madrid schedule December 23 2026"],"freshness":"realtime","source_profile":"news_web","max_sources":6,"read_top":3},"depends_on":[],"bind_as":"search","parallel":false,"goal":"Trouver le calendrier/match du jour du Real Madrid","expected_output":"Date, heure et adversaire vérifiés"}]}
- Prompt: "Trouve moi une photo de naruto puis télécharge les 5 et met dans le dossier Naruto"
  -> {"rewritten_request":"Trouver 5 fonds d'écran de Naruto puis les télécharger dans ~/Téléchargements/Naruto","target_scope":"external_web","freshness":"evergreen","source_profile":"media","confidence":0.96,"steps":[{"id":"s1","kind":"integration","target":"downloader.find_media","params":{"query":"naruto","kind":"wallpaper","max_results":5},"depends_on":[],"bind_as":"media","parallel":false,"goal":"Récupérer 5 liens directs d'images Naruto","expected_output":"Liste de 5 URLs vérifiables"},{"id":"s2","kind":"integration","target":"downloader.download_file","params":{"from_ref":"$media.results[:5]","subdir":"Naruto"},"depends_on":["s1"],"bind_as":"downloads","parallel":true,"goal":"Créer le dossier Naruto si absent et télécharger les 5 images dedans","expected_output":"Chemins locaux vérifiés dans ~/Téléchargements/Naruto"}]}
- Prompt: "fait une recherche profond sur le noyau linux 7.0"
  -> {"rewritten_request":"Faire une recherche approfondie sur les nouveautés et l'état du noyau Linux 7.0","target_scope":"external_web","freshness":"recent","source_profile":"news_web","confidence":0.96,"steps":[{"id":"s1","kind":"integration","target":"deep_research.search","params":{"queries":["noyau Linux 7.0 nouveautés","Linux kernel 7.0 release features"],"freshness":"recent","source_profile":"news_web","max_sources":6,"read_top":3},"depends_on":[],"bind_as":"search","parallel":false,"goal":"Trouver des sources récentes fiables sur Linux 7.0","expected_output":"Faits datés et sources vérifiées"}]}
- Prompt: "quel noyau linux j'utilise sur mon pc"
  -> {"rewritten_request":"Identifier la version du noyau Linux installée sur le PC local","target_scope":"local_machine","freshness":"evergreen","source_profile":"local","confidence":0.95,"steps":[{"id":"s1","kind":"agent","target":"investigator","params":{"goal":"Vérifier la version locale du noyau Linux (uname -a)"},"depends_on":[],"bind_as":"local_info","parallel":false,"goal":"Lire la version locale du noyau","expected_output":"Sortie uname vérifiée"}]}
- Prompt: "bonjour ça va ?"
  -> {"rewritten_request":"Saluer l'utilisateur","target_scope":"chat","freshness":"evergreen","source_profile":"general_web","confidence":0.98,"steps":[{"id":"s1","kind":"reply","target":"reply","params":{},"depends_on":[],"bind_as":"","parallel":false,"goal":"Répondre poliment","expected_output":"Salutation courte"}]}
"""


def _extract_text(resp: Any) -> str:
    if resp is None:
        return ""
    if isinstance(resp, str):
        return resp
    if isinstance(resp, dict):
        for k in ("text", "content", "reply", "output"):
            if resp.get(k):
                return str(resp[k])
        choices = resp.get("choices")
        if isinstance(choices, list) and choices:
            msg = (choices[0] or {}).get("message") or {}
            return str(msg.get("content") or (choices[0] or {}).get("text") or "")
        return ""
    for attr in ("text", "content", "reply", "output"):
        v = getattr(resp, attr, None)
        if isinstance(v, str) and v.strip():
            return v
    return str(resp)


def call_gateway_complete(
    gw: Any,
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 1100,
    json_mode: bool = True,
    tags: dict[str, Any] | None = None,
) -> str:
    if gw is None:
        raise RuntimeError("Aucune gateway LLM disponible")
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    if callable(getattr(gw, "complete", None)):
        req = LLMRequest(
            messages=messages,
            max_tokens=max_tokens,
            temperature=0.0,
            json_mode=json_mode,
            tags=dict(tags or {"agent": "intent_planner"}),
        )
        return _extract_text(gw.complete(req))
    if callable(getattr(gw, "chat", None)):
        return _extract_text(gw.chat(messages, temperature=0.0, max_tokens=max_tokens))
    if callable(gw):
        return _extract_text(gw(messages))
    raise RuntimeError(f"API gateway non reconnue: {type(gw).__name__}")


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    s = (raw_text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    start = s.find("{")
    if start == -1:
        raise ValueError(f"Aucun objet JSON trouvé dans la réponse LLM ({s[:120]!r})")
    obj, _end = json.JSONDecoder().raw_decode(s[start:])
    if not isinstance(obj, dict):
        raise ValueError("La racine JSON doit être un objet")
    return obj


def sanitize_subdir(name: str) -> str:
    raw = (name or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw:
        return ""
    s = re.sub(r"[^\wÀ-ÿ .-]", "", raw).strip(" .-")
    if not s:
        return ""
    if s.lower() in ("téléchargements", "telechargements", "downloads", "download", "home", "bureau", "desktop"):
        return ""
    return s[:40]


def _has_placeholder_url(val: Any) -> bool:
    if not isinstance(val, str):
        return False
    low = val.lower()
    return any(h in low for h in _PLACEHOLDER_HOSTS) or "<url" in low or "{url" in low


def topological_sort(steps: list[PlannedStep]) -> list[PlannedStep]:
    by_id = {s.id: s for s in steps}
    ordered: list[PlannedStep] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(step: PlannedStep) -> None:
        if step.id in visited:
            return
        if step.id in visiting:
            raise ValueError(f"Dépendance circulaire détectée sur {step.id}")
        visiting.add(step.id)
        for dep in step.depends_on:
            if dep in by_id:
                visit(by_id[dep])
        visiting.remove(step.id)
        visited.add(step.id)
        ordered.append(step)

    for st in steps:
        visit(st)
    return ordered


def validate_plan(raw_obj: dict[str, Any], ctx: ContextSnapshot) -> ExecutionPlan:
    warnings: list[str] = []
    allowed_caps = set(ctx.capabilities)
    if not allowed_caps and ctx.capability_specs:
        allowed_caps = {str(c.get("id") or "") for c in ctx.capability_specs if c.get("id")}

    rewritten = str(raw_obj.get("rewritten_request") or ctx.raw_prompt).strip()
    scope = str(raw_obj.get("target_scope") or "external_web").strip()
    if scope not in VALID_SCOPES:
        scope = "external_web"
    freshness = str(raw_obj.get("freshness") or "recent").strip()
    if freshness not in VALID_FRESHNESS:
        freshness = "recent"
    profile = str(raw_obj.get("source_profile") or "general_web").strip()
    if profile not in VALID_PROFILES:
        profile = "general_web"
    try:
        confidence = max(0.0, min(1.0, float(raw_obj.get("confidence", 0.5))))
    except Exception:
        confidence = 0.5

    raw_steps = raw_obj.get("steps")
    if not isinstance(raw_steps, list):
        raw_steps = []

    steps: list[PlannedStep] = []
    for idx, rs in enumerate(raw_steps[:6]):
        if not isinstance(rs, dict):
            continue
        sid = str(rs.get("id") or f"s{idx + 1}").strip()
        kind = str(rs.get("kind") or "integration").strip()
        target = str(rs.get("target") or "").strip()
        params = dict(rs.get("params") or {}) if isinstance(rs.get("params"), dict) else {}
        deps = [str(d) for d in (rs.get("depends_on") or []) if d]
        bind_as = str(rs.get("bind_as") or "").strip()
        parallel = bool(rs.get("parallel", False))
        goal = str(rs.get("goal") or "").strip()
        expected = str(rs.get("expected_output") or "").strip()

        if kind not in VALID_KINDS:
            kind = "integration" if "." in target else ("agent" if target in LOCAL_AGENTS else "reply")

        if target == "investigator" and scope == "external_web":
            warnings.append(f"Remplacement de investigator par deep_research.search sur {sid} (scope=external_web)")
            kind = "integration"
            target = "deep_research.search"
            params = {
                "queries": [rewritten],
                "freshness": freshness,
                "source_profile": profile if profile != "local" else "general_web",
                "max_sources": 6,
                "read_top": 3,
            }

        if "url" in params and _has_placeholder_url(params["url"]):
            warnings.append(f"URL factice supprimée sur {sid}: {params['url']}")
            params.pop("url", None)
        if "subdir" in params:
            cleaned = sanitize_subdir(str(params["subdir"]))
            if cleaned:
                params["subdir"] = cleaned
            else:
                params.pop("subdir", None)

        if target == "deep_research.search":
            qs = params.get("queries")
            if isinstance(qs, str):
                qs = [qs]
            elif not isinstance(qs, list):
                qs = []
            q_single = str(params.get("query") or "").strip()
            if q_single and q_single not in qs:
                qs.insert(0, q_single)
            qs = [str(q).strip() for q in qs if str(q).strip()][:3]
            if not qs:
                qs = [rewritten]
            params["queries"] = qs
            params["query"] = qs[0]
            params.setdefault("freshness", freshness)
            params.setdefault("source_profile", profile)
            params.setdefault("max_sources", 6)
            params.setdefault("read_top", 3)

        if kind == "integration" and allowed_caps and target not in allowed_caps:
            warnings.append(f"Capacité inconnue ignorée sur {sid}: {target}")
            continue
        if kind == "agent" and target not in LOCAL_AGENTS:
            warnings.append(f"Agent inconnu ignoré sur {sid}: {target}")
            continue

        steps.append(
            PlannedStep(
                id=sid,
                kind=kind,
                target=target,
                params=params,
                depends_on=deps,
                bind_as=bind_as,
                parallel=parallel,
                goal=goal,
                expected_output=expected,
            )
        )

    if steps:
        steps = topological_sort(steps)

    return ExecutionPlan(
        rewritten_request=rewritten,
        target_scope=scope,
        freshness=freshness,
        source_profile=profile,
        confidence=confidence,
        steps=steps,
        warnings=warnings,
    )


def resolve_from_ref(ref: str, bindings: dict[str, Any], session_state: dict[str, Any]) -> list[dict[str, Any]]:
    m = re.match(r"^\$([A-Za-z_][A-Za-z0-9_]*)(?:\.([A-Za-z0-9_]+))?(?:\[:(\d+)\])?$", (ref or "").strip())
    if not m:
        return []
    root_name, field_name, slice_n = m.group(1), m.group(2), m.group(3)
    src = session_state if root_name == "state" else bindings.get(root_name)
    val = src.get(field_name) if (isinstance(src, dict) and field_name) else src
    if not isinstance(val, list):
        return []
    if slice_n:
        val = val[: min(int(slice_n), 10)]
    return [x for x in val if isinstance(x, dict)]


def build_plan_with_llm(
    ctx: ContextSnapshot,
    gateway: Any,
    *,
    model_label: str = "",
) -> ExecutionPlan:
    user_block = ctx.to_prompt_block()
    last_err: Exception | None = None
    for attempt in range(2):
        prompt = user_block if attempt == 0 else (
            user_block
            + f"\n\nATTENTION : réponse précédente invalide ({last_err}). "
            "Réponds UNIQUEMENT par l'objet JSON strict."
        )
        try:
            raw_text = call_gateway_complete(
                gateway,
                PLANNER_SYSTEM_PROMPT,
                prompt,
                max_tokens=1100,
                json_mode=True,
                tags={"agent": "intent_planner", "attempt": attempt + 1},
            )
            obj = _extract_json_object(raw_text)
            plan = validate_plan(obj, ctx)
            plan.raw_model = model_label or type(gateway).__name__
            return plan
        except Exception as exc:
            last_err = exc
    return ExecutionPlan(
        rewritten_request=ctx.raw_prompt,
        target_scope="chat",
        freshness="evergreen",
        source_profile="general_web",
        confidence=0.0,
        steps=[],
        fallback_used=True,
        error=str(last_err or "erreur inconnue"),
        warnings=[f"Fallback LLM planner: {last_err}"],
    )
