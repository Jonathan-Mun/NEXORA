"""Moteur Deep Research : recherche multi-sources en parallèle, scoring, lecture croisée & inspection GitHub."""
from __future__ import annotations

import base64
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any
from urllib.parse import quote_plus, urlparse

from pilote.integrations.contracts import Capability, IntegrationResult, IntegrationTask
from pilote.integrations.web_research import (
    WebResearchEngine,
    is_safe_public_url,
)

_UA = "Mozilla/5.0 (X11; Linux x86_64) NEXORA-DeepResearch/3.4"
_STOP_WORDS = {
    "le", "la", "les", "un", "une", "des", "du", "de", "d", "et", "ou", "en", "sur",
    "pour", "avec", "sans", "dans", "par", "que", "qui", "quoi", "est", "sont", "comment",
    "the", "and", "for", "with", "from", "about", "what", "how",
}
_AUTH_HOSTS = (
    "wikipedia.org", "arxiv.org", "github.com", "docs.python.org", "developer.mozilla.org",
    "stackoverflow.com", "huggingface.co", "pytorch.org", "archive.org", "hal.science",
    "nature.com", "acm.org", "ieee.org", "linux.org", "kernel.org", "ubuntu.com",
)


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9àâéèêëîïôùûüç]{2,}", (text or "").lower())
    return {w for w in words if w not in _STOP_WORDS}


def score_candidate(item: dict[str, Any], query: str) -> tuple[float, list[str]]:
    """Calcule un score de pertinence et de qualité pour éviter de prendre le 1er site venu."""
    q_toks = _tokens(query)
    title = str(item.get("title") or "")
    snippet = str(item.get("snippet") or "")
    url = str(item.get("url") or "")
    host = (urlparse(url).hostname or "").lower()

    score = 0.0
    reasons: list[str] = []

    if q_toks:
        t_toks = _tokens(title)
        s_toks = _tokens(snippet)
        u_toks = _tokens(url)
        t_cov = len(q_toks & t_toks) / len(q_toks)
        s_cov = len(q_toks & s_toks) / len(q_toks)
        u_cov = len(q_toks & u_toks) / len(q_toks)
        score += t_cov * 5.0 + s_cov * 2.5 + u_cov * 1.5
        if t_cov >= 0.5:
            reasons.append("titre pertinent")
    if query.strip().lower() in (title + " " + snippet).lower():
        score += 2.0
        reasons.append("expression exacte")

    if any(ah in host for ah in _AUTH_HOSTS):
        score += 2.0
        reasons.append(f"source fiable ({host})")

    if item.get("source") == "arxiv":
        score += 1.5
        reasons.append("publication scientifique")
    elif str(item.get("source") or "").startswith("wikipedia"):
        score += 1.0
        reasons.append("encyclopédie")
    elif item.get("source") == "github":
        stars = int(item.get("stars") or 0)
        if stars >= 100:
            score += 1.5
            reasons.append(f"{stars}★")

    if len(snippet) >= 80:
        score += 0.5
    if any(bad in host for bad in ("pinterest.", "quora.com", "tiktok.com")):
        score -= 1.5
    return round(score, 2), reasons


def _github_get_json(url: str) -> Any:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(reason)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", errors="replace"))


class DeepResearchEngine:
    """Recherche multi-sources croisée (scoring + lecture des 3 meilleures sources) & inspection GitHub."""

    engine_id = "deep_research"
    version = "3.4.0"

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability(
                "deep_research.search",
                "deep_research",
                "search",
                "Recherche approfondie multi-sources (web, Wikipédia FR/EN, arXiv, GitHub) avec scoring et lecture croisée.",
                risk_level="low",
                required_params=("query",),
                optional_params=("max_sources", "read_top", "open_top", "browser"),
            ),
            Capability(
                "deep_research.inspect_github_repo",
                "deep_research",
                "inspect_github_repo",
                "Inspecter un dépôt GitHub public (description, langage, branches, README.md) sans clonage.",
                risk_level="low",
                required_params=("repo",),
            ),
        ]

    def get_status(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "version": self.version, "available": True, "parallel_sources": 5}

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        p = task.params or {}
        if task.task == "inspect_github_repo":
            raw_repo = str(p.get("repo") or "").strip()
            m = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", raw_repo)
            repo_slug = m.group(1).rstrip("/").removesuffix(".git") if m else raw_repo.strip("/")
            if "/" not in repo_slug:
                return IntegrationResult.fail(self.engine_id, "invalid_repo", "Format attendu : owner/repo.", status="needs_info")
            try:
                info = _github_get_json(f"https://api.github.com/repos/{repo_slug}")
                readme_txt = ""
                try:
                    rd = _github_get_json(f"https://api.github.com/repos/{repo_slug}/readme")
                    b64 = str(rd.get("content") or "")
                    if b64:
                        readme_txt = base64.b64decode(b64).decode("utf-8", errors="replace")
                        readme_txt = re.sub(r"[#`*]+", " ", readme_txt)
                        readme_txt = re.sub(r"\s+", " ", readme_txt).strip()[:1200]
                except Exception:
                    pass
                return IntegrationResult(
                    "success",
                    self.engine_id,
                    data={
                        "repo": repo_slug,
                        "url": str(info.get("html_url") or f"https://github.com/{repo_slug}"),
                        "description": str(info.get("description") or ""),
                        "language": str(info.get("language") or ""),
                        "stars": int(info.get("stargazers_count") or 0),
                        "default_branch": str(info.get("default_branch") or "main"),
                        "topics": list(info.get("topics") or [])[:8],
                        "readme_excerpt": readme_txt,
                        "download_zip_url": f"https://github.com/{repo_slug}/archive/refs/heads/{info.get('default_branch') or 'main'}.zip",
                    },
                    verification={"performed": True, "result": "github_repo_inspected"},
                )
            except Exception as exc:
                return IntegrationResult.fail(self.engine_id, "github_inspect_failed", str(exc)[:180], recoverable=True)

        if task.task != "search":
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération non supportée : {task.task}")

        query = str(p.get("query") or "").strip()
        if not query:
            return IntegrationResult.fail(self.engine_id, "missing_query", "Requête vide.", status="needs_info")
        max_sources = max(2, min(int(p.get("max_sources") or 6), 10))
        read_top = max(1, min(int(p.get("read_top") or 3), 4))

        wr = WebResearchEngine()
        jobs = {
            "web": lambda: wr.execute(IntegrationTask("research", "search_web", {"query": query, "max_results": 5})),
            "wiki_fr": lambda: wr.execute(IntegrationTask("research", "search_wikipedia", {"query": query, "lang": "fr", "max_results": 3})),
            "wiki_en": lambda: wr.execute(IntegrationTask("research", "search_wikipedia", {"query": query, "lang": "en", "max_results": 2})),
            "arxiv": lambda: wr.execute(IntegrationTask("research", "search_arxiv", {"query": query, "max_results": 3})),
            "github": lambda: self._search_github(query, limit=3),
        }

        candidates: list[dict[str, Any]] = []
        sources_queried: list[str] = []
        with ThreadPoolExecutor(max_workers=5) as ex:
            futs = {ex.submit(fn): name for name, fn in jobs.items()}
            for fut in as_completed(futs):
                name = futs[fut]
                sources_queried.append(name)
                try:
                    res = fut.result()
                    if isinstance(res, list):
                        candidates.extend(res)
                    elif res.status == "success" and isinstance(res.data, dict):
                        candidates.extend(res.data.get("results") or [])
                except Exception:
                    continue

        seen: set[str] = set()
        scored: list[dict[str, Any]] = []
        for it in candidates:
            u = str(it.get("url") or "").strip()
            key = u.rstrip("/").lower()
            if not u.startswith(("http://", "https://")) or key in seen:
                continue
            seen.add(key)
            sc, reasons = score_candidate(it, query)
            scored.append({**it, "score": sc, "reasons": reasons})

        scored.sort(key=lambda x: x["score"], reverse=True)
        top_items = scored[:max_sources]
        if not top_items:
            return IntegrationResult.fail(self.engine_id, "no_results", f"Aucune source pertinente trouvée pour « {query} ».", recoverable=True)

        excerpts: list[dict[str, Any]] = []
        def _read_one(it: dict[str, Any]) -> dict[str, Any]:
            u = str(it["url"])
            base_sn = str(it.get("summary") or it.get("snippet") or "")
            if len(base_sn) >= 240:
                return {"title": it.get("title"), "url": u, "source": it.get("source"), "score": it.get("score"), "excerpt": base_sn[:600]}
            try:
                fr = wr.execute(IntegrationTask("research", "fetch_page", {"url": u, "max_chars": 1200}))
                if fr.status == "success" and isinstance(fr.data, dict):
                    txt = str(fr.data.get("text_excerpt") or fr.data.get("meta_description") or base_sn)
                    return {"title": fr.data.get("title") or it.get("title"), "url": u, "source": it.get("source"), "score": it.get("score"), "excerpt": txt[:600]}
            except Exception:
                pass
            return {"title": it.get("title"), "url": u, "source": it.get("source"), "score": it.get("score"), "excerpt": base_sn[:600]}

        with ThreadPoolExecutor(max_workers=read_top) as ex:
            for res in ex.map(_read_one, top_items[:read_top]):
                excerpts.append(res)

        best = top_items[0]
        return IntegrationResult(
            "success",
            self.engine_id,
            data={
                "query": query,
                "sources_queried": sorted(sources_queried),
                "total_candidates": len(scored),
                "results": top_items,
                "best_result": best,
                "url": best["url"],
                "excerpts": excerpts,
                "open_top": bool(p.get("open_top")),
                "browser": str(p.get("browser") or "brave"),
            },
            verification={"performed": True, "result": f"deep_{len(top_items)}_sources_ranked"},
        )

    @staticmethod
    def _search_github(query: str, limit: int = 3) -> list[dict[str, Any]]:
        data = _github_get_json(f"https://api.github.com/search/repositories?q={quote_plus(query)}&per_page={limit}")
        out: list[dict[str, Any]] = []
        for it in (data.get("items") or [])[:limit]:
            out.append({
                "title": str(it.get("full_name") or ""),
                "snippet": str(it.get("description") or "")[:240],
                "url": str(it.get("html_url") or ""),
                "stars": int(it.get("stargazers_count") or 0),
                "source": "github",
            })
        return out
