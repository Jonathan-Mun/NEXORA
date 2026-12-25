"""Lecture propre d'articles web et recherche approfondie (sans clé API).

Outil additif :
- browser.research : exécute browser.smart_search puis télécharge et lit les 2-3 pages
  les plus pertinentes afin d'extraire les vrais faits (scores, dates, vainqueurs, chiffres)
  que la synthèse LLM peut utiliser pour répondre directement en français naturel.
"""
from __future__ import annotations

import html
import ipaddress
import re
import socket
import unicodedata
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore

from nexora_intelligence.tools.browser import search as bsearch

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
}

_SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "header", "footer", "aside", "form", "iframe", "button"}
_BLOCK_TAGS = {"p", "h1", "h2", "h3", "h4", "li", "blockquote", "article", "td", "th"}
_MAX_BYTES = 1_500_000
_NOISE_LINE_RE = re.compile(
    r"^(accepter|refuser|cookies?|confidentialit[eé]|abonne[zr]|newsletter|publicit[eé]|"
    r"partager|suivez-nous|lire aussi|voir aussi|connexion|s['’]inscrire|menu|accueil|"
    r"tous droits r[eé]serv[eé]s|copyright|©)\b",
    re.I,
)


def _is_safe_public_url(url: str) -> bool:
    try:
        u = urlparse(url)
    except Exception:
        return False
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    host = u.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return False
    try:
        ip = ipaddress.ip_address(socket.gethostbyname(host))
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return False
    except Exception:
        pass
    return True


def _norm(text: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def _source_name_from_url(url: str) -> str:
    try:
        host = (urlparse(url).hostname or "").lower()
        host = re.sub(r"^www\.", "", host)
        if not host:
            return "source web"
        if "news.google.com" in host:
            return "Google Actualités"
        if "ouest-france" in host:
            return "Ouest-France"
        if "lequipe" in host:
            return "L'Équipe"
        if "eurosport" in host:
            return "Eurosport"
        if "wikipedia" in host:
            return "Wikipédia"
        if "goal.com" in host:
            return "Goal"
        if "linternaute" in host:
            return "L'Internaute"
        if "footmercato" in host:
            return "Foot Mercato"
        if "rmcsport" in host:
            return "RMC Sport"
        if "sofoot" in host:
            return "So Foot"
        if "bbc." in host:
            return "BBC"
        if "lemonde" in host:
            return "Le Monde"
        if "lefigaro" in host:
            return "Le Figaro"
        base = host.split(".")[0]
        return base.capitalize()
    except Exception:
        return "source web"


from nexora_intelligence.tools.browser.untrusted import neutralize as _neutralize_untrusted  # noqa: E402


class _ArticleExtractor(HTMLParser):
    """Extracteur de texte principal sans dépendance externe."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self._in_block = False
        self._buf: list[str] = []
        self.title: str = ""
        self.meta_desc: str = ""
        self.blocks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr = {k.lower(): (v or "") for k, v in attrs}
        if t in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if t == "meta":
            key = (attr.get("property") or attr.get("name") or "").lower()
            if key in ("og:description", "description", "twitter:description") and not self.meta_desc:
                content = html.unescape(attr.get("content", "")).strip()
                if len(content) >= 25:
                    self.meta_desc = re.sub(r"\s+", " ", content)
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = True
            self._buf = []
        elif t in _BLOCK_TAGS:
            self._flush_block()
            self._last_block_tag = t
            self._in_block = True

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in _SKIP_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        if t == "title" and self._in_title:
            self._in_title = False
            self.title = re.sub(r"\s+", " ", html.unescape("".join(self._buf))).strip()
            self._buf = []
        elif t in _BLOCK_TAGS:
            self._flush_block()
            self._in_block = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title or self._in_block:
            self._buf.append(data)

    def _flush_block(self) -> None:
        if not self._buf:
            return
        # [NEXORA V1.3 LISTS]
        text = re.sub(r"\s+", " ", html.unescape("".join(self._buf))).strip()
        self._buf = []
        min_len = 3 if getattr(self, "_last_block_tag", "") in ("li", "td", "th") else 24
        if len(text) < min_len or len(text) > 2500:
            return
        if _NOISE_LINE_RE.match(text):
            return
        self.blocks.append(text)


def extract_article_text(page_html: str) -> dict[str, Any]:
    """Extrait titre, description et paragraphes propres d'une page HTML."""
    parser = _ArticleExtractor()
    try:
        parser.feed(page_html)
    except Exception:
        pass
    seen: set[str] = set()
    clean_blocks: list[str] = []
    if parser.meta_desc:
        clean_blocks.append(parser.meta_desc)
        seen.add(parser.meta_desc.lower())
    for b in parser.blocks:
        low = b.lower()
        if low in seen:
            continue
        seen.add(low)
        clean_blocks.append(b)
    return {
        "title": parser.title,
        "meta_description": parser.meta_desc,
        "paragraphs": clean_blocks,
    }


def _select_relevant_excerpt(paragraphs: list[str], query: str, max_chars: int = 1300) -> str:
    is_list_query = bool(re.search(r"\b(liste|list|enumere|toutes les|tous les|quelles sont|quels sont|\d+\s+\w+)\b", _norm(query)))
    if is_list_query:
        max_chars = max(max_chars, 3200)
    max_blocks = 30 if is_list_query else 6
    """Sélectionne les paragraphes les plus informatifs (scores, chiffres, mots-clés)."""
    if not paragraphs:
        return ""
    tokens = bsearch._core_tokens(query)
    extra_hints = ("score", "victoire", "gagne", "bat", "defaite", "vainqueur", "finale", "champion", "manita", "but", "points", "resume", "resultat")
    scored: list[tuple[float, int, str]] = []
    for idx, p in enumerate(paragraphs):
        pn = _norm(p)
        sc = 0.0
        for t in tokens:
            if t in pn:
                sc += 2.5
        if re.search(r"\b\d+\s*[-–]\s*\d+\b", p):
            sc += 4.0
        if any(h in pn for h in extra_hints):
            sc += 1.5
        if idx == 0:
            sc += 1.2
        scored.append((sc, idx, p))

    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen: list[tuple[int, str]] = []
    total = 0
    for _sc, idx, p in scored:
        if total + len(p) + 1 > max_chars and chosen:
            continue
        chosen.append((idx, p))
        total += len(p) + 1
        if total >= max_chars or len(chosen) >= max_blocks:
            break
    chosen.sort(key=lambda x: x[0])
    return " ".join(p for _i, p in chosen)[:max_chars]


def _fetch_one_article(client: Any, url: str, query: str) -> dict[str, Any] | None:
    if not _is_safe_public_url(url):
        return None
    if "youtube.com/watch" in url or "youtu.be/" in url:
        return None
    try:
        r = client.get(url, headers=_HEADERS)
        if r.status_code != 200:
            return None
        ctype = (r.headers.get("content-type") or "").lower()
        if "html" not in ctype and "text" not in ctype:
            return None
        raw = r.content[:_MAX_BYTES]
        text = raw.decode(r.encoding or "utf-8", errors="replace")
        final_url = str(r.url)
        # Évite de retourner du HTML de redirection vide Google News
        if "news.google.com/rss/articles/" in final_url and len(text) < 40000:
            return None
        extracted = extract_article_text(text)
        excerpt = _select_relevant_excerpt(extracted["paragraphs"], query)
        excerpt, _injection = _neutralize_untrusted(excerpt or "")
        if not excerpt or len(excerpt) < 40:
            return None
        return {
            "source_name": _source_name_from_url(final_url),
            "title": extracted["title"],
            "excerpt": excerpt,
            "url": final_url,
        }
    except Exception:
        return None


def research(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Cherche puis LIT réellement les meilleurs articles web pour répondre avec précision."""
    query = str(params.get("query") or "").strip()
    max_pages = max(1, min(4, int(params.get("max_pages") or 3)))
    mode = str(params.get("mode") or "auto").strip().lower()
    if not query:
        return {"ok": False, "data": {}, "verified": False, "error": "Requête vide", "recoverable": False}

    # Laisse les requêtes explicitement YouTube aller à youtube_search
    search_res = bsearch.smart_search({"query": query, "mode": mode, "max_results": max(6, max_pages * 2)}, dry_run=dry_run)
    if not search_res.get("ok"):
        return search_res

    sdata = search_res.get("data") or {}
    if sdata.get("mode") == "youtube":
        return search_res

    raw_results = list(sdata.get("results") or [])
    answer_sources: list[dict[str, Any]] = []

    if httpx is not None and not dry_run:
        # Priorité aux vrais sites directs (pas news.google.com/rss)
        ordered = sorted(
            raw_results,
            key=lambda r: (1 if "news.google.com/rss" in (r.get("url") or "") else 0),
        )
        with httpx.Client(headers=_HEADERS, timeout=7.0, follow_redirects=True) as client:
            for item in ordered:
                if len(answer_sources) >= max_pages:
                    break
                url = str(item.get("url") or "").strip()
                if not url:
                    continue
                fetched = _fetch_one_article(client, url, query)
                if fetched:
                    if not fetched.get("title"):
                        fetched["title"] = str(item.get("title") or "").strip()
                    answer_sources.append(fetched)

    # Si aucune page n'a pu être lue (paywall/blocage), garde les snippets propres en fallback honnête
    if not answer_sources:
        for item in raw_results[:max_pages]:
            snip = str(item.get("snippet") or "").strip()
            title = str(item.get("title") or "").strip()
            if title or snip:
                answer_sources.append({
                    "source_name": _source_name_from_url(str(item.get("url") or "")),
                    "title": title,
                    "excerpt": snip or title,
                    "url": str(item.get("url") or ""),
                    "snippet_only": True,
                })

    # Compacte results pour ne pas polluer le LLM avec des URLs Google News de 400 caractères
    clean_results = [
        {
            "source_name": src["source_name"],
            "title": src["title"],
            "excerpt": src["excerpt"],
        }
        for src in answer_sources
    ]

    return {
        "ok": bool(clean_results),
        "data": {
            "query": query,
            "mode": "research",
            "readable_count": sum(1 for x in answer_sources if not x.get("snippet_only")),
            "answer_sources": clean_results,
            "results": clean_results,
        },
        "verified": bool(clean_results),
        "error": None if clean_results else f"Aucune source exploitable pour '{query}'",
        "recoverable": True,
    }
