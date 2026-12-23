"""Moteurs Phase 3 indépendants : YouTube, Spotify (MPRIS), WhatsApp, GitHub."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import quote, quote_plus

from pilote.integrations.contracts import Capability, IntegrationResult, IntegrationTask


def _http_get_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "NEXORA-Phase3"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_post_json(url: str, body: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
    hdrs = {"User-Agent": "NEXORA-Phase3", "Content-Type": "application/json", **(headers or {})}
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


class YouTubeEngine:
    """Catalogue YouTube via Data API v3 (si clé présente) + lien de recherche honnête sinon."""

    engine_id = "youtube"
    version = "3.0.0"

    def __init__(self, *, http_get: Callable[..., Any] | None = None) -> None:
        self._http_get = http_get or _http_get_json

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability("youtube.search_videos", "youtube", "search_videos", "Rechercher des vidéos YouTube et retourner titre, chaîne et URL.", risk_level="low", required_params=("query",), optional_params=("max_results",)),
        ]

    def get_status(self) -> dict[str, Any]:
        has_key = bool(os.environ.get("YOUTUBE_API_KEY"))
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": True,
            "api_configured": has_key,
            "mode": "youtube_data_api_v3" if has_key else "browser_search_url_only",
        }

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        if task.task != "search_videos":
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération YouTube non supportée : {task.task}")
        query = str(task.params.get("query") or "").strip()
        if not query:
            return IntegrationResult.fail(self.engine_id, "missing_query", "Requête YouTube vide.", status="needs_info")
        max_results = max(1, min(int(task.params.get("max_results") or task.constraints.get("max_results") or 5), 15))
        search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
        api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
        if not api_key:
            return IntegrationResult(
                "pending",
                self.engine_id,
                data={"query": query, "search_url": search_url, "videos": [], "api_configured": False},
                error={
                    "code": "api_key_missing",
                    "message": "YOUTUBE_API_KEY absente : utilisez le Browser Engine pour ouvrir la recherche.",
                    "recoverable": True,
                },
                verification={"performed": True, "result": "search_url_prepared_no_api"},
            )
        try:
            url = (
                "https://www.googleapis.com/youtube/v3/search"
                f"?part=snippet&type=video&maxResults={max_results}&q={quote_plus(query)}&key={quote(api_key)}"
            )
            payload = self._http_get(url)
            videos = []
            for item in payload.get("items") or []:
                vid = (item.get("id") or {}).get("videoId")
                sn = item.get("snippet") or {}
                if vid:
                    videos.append({
                        "title": sn.get("title", ""),
                        "channel": sn.get("channelTitle", ""),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "description": str(sn.get("description") or "")[:180],
                    })
            return IntegrationResult(
                "success",
                self.engine_id,
                data={"query": query, "videos": videos, "count": len(videos)},
                verification={"performed": True, "result": f"{len(videos)}_videos_found"},
            )
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "youtube_api_error", str(exc)[:160], recoverable=True)


class SpotifyEngine:
    """Contrôle Spotify Desktop sur Linux via MPRIS / playerctl (sans simulation)."""

    engine_id = "spotify"
    version = "3.0.0"

    def __init__(self, *, run_cmd: Callable[..., Any] | None = None, playerctl_path: str | None = None) -> None:
        self._run_cmd = run_cmd or subprocess.run
        self._playerctl = playerctl_path if playerctl_path is not None else shutil.which("playerctl")

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability("spotify.pause", "spotify", "pause", "Mettre la lecture Spotify en pause (MPRIS/playerctl).", risk_level="low"),
            Capability("spotify.resume", "spotify", "resume", "Reprendre la lecture Spotify (MPRIS/playerctl).", risk_level="low"),
            Capability("spotify.next", "spotify", "next", "Passer au morceau suivant (MPRIS/playerctl).", risk_level="low", idempotent=False),
            Capability("spotify.previous", "spotify", "previous", "Revenir au morceau précédent (MPRIS/playerctl).", risk_level="low", idempotent=False),
            Capability("spotify.current_track", "spotify", "current_track", "Récupérer le morceau en cours de lecture (MPRIS/playerctl).", risk_level="low"),
            Capability("spotify.search_tracks", "spotify", "search_tracks", "Rechercher un morceau Spotify (API si configurée, sinon lien de recherche).", risk_level="low", required_params=("query",)),
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": bool(self._playerctl),
            "playerctl_path": self._playerctl,
            "spotify_api_configured": bool(os.environ.get("SPOTIFY_ACCESS_TOKEN")),
        }

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        op = task.task
        if op == "search_tracks":
            query = str(task.params.get("query") or "").strip()
            if not query:
                return IntegrationResult.fail(self.engine_id, "missing_query", "Recherche Spotify vide.", status="needs_info")
            url = f"https://open.spotify.com/search/{quote(query)}"
            return IntegrationResult(
                "pending",
                self.engine_id,
                data={"query": query, "search_url": url, "tracks": []},
                error={"code": "api_token_missing", "message": "SPOTIFY_ACCESS_TOKEN absente : lien de recherche Spotify préparé.", "recoverable": True},
                verification={"performed": True, "result": "search_url_prepared"},
            )

        if not self._playerctl:
            return IntegrationResult.fail(
                self.engine_id,
                "capability_unavailable",
                "playerctl n'est pas installé (sudo apt install playerctl pour contrôler Spotify Desktop).",
                recoverable=False,
            )

        cmd_map = {
            "pause": [self._playerctl, "-p", "spotify", "pause"],
            "resume": [self._playerctl, "-p", "spotify", "play"],
            "next": [self._playerctl, "-p", "spotify", "next"],
            "previous": [self._playerctl, "-p", "spotify", "previous"],
            "current_track": [self._playerctl, "-p", "spotify", "metadata", "--format", "{{artist}} - {{title}} ({{album}})"],
        }
        cmd = cmd_map.get(op)
        if not cmd:
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération Spotify non supportée : {op}")
        try:
            res = self._run_cmd(cmd, capture_output=True, text=True, timeout=5)
            if getattr(res, "returncode", 1) != 0:
                err = (getattr(res, "stderr", "") or "Spotify Desktop non actif").strip()
                return IntegrationResult.fail(self.engine_id, "playerctl_error", err[:160], recoverable=False)
            out = (getattr(res, "stdout", "") or "").strip()
            data = {"track": out} if op == "current_track" else {"operation": op, "executed": True}
            return IntegrationResult("success", self.engine_id, data=data, verification={"performed": True, "result": f"mpris_{op}_ok"})
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "playerctl_exception", str(exc)[:160], recoverable=False)


class WhatsAppEngine:
    """Préparation sûre de messages WhatsApp (liens wa.me, jamais marqué 'envoyé' sans preuve)."""

    engine_id = "whatsapp"
    version = "3.0.0"

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability("whatsapp.prepare_message", "whatsapp", "prepare_message", "Préparer un message WhatsApp (lien wa.me, sans envoi automatique).", risk_level="moderate", required_params=("message",), optional_params=("phone", "recipient")),
            Capability("whatsapp.send_message", "whatsapp", "send_message", "Ouvrir le brouillon WhatsApp après confirmation explicite (l'envoi final reste manuel sans API Business).", risk_level="high", requires_confirmation=True, idempotent=False, required_params=("message",), optional_params=("phone", "recipient")),
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": True,
            "business_api_configured": bool(os.environ.get("WHATSAPP_API_TOKEN")),
            "mode": "wa_me_draft",
        }

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        if task.task not in ("prepare_message", "send_message"):
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération WhatsApp non supportée : {task.task}")
        msg = str(task.params.get("message") or "").strip()
        if not msg:
            return IntegrationResult.fail(self.engine_id, "missing_message", "Contenu du message vide.", status="needs_info")
        phone = re.sub(r"[^0-9]", "", str(task.params.get("phone") or ""))
        recipient = str(task.params.get("recipient") or phone or "destinataire à choisir").strip()
        wa_url = f"https://wa.me/{phone}?text={quote(msg)}" if phone else f"https://wa.me/?text={quote(msg)}"
        # Honnêteté absolue : sans WhatsApp Business API vérifiée, on ne déclare JAMAIS 'message_sent'.
        return IntegrationResult(
            "success",
            self.engine_id,
            data={
                "recipient": recipient,
                "message": msg,
                "wa_url": wa_url,
                "delivery_state": "message_prepared",
                "manual_send_required": True,
            },
            verification={"performed": True, "result": "message_prepared_not_sent"},
        )


class GitHubEngine:
    """Moteur GitHub réel via API REST publique (et GITHUB_TOKEN pour actions autorisées)."""

    engine_id = "github"
    version = "3.0.0"

    def __init__(self, *, http_get: Callable[..., Any] | None = None, http_post: Callable[..., Any] | None = None) -> None:
        self._http_get = http_get or _http_get_json
        self._http_post = http_post or _http_post_json

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability("github.search_repositories", "github", "search_repositories", "Rechercher des dépôts GitHub publics.", risk_level="low", required_params=("query",), optional_params=("max_results",)),
            Capability("github.list_issues", "github", "list_issues", "Lister les issues ouvertes d'un dépôt owner/repo.", risk_level="low", required_params=("repo",), optional_params=("max_results",)),
            Capability("github.create_issue", "github", "create_issue", "Créer une issue GitHub (requiert GITHUB_TOKEN et confirmation).", risk_level="high", requires_confirmation=True, requires_auth=True, idempotent=False, required_params=("repo", "title"), optional_params=("body",)),
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": True,
            "token_configured": bool(os.environ.get("GITHUB_TOKEN")),
            "api": "https://api.github.com",
        }

    def _headers(self) -> dict[str, str]:
        hdrs = {"User-Agent": "NEXORA-Phase3", "Accept": "application/vnd.github+json"}
        tok = os.environ.get("GITHUB_TOKEN", "").strip()
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
        return hdrs

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        op = task.task
        p = task.params or {}
        try:
            if op == "search_repositories":
                q = str(p.get("query") or "").strip()
                if not q:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête GitHub vide.", status="needs_info")
                limit = max(1, min(int(p.get("max_results") or task.constraints.get("max_results") or 5), 15))
                data = self._http_get(f"https://api.github.com/search/repositories?q={quote_plus(q)}&per_page={limit}", headers=self._headers())
                repos = [
                    {
                        "full_name": it.get("full_name", ""),
                        "description": str(it.get("description") or "")[:160],
                        "stars": it.get("stargazers_count", 0),
                        "url": it.get("html_url", ""),
                    }
                    for it in (data.get("items") or [])
                ]
                return IntegrationResult("success", self.engine_id, data={"query": q, "repositories": repos, "count": len(repos)}, verification={"performed": True, "result": f"{len(repos)}_repos_found"})

            if op == "list_issues":
                repo = str(p.get("repo") or "").strip()
                if "/" not in repo:
                    return IntegrationResult.fail(self.engine_id, "invalid_repo", "Format attendu : owner/repo.", status="needs_info")
                limit = max(1, min(int(p.get("max_results") or 10), 30))
                items = self._http_get(f"https://api.github.com/repos/{repo}/issues?state=open&per_page={limit}", headers=self._headers())
                issues = [
                    {"number": it.get("number"), "title": it.get("title", ""), "url": it.get("html_url", "")}
                    for it in (items or [])
                    if isinstance(it, dict) and "pull_request" not in it
                ]
                return IntegrationResult("success", self.engine_id, data={"repo": repo, "issues": issues, "count": len(issues)}, verification={"performed": True, "result": f"{len(issues)}_issues_found"})

            if op == "create_issue":
                if not os.environ.get("GITHUB_TOKEN", "").strip():
                    return IntegrationResult.fail(self.engine_id, "auth_required", "GITHUB_TOKEN absente pour créer une issue.", recoverable=False)
                repo = str(p.get("repo") or "").strip()
                title = str(p.get("title") or "").strip()
                if "/" not in repo or not title:
                    return IntegrationResult.fail(self.engine_id, "missing_params", "repo (owner/repo) et title sont requis.", status="needs_info")
                created = self._http_post(
                    f"https://api.github.com/repos/{repo}/issues",
                    {"title": title, "body": str(p.get("body") or "")},
                    headers=self._headers(),
                )
                return IntegrationResult(
                    "success",
                    self.engine_id,
                    data={"repo": repo, "number": created.get("number"), "url": created.get("html_url", "")},
                    verification={"performed": True, "result": "issue_created"},
                )
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération GitHub non supportée : {op}")
        except urllib.error.HTTPError as exc:
            return IntegrationResult.fail(self.engine_id, f"github_http_{exc.code}", f"GitHub API HTTP {exc.code}", recoverable=exc.code >= 500)
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "github_error", str(exc)[:160], recoverable=True)
