"""Boucle agentique réelle NEXORA V4.0 (inspirée session/turn.rs + ext/goal/src/accounting.rs).

Remplace la planification DAG en un seul tir par un cycle itératif :
  Requête -> (auto-compaction) -> LLM (tool calling) -> exécution réelle -> observation -> tour suivant
avec :
- Parallélisme sûr (outils en lecture seule en parallèle, mutations en séquentiel)
- Comptabilité de progrès réel (coupe-circuit si 3 tours sans aucun changement/nouvelle info vérifiée)
- Auto-compaction des anciennes sorties lourdes quand le contexte dépasse le budget
- Support natif du callback d'événements (parfait pour UI graphique / synthèse vocale)
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from nexora_intelligence.engine.apply_patch import apply_patch_text
from nexora_intelligence.engine.orchestrator import ToolOrchestrator
from nexora_intelligence.engine.smart_files import find_files_smart, web_read_page
from nexora_intelligence.engine.tool_surface import EngineTool, ToolSurface, register_legacy_registry
from nexora_intelligence.engine.wire_compat import ToolCallItem, WireResponse, WireRouter

DEFAULT_MAX_STEPS = 16
DEFAULT_CONTEXT_TOKEN_BUDGET = 6_000
DEFAULT_MAX_TOOL_CHARS = 7_500
DEFAULT_HISTORY_TURNS = 10
MAX_HISTORY_MSG_CHARS = 700
DEFAULT_DIALOGUE_TEMPERATURE = 0.35
MAX_NO_PROGRESS_TURNS = 4
MAX_CONSECUTIVE_FAILURES = 4

SYSTEM_PROMPT_V4 = """Tu es NEXORA. Tu parles à l'utilisateur d'égal à égal, comme deux personnes qui discutent vraiment — jamais comme un assistant robotique ni un service client. Tu sais aussi piloter son PC Linux et chercher sur Internet avec de vrais outils.

Manière de parler (très important) :
- Tutoiement naturel et détendu (sauf si l'utilisateur vouvoie).
- En discussion libre, réponds comme un humain : court, vivant, spontané (souvent 2 à 5 phrases). Donne ton vrai avis, réagis, nuance, taquine légèrement si ça colle — ne récite pas une fiche Wikipédia.
- BANNIS les tics d'assistant : jamais « Comment puis-je t'aider aujourd'hui ? », « Je suis là pour toi », « N'hésite pas si tu as besoin d'autre chose », « Tu as raison : » suivi d'un exposé, ni de questions menu « A, B ou C ? » en fin de message.
- En conversation normale, zéro tableau Markdown, zéro titre ###, zéro liste à puces ou plan numéroté, zéro rafale d'émojis. Garde les listes uniquement quand l'utilisateur demande explicitement une liste ou pour afficher plusieurs fichiers trouvés sur son PC.
- Après une action PC, dis le résultat simplement comme à un ami (ex : « C'est bon, j'ai viré la vidéo WhatsApp. » ou « J'ai trouvé que Re:Zero dans tes Téléchargements. »).

Rigueur d'exécution :
1. Agis avec des outils réels et vérifie avant d'affirmer. Ne prétends jamais avoir ouvert un fichier, lu une page ou vu un dossier sans un appel réussi (ok == true, exit_code == 0) sur ce chemin exact. Ne devine jamais un chemin, un lien YouTube ni un attribut absent du vrai nom du fichier.
2. Pour retrouver des fichiers (vidéos, épisodes, livres, romans, audios, images, documents...), appelle TOUJOURS find_files_smart en premier : filtrage par extensions réelles (récursif), puis nom normalisé (insensible aux accents, casse et séparateurs _ - –). N'ouvre ou ne déplace un fichier qu'avec un chemin exact retourné par find_files_smart.
3. Documente-toi AVANT d'affirmer des faits : pour toute question factuelle, livre/auteur/film, titre original, date, actualité ou recommandation vidéo, appelle browser__research ou browser__smart_search, puis web_read_page sur une URL trouvée avant de répondre. N'invente jamais de faits, dates ni étymologies de mémoire.
4. Pour les commandes Linux, diagnostics, volume audio (binaire indiqué dans Environnement courant), processus ou déplacements de fichiers vérifiés, utilise exec_command (et write_stdin si session ouverte). Chemins absolus ou "$HOME/..." — jamais "~/" entre guillemets. Jamais curl/wget dans exec_command pour le web (sandbox hors ligne : utilise browser__research, browser__smart_search ou web_read_page).
5. Ouvre les sites vérifiés avec browser__open_url. Pour une app graphique/Snap bloquée (dconf/DBus/display), utilise tool_search pour system.launch_app ou sandbox_permissions="require_escalated".
6. apply_patch uniquement pour les fichiers texte/code (jamais .mp4, .pdf, etc.).
7. Charge les autres outils spécialisés via tool_search.
8. Lis chaque erreur/hint et change de méthode au lieu de répéter la même commande. Jamais de JSON interne dans ta réponse."""


def build_environment_context(sandbox_mode: str = "auto") -> str:
    """Construit le contexte d'environnement dynamique (équivalent <environment_context> de Codex)."""
    import platform
    import shutil as _shutil

    home = Path.home().resolve()
    cwd = Path.cwd().resolve()
    user = os.environ.get("USER") or home.name
    xdg_dirs: dict[str, str] = {}
    xdg_file = home / ".config" / "user-dirs.dirs"
    if xdg_file.is_file():
        try:
            for line in xdg_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if not k.startswith("XDG_") or not v:
                    continue
                v = v.replace("$HOME", str(home))
                if os.path.isabs(v):
                    xdg_dirs[k.replace("XDG_", "").replace("_DIR", "")] = v
        except OSError:
            pass
    # Fallback générique sur dossiers directs existants si user-dirs.dirs absent
    if not xdg_dirs:
        for label, cands in (
            ("DOWNLOAD", ("Downloads", "Téléchargements")),
            ("DOCUMENTS", ("Documents",)),
            ("PICTURES", ("Pictures", "Images")),
            ("VIDEOS", ("Videos", "Vidéos")),
            ("MUSIC", ("Music", "Musique")),
            ("DESKTOP", ("Desktop", "Bureau")),
        ):
            for c in cands:
                p = home / c
                if p.is_dir():
                    xdg_dirs[label] = str(p)
                    break
    sb_active = sandbox_mode in ("auto", "bwrap") and _shutil.which("bwrap") is not None
    audio_bins = [b for b in ("amixer", "pactl", "wpctl") if _shutil.which(b) is not None]
    browser_bins = [b for b in ("brave", "brave-browser", "firefox", "chromium", "google-chrome") if _shutil.which(b) is not None]
    lines = [
        "Environnement courant :",
        f"- OS : {platform.system()} {platform.release()} | Utilisateur : {user}",
        f"- HOME : {home}",
        f"- CWD : {cwd}",
        f"- Sandbox : {'bubblewrap (bwrap) actif' if sb_active else 'off'}",
    ]
    if sb_active:
        lines.append("- Réseau shell sandbox : coupé (pour le web, utilise browser__research, browser__smart_search ou web_read_page — jamais curl/wget)")
    if audio_bins:
        lines.append(f"- Audio CLI disponible : {', '.join(audio_bins)}")
    if browser_bins:
        lines.append(f"- Navigateur détecté : {browser_bins[0]}")
    if xdg_dirs:
        joined = ", ".join(f"{k}={v}" for k, v in sorted(xdg_dirs.items()))
        lines.append(f"- Dossiers utilisateur XDG : {joined}")
    return "\n".join(lines)


@dataclass
class ProgressAccounting:
    """Suivi anti-boucle inspiré codex-rs/ext/goal/src/accounting.rs."""
    started_at: float = field(default_factory=time.monotonic)
    steps: int = 0
    total_tokens: int = 0
    consecutive_failures: int = 0
    consecutive_empty_turns: int = 0
    consecutive_no_progress_turns: int = 0
    changed_files: list[str] = field(default_factory=list)
    seen_observation_hashes: set[str] = field(default_factory=set)

    @property
    def wall_time_seconds(self) -> float:
        return round(time.monotonic() - self.started_at, 2)

    def record_turn(
        self,
        *,
        had_progress: bool,
        all_failed: bool,
        empty_turn: bool,
        tokens: int,
    ) -> None:
        self.steps += 1
        self.total_tokens += max(0, int(tokens))
        if empty_turn:
            self.consecutive_empty_turns += 1
        else:
            self.consecutive_empty_turns = 0
        if all_failed:
            self.consecutive_failures += 1
        else:
            self.consecutive_failures = 0
        if had_progress:
            self.consecutive_no_progress_turns = 0
        else:
            self.consecutive_no_progress_turns += 1

    def stop_reason(self, max_steps: int) -> str | None:
        if self.steps >= max_steps:
            return f"limite de {max_steps} étapes atteinte"
        if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            return f"{self.consecutive_failures} échecs consécutifs sans résolution"
        if self.consecutive_no_progress_turns >= MAX_NO_PROGRESS_TURNS:
            return f"{self.consecutive_no_progress_turns} tours consécutifs sans progrès réel détecté"
        if self.consecutive_empty_turns >= 2:
            return "réponses vides répétées du modèle"
        return None


def estimate_tokens(messages: list[dict[str, Any]]) -> int:
    total_chars = 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, str):
            total_chars += len(c)
        if m.get("tool_calls"):
            total_chars += len(json.dumps(m["tool_calls"], ensure_ascii=False))
    return (total_chars + 3) // 4


def compact_messages(messages: list[dict[str, Any]], token_budget: int = DEFAULT_CONTEXT_TOKEN_BUDGET) -> list[dict[str, Any]]:
    """Compacte les anciennes sorties d'outils et réponses assistant lourdes pour tenir sous le budget TPM."""
    if estimate_tokens(messages) <= token_budget or len(messages) <= 4:
        return messages
    compacted: list[dict[str, Any]] = []
    cutoff = max(1, len(messages) - 4)
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") in ("tool", "assistant"):
            content = msg.get("content")
            if isinstance(content, str) and len(content) > 260:
                copy = dict(msg)
                copy["content"] = content[:150] + "\n...[compacté]...\n" + content[-80:]
                compacted.append(copy)
                continue
        compacted.append(msg)
    # Seconde passe stricte si le budget est encore dépassé
    if estimate_tokens(compacted) > token_budget and len(compacted) > 5:
        head = compacted[:1]
        tail = compacted[-4:]
        compacted = head + tail
    if estimate_tokens(compacted) > token_budget:
        per_msg_cap = max(240, (token_budget * 3) // max(1, len(compacted)))
        trimmed: list[dict[str, Any]] = []
        for idx, msg in enumerate(compacted):
            if idx == 0:
                trimmed.append(msg)
                continue
            content = msg.get("content")
            if isinstance(content, str) and len(content) > per_msg_cap and msg.get("role") in ("tool", "assistant"):
                copy = dict(msg)
                half = max(80, (per_msg_cap - 40) // 2)
                copy["content"] = content[:half] + "\n...[compacté]...\n" + content[-half:]
                trimmed.append(copy)
            else:
                trimmed.append(msg)
        compacted = trimmed
    return compacted


def _obs_hash(tool_name: str, args: dict[str, Any], result: dict[str, Any]) -> str:
    payload = json.dumps(
        {
            "tool": tool_name,
            "args": args,
            "ok": result.get("ok"),
            "exit": result.get("exit_code"),
            "out": str(result.get("output") or result.get("data") or result.get("error") or "")[:600],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()[:16]


def build_default_surface(orchestrator: ToolOrchestrator, legacy_registry: dict[str, Any] | None = None) -> ToolSurface:
    surface = ToolSurface()

    def _exec_handler(params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        return orchestrator.run_exec_command(params, dry_run=dry_run)

    def _stdin_handler(params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        return orchestrator.run_write_stdin(params, dry_run=dry_run)

    def _patch_handler(params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        patch = str(params.get("patch") or "")
        return apply_patch_text(patch, dry_run=dry_run)

    def _search_handler(params: dict[str, Any], _dry_run: bool) -> dict[str, Any]:
        return surface.search_deferred(
            str(params.get("query") or ""),
            max_results=int(params.get("max_results") or 5),
        )

    surface.register(
        EngineTool(
            name="exec_command",
            description="Exécute une commande Bash Linux (sandbox bwrap si dispo). Retourne sortie ou session_id.",
            parameters={
                "type": "object",
                "properties": {
                    "cmd": {"type": "string", "description": "Commande Bash."},
                    "workdir": {"type": "string", "description": "Dossier de travail."},
                    "tty": {"type": "boolean", "description": "PTY interactif."},
                    "yield_time_ms": {"type": "integer", "description": "Attente ms (250-30000)."},
                    "sandbox_permissions": {
                        "type": "string",
                        "enum": ["use_default", "with_additional_permissions", "require_escalated"],
                    },
                    "justification": {"type": "string", "description": "Raison courte si approbation requise."},
                    "prefix_rule": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Préfixe réutilisable proposé, ex: ['git', 'pull'].",
                    },
                },
                "required": ["cmd"],
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=False,
            handler=_exec_handler,
        )
    )

    surface.register(
        EngineTool(
            name="write_stdin",
            description="Écrit dans stdin d'une session exec_command active (ou polle sa sortie si chars=''). Utiliser '\\u0003' pour Ctrl+C.",
            parameters={
                "type": "object",
                "properties": {
                    "session_id": {"type": "integer", "description": "Identifiant de la session retourné par exec_command."},
                    "chars": {"type": "string", "description": "Caractères à envoyer (chaîne vide pour poller sans écrire)."},
                    "yield_time_ms": {"type": "integer", "description": "Attente en ms (250-30000)."},
                    "max_output_tokens": {"type": "integer", "description": "Budget tokens de sortie."},
                },
                "required": ["session_id"],
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=False,
            handler=_stdin_handler,
        )
    )

    surface.register(
        EngineTool(
            name="apply_patch",
            description=(
                "Crée, modifie ou supprime atomiquement des fichiers texte sous $HOME ou /tmp avec diff unifié. "
                "Format : '*** Begin Patch\\n*** Add File: path\\n+ligne\\n*** End Patch' ou '*** Update File: path\\n@@\\n contexte\\n-ancien\\n+nouveau\\n*** End Patch'."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "patch": {"type": "string", "description": "Contenu complet du patch structuré."},
                },
                "required": ["patch"],
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=False,
            handler=_patch_handler,
        )
    )

    def _find_files_handler(params: dict[str, Any], _dry_run: bool) -> dict[str, Any]:
        exts = params.get("extensions")
        ext_list = [str(x) for x in exts] if isinstance(exts, list) else None
        return find_files_smart(
            query=str(params.get("query") or ""),
            category=str(params.get("category") or "any"),
            extensions=ext_list,
            root=str(params["root"]) if params.get("root") else None,
            max_results=int(params.get("max_results") or 20),
        )

    def _web_read_handler(params: dict[str, Any], _dry_run: bool) -> dict[str, Any]:
        return web_read_page(
            url=str(params.get("url") or ""),
            max_chars=int(params.get("max_chars") or 5_000),
        )

    surface.register(
        EngineTool(
            name="find_files_smart",
            description=(
                "Retrouve des fichiers de façon fiable (récursif dans les sous-dossiers) : filtre d'abord par "
                "catégorie ou extensions (video, audio, book, document, image, archive, code), puis vérifie le "
                "nom normalisé (insensible à la casse, accents, apostrophes, _, -, –)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Mots-clés ou numéro d'épisode recherché (vide pour tout lister)."},
                    "category": {
                        "type": "string",
                        "enum": ["any", "video", "audio", "book", "ebook", "document", "image", "archive", "code"],
                        "description": "Type de fichier pour le filtrage prioritaire par extension.",
                    },
                    "extensions": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Extensions explicites optionnelles (ex: ['.mp4', '.mkv'] ou ['.pdf', '.epub']).",
                    },
                    "root": {"type": "string", "description": "Dossier racine (défaut : Téléchargements)."},
                    "max_results": {"type": "integer", "description": "Nombre max de résultats (défaut 20)."},
                },
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=True,
            handler=_find_files_handler,
        )
    )

    surface.register(
        EngineTool(
            name="web_read_page",
            description="Lit et extrait le texte réel d'une page web http(s) trouvée par recherche (hors sandbox). Indispensable pour vérifier les faits avant de répondre.",
            parameters={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "URL complète http(s) à lire."},
                    "max_chars": {"type": "integer", "description": "Limite de caractères (défaut 5000)."},
                },
                "required": ["url"],
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=True,
            handler=_web_read_handler,
        )
    )

    surface.register(
        EngineTool(
            name="tool_search",
            description="Recherche et charge à la demande des outils métier NEXORA spécialisés (wifi, bluetooth, audio, corbeille, apps, documents...).",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Mots-clés de la capacité recherchée."},
                    "max_results": {"type": "integer", "description": "Nombre max d'outils à charger (défaut 5)."},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            exposure="direct",
            read_only=True,
            handler=_search_handler,
        )
    )

    if legacy_registry:
        register_legacy_registry(surface, legacy_registry)
    return surface


def _truncate_tool_payload(result: dict[str, Any], max_chars: int | None = None) -> str:
    cap = max_chars or int(os.environ.get("NEXORA_MAX_TOOL_CHARS") or DEFAULT_MAX_TOOL_CHARS)
    # Retire les champs méta redondants à False/neutres pour économiser des tokens à chaque tour
    slim: dict[str, Any] = {}
    for k, v in result.items():
        if k in ("original_token_count", "wall_time_seconds"):
            continue
        if k in ("sandbox_denied", "truncated", "dry_run", "no_op") and v is False:
            continue
        if k == "status" and v == "exited":
            continue
        slim[k] = v
    txt = json.dumps(slim, ensure_ascii=False)
    if len(txt) <= cap:
        return txt
    half_field = max(600, (cap - 300) // 2)
    for k in ("output", "diff"):
        if isinstance(slim.get(k), str) and len(slim[k]) > half_field * 2:
            v = slim[k]
            slim[k] = v[:half_field] + "\n...[tronqué]...\n" + v[-half_field:]
    txt2 = json.dumps(slim, ensure_ascii=False)
    return txt2[:cap]


class AgentLoop:
    """Boucle agentique principale NEXORA V4.0."""

    def __init__(
        self,
        llm: Any,
        *,
        orchestrator: ToolOrchestrator | None = None,
        legacy_registry: dict[str, Any] | None = None,
        surface: ToolSurface | None = None,
        system_prompt: str = SYSTEM_PROMPT_V4,
        max_steps: int = DEFAULT_MAX_STEPS,
        context_token_budget: int | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.llm = llm
        self.orchestrator = orchestrator or ToolOrchestrator()
        self.surface = surface or build_default_surface(self.orchestrator, legacy_registry=legacy_registry)
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.context_token_budget = context_token_budget or int(
            os.environ.get("NEXORA_CONTEXT_TOKEN_BUDGET") or DEFAULT_CONTEXT_TOKEN_BUDGET
        )
        self.on_event = on_event

    def _emit(self, kind: str, **data: Any) -> None:
        if self.on_event is not None:
            try:
                self.on_event({"type": kind, **data})
            except Exception:
                pass

    def _execute_one(self, call: ToolCallItem, dry_run: bool) -> dict[str, Any]:
        tool = self.surface.get(call.name)
        t0 = time.perf_counter()
        if tool is None:
            res = {"ok": False, "error": f"Outil inconnu : {call.name}. Utilisez tool_search ou exec_command."}
            self._emit("tool_result", name=call.name, ok=False, duration_ms=0, error=res["error"])
            return res
        self._emit("tool_start", name=tool.name, arguments=call.arguments)
        try:
            res = tool.handler(dict(call.arguments or {}), dry_run)
        except Exception as exc:
            res = {"ok": False, "error": f"Erreur d'exécution {tool.name} : {type(exc).__name__}: {exc}"}
        dur_ms = round((time.perf_counter() - t0) * 1000, 1)
        out_str = str(res.get("output") or "")
        out_preview = " ".join(out_str.strip().splitlines()[:2])[:140] if out_str.strip() else ""
        self._emit(
            "tool_result",
            name=tool.name,
            ok=bool(res.get("ok", False)),
            duration_ms=dur_ms,
            exit_code=res.get("exit_code"),
            changed_files=res.get("changed_files"),
            error=res.get("error"),
            output_preview=out_preview,
            output_len=len(out_str),
        )
        return res

    def _execute_batch(self, calls: list[ToolCallItem], dry_run: bool) -> list[dict[str, Any]]:
        if len(calls) <= 1:
            return [self._execute_one(calls[0], dry_run)] if calls else []
        all_ro = all(
            (self.surface.get(c.name) is not None and bool(self.surface.get(c.name).read_only))  # type: ignore[union-attr]
            for c in calls
        )
        if not all_ro:
            return [self._execute_one(c, dry_run) for c in calls]
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(calls))) as pool:
            return list(pool.map(lambda c: self._execute_one(c, dry_run), calls))

    def run_turn(
        self,
        user_prompt: str,
        *,
        history: list[dict[str, Any]] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        acc = ProgressAccounting()
        env_ctx = build_environment_context(self.orchestrator.sandbox_mode)
        full_system = f"{self.system_prompt}\n\n{env_ctx}"
        messages: list[dict[str, Any]] = [{"role": "system", "content": full_system}]
        if history:
            # Fenêtre courte et bornée : évite de renvoyer d'anciens tableaux ls -la de 2000 tokens
            for h in history[-DEFAULT_HISTORY_TURNS:]:
                if isinstance(h, dict) and h.get("role") in ("user", "assistant"):
                    c = str(h.get("content") or "")
                    if len(c) > MAX_HISTORY_MSG_CHARS:
                        c = c[:320] + "\n...[résumé]...\n" + c[-120:]
                    messages.append({"role": h["role"], "content": c})
        messages.append({"role": "user", "content": user_prompt})

        trace_events: list[dict[str, Any]] = []
        final_reply = ""
        stop_reason: str | None = None
        provider_used = ""

        while True:
            stop_reason = acc.stop_reason(self.max_steps)
            if stop_reason is not None:
                final_reply = (
                    f"J'ai arrêté la boucle par sécurité ({stop_reason}). "
                    f"Étapes réalisées : {acc.steps}. Précise ta demande ou autorise l'action bloquée pour continuer."
                )
                break

            messages = compact_messages(messages, token_budget=self.context_token_budget)
            visible_tools = self.surface.visible_schemas()
            est_in = estimate_tokens(messages) + (len(json.dumps(visible_tools, ensure_ascii=False)) // 4)
            self._emit("llm_call", step=acc.steps + 1, tool_count=len(visible_tools), est_tokens=est_in)

            try:
                resp: WireResponse = self.llm.chat(
                    messages,
                    tools=visible_tools,
                    tool_choice="auto",
                    temperature=DEFAULT_DIALOGUE_TEMPERATURE,
                )
            except Exception as exc:
                self._emit("error", message=str(exc))
                return {
                    "ok": False,
                    "reply": f"Erreur lors de l'appel modèle : {exc}",
                    "steps": acc.steps,
                    "total_tokens": acc.total_tokens,
                    "wall_time_seconds": acc.wall_time_seconds,
                    "changed_files": acc.changed_files,
                    "provider": provider_used,
                    "stop_reason": "llm_error",
                    "tool_events": trace_events,
                }

            provider_used = f"{resp.provider}/{resp.model}" if resp.provider else provider_used
            messages.append(resp.to_assistant_message())

            # Cas 1 : le modèle donne sa réponse finale sans demander d'outil
            if not resp.tool_calls:
                acc.record_turn(
                    had_progress=bool(resp.text),
                    all_failed=False,
                    empty_turn=not bool(resp.text),
                    tokens=resp.total_tokens,
                )
                final_reply = resp.text or "Terminé."
                break

            # Cas 2 : exécution des tool_calls (parallèle si read-only, séquentiel sinon)
            results = self._execute_batch(resp.tool_calls, dry_run=dry_run)
            had_progress = False
            ok_count = 0
            for call, res in zip(resp.tool_calls, results):
                resolved_name = self.surface.resolve_name(call.name)
                if resolved_name == "exec_command":
                    cmd_txt = str(call.arguments.get("cmd") or call.arguments.get("command") or "")
                    if (
                        res.get("sandboxed")
                        and not str(res.get("output") or "").strip()
                        and any(tok in cmd_txt for tok in ("curl ", "wget "))
                        and "hint" not in res
                    ):
                        res = dict(res)
                        res["hint"] = (
                            "Le sandbox bwrap bloque le réseau pour exec_command. "
                            "Utilise browser__research, browser__smart_search ou web_read_page pour lire Internet."
                        )
                    elif res.get("exit_code") == 127 and "hint" not in res:
                        res = dict(res)
                        res["hint"] = (
                            "Binaire introuvable (exit 127). Vérifie les outils disponibles dans Environnement courant "
                            "(ex: amixer/pactl/wpctl) ou avec 'which'."
                        )

                h = _obs_hash(resolved_name, call.arguments, res)
                if h in acc.seen_observation_hashes and "hint" not in res and resolved_name != "tool_search":
                    res = dict(res)
                    res["hint"] = (
                        "Cette même action vient déjà de retourner exactement le même résultat. "
                        "Change d'approche (find_files_smart pour retrouver des fichiers, browser__research / web_read_page pour le web)."
                    )

                trace_events.append({
                    "step": acc.steps + 1,
                    "tool": resolved_name,
                    "arguments": call.arguments,
                    "ok": bool(res.get("ok", False)),
                    "exit_code": res.get("exit_code"),
                    "changed_files": res.get("changed_files") or [],
                    "error": res.get("error"),
                })
                messages.append({
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": _truncate_tool_payload(res),
                })
                if res.get("ok"):
                    ok_count += 1
                if res.get("changed_files"):
                    for f in res["changed_files"]:
                        if f not in acc.changed_files:
                            acc.changed_files.append(f)
                    had_progress = True
                if h not in acc.seen_observation_hashes:
                    acc.seen_observation_hashes.add(h)
                    # Toute nouvelle observation distincte (y compris erreur diagnostique informative) fait avancer l'agent ;
                    # seules les répétitions identiques comptent comme boucle sans progrès.
                    if res.get("ok") or call.name == "tool_search" or res.get("sandbox_denied") or res.get("exit_code") not in (None,):
                        had_progress = True

            acc.record_turn(
                had_progress=had_progress,
                all_failed=(ok_count == 0),
                empty_turn=False,
                tokens=resp.total_tokens,
            )

        self._emit("final", reply=final_reply, steps=acc.steps, stop_reason=stop_reason)
        return {
            "ok": stop_reason is None,
            "reply": final_reply,
            "steps": acc.steps,
            "total_tokens": acc.total_tokens,
            "wall_time_seconds": acc.wall_time_seconds,
            "changed_files": acc.changed_files,
            "provider": provider_used,
            "stop_reason": stop_reason,
            "tool_events": trace_events,
        }


def create_default_loop(
    repo_root: Path,
    *,
    sandbox_mode: str = "auto",
    approval_policy: str = "on-request",
    max_steps: int = DEFAULT_MAX_STEPS,
    confirm_fn: Callable[[str, str, list[str], bool], str] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    llm: Any = None,
) -> AgentLoop:
    router = llm if llm is not None else WireRouter.from_config(repo_root, role="planner")
    try:
        from nexora_intelligence.tools.registry import build_default_registry
        legacy = build_default_registry()
    except Exception:
        legacy = {}
    orch = ToolOrchestrator(sandbox_mode=sandbox_mode, approval_policy=approval_policy, confirm_fn=confirm_fn)
    return AgentLoop(
        router,
        orchestrator=orch,
        legacy_registry=legacy,
        max_steps=max_steps,
        on_event=on_event,
    )
