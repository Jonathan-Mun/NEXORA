"""Recherche YouTube réelle (sans clé API) et recherche Web propre (sans pollution RSS).

Outils additifs (laissent tools/browser/web.py intact) :
- browser.youtube_search : renvoie de vraies vidéos https://www.youtube.com/watch?v=...
  via yt-dlp (si installé) ou extraction JSON ytInitialData depuis la page YouTube,
  avec filtrage de pertinence strict (évite Kaaris quand on cherche Damso !).
- browser.smart_search : routage automatique (YouTube / DuckDuckGo HTML & Lite / Wikipedia /
  Bing News RSS uniquement en complément d'actualité) avec extraits textuels et déballage d'URLs.
"""
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import unicodedata
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore

_BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:128.0) Gecko/20100101 Firefox/128.0",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.7",
}

_STOP_WORDS = {
    "de", "du", "des", "la", "le", "les", "un", "une", "et", "ou", "en", "au", "aux",
    "sur", "sous", "pour", "par", "avec", "sans", "dans", "moi", "toi", "lui", "mon", "ma",
    "bon", "bonne", "bons", "meilleur", "meilleure", "trouve", "trouver", "cherche", "chercher",
    "lance", "lancer", "ouvre", "ouvrir", "mets", "mettre", "joue", "jouer", "ecoute", "ecouter",
    "regarde", "regarder", "son", "musique", "chanson", "morceau", "clip", "video", "youtube",
    "ca", "ce", "cet", "cette", "est", "qui", "que", "best", "good", "song", "music", "on", "the",
    "of", "in", "to", "a", "an", "me", "find", "play", "watch", "cours", "tuto", "tutoriel",
}

_YT_INTENT_RE = re.compile(
    r"\b(youtube|yt|video|videos|clip|chanson|musique|son\s+de|morceau|playlist|podcast|"
    r"ecouter|regarder|tuto\s+video|cours\s+.*youtube)\b",
    re.I,
)

_NEWS_INTENT_RE = re.compile(
    r"\b(dernier\s+match|match|score|resultat|actualite|actualites|news|hier|aujourd'?hui|"
    r"ce\s+soir|demain|classement|recent|recente|derniere|dernier|meteo|prix|actu)\b",
    re.I,
)

_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _norm(text: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()


def _core_tokens(query: str) -> list[str]:
    norm_q = _norm(query)
    toks = [t for t in norm_q.split() if len(t) >= 2 and t not in _STOP_WORDS]
    if not toks:
        toks = [t for t in norm_q.split() if len(t) >= 2]
    return toks


def unwrap_search_url(raw_url: str) -> str:
    """Déballe les redirections DuckDuckGo (/l/?uddg=...) et Bing (apiclick.aspx?url=...)."""
    url = (raw_url or "").strip()
    if url.startswith("//"):
        url = "https:" + url
    try:
        u = urlparse(url)
        host = (u.hostname or "").lower()
        qs = parse_qs(u.query)
        if "duckduckgo.com" in host and "/l/" in (u.path or ""):
            if qs.get("uddg"):
                target = unquote(qs["uddg"][0]).strip()
                if target.startswith(("http://", "https://")):
                    return target
        if "bing.com" in host and "apiclick" in (u.path or ""):
            if qs.get("url"):
                target = unquote(qs["url"][0]).strip()
                if target.startswith(("http://", "https://")):
                    return target
    except Exception:
        pass
    return url


def _extract_yt_initial_data(page_html: str) -> dict[str, Any] | None:
    """Extrait l'objet JSON ytInitialData de façon robuste via JSONDecoder.raw_decode."""
    markers = ("var ytInitialData =", 'window["ytInitialData"] =', "ytInitialData =")
    decoder = json.JSONDecoder()
    for marker in markers:
        pos = page_html.find(marker)
        if pos == -1:
            continue
        brace = page_html.find("{", pos + len(marker))
        if brace == -1:
            continue
        try:
            obj, _end = decoder.raw_decode(page_html, brace)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            continue
    return None


def _runs_text(node: Any) -> str:
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, dict):
        if "simpleText" in node and isinstance(node["simpleText"], str):
            return node["simpleText"].strip()
        if "runs" in node and isinstance(node["runs"], list):
            return "".join(str(r.get("text") or "") for r in node["runs"] if isinstance(r, dict)).strip()
    return ""


def _walk_video_renderers(obj: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        vr = obj.get("videoRenderer")
        if isinstance(vr, dict):
            out.append(vr)
        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_video_renderers(v, out)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _walk_video_renderers(item, out)


def parse_youtube_html(page_html: str, query: str, max_results: int = 5) -> list[dict[str, Any]]:
    """Parse une page de résultats YouTube et trie par pertinence stricte."""
    data = _extract_yt_initial_data(page_html)
    if not data:
        return []
    renderers: list[dict[str, Any]] = []
    _walk_video_renderers(data, renderers)
    core = _core_tokens(query)
    scored: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    for vr in renderers:
        vid = str(vr.get("videoId") or "").strip()
        if not _YT_ID_RE.match(vid) or vid in seen_ids:
            continue
        title = _runs_text(vr.get("title"))
        channel = _runs_text(vr.get("ownerText")) or _runs_text(vr.get("longBylineText"))
        duration = _runs_text(vr.get("lengthText"))
        views = _runs_text(vr.get("shortViewCountText")) or _runs_text(vr.get("viewCountText"))
        if not title:
            continue
        seen_ids.add(vid)
        title_norm = _norm(title)
        chan_norm = _norm(channel)
        score = 0.0
        matched = 0
        for tok in core:
            in_title = tok in title_norm
            in_chan = tok in chan_norm
            if in_title:
                score += 3.0
            if in_chan:
                score += 2.5
            if in_title or in_chan:
                matched += 1
        if core and matched == 0:
            continue
        if core and matched == len(core):
            score += 3.0
        scored.append({
            "title": title,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "video_id": vid,
            "channel": channel,
            "duration": duration,
            "views": views,
            "source": "youtube",
            "relevance_score": round(score, 2),
        })

    scored.sort(key=lambda x: (-x["relevance_score"], x["title"].lower()))
    return scored[:max_results]


def _youtube_search_ytdlp(query: str, max_results: int) -> list[dict[str, Any]]:
    ytdlp = shutil.which("yt-dlp")
    if not ytdlp:
        return []
    fetch_n = min(12, max(max_results * 2, 6))
    try:
        out = subprocess.check_output(
            [ytdlp, "--flat-playlist", "--dump-json", "--no-warnings", f"ytsearch{fetch_n}:{query}"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except Exception:
        return []
    core = _core_tokens(query)
    scored: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        vid = str(obj.get("id") or "").strip()
        if not _YT_ID_RE.match(vid) or vid in seen:
            continue
        title = str(obj.get("title") or "").strip()
        channel = str(obj.get("channel") or obj.get("uploader") or "").strip()
        dur_s = obj.get("duration")
        duration = ""
        if isinstance(dur_s, (int, float)) and dur_s >= 0:
            m, s = divmod(int(dur_s), 60)
            h, m = divmod(m, 60)
            duration = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
        title_norm = _norm(title)
        chan_norm = _norm(channel)
        matched = sum(1 for t in core if t in title_norm or t in chan_norm)
        if core and matched == 0:
            continue
        score = sum((3.0 if t in title_norm else 0.0) + (2.5 if t in chan_norm else 0.0) for t in core)
        if core and matched == len(core):
            score += 3.0
        seen.add(vid)
        scored.append({
            "title": title,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "video_id": vid,
            "channel": channel,
            "duration": duration,
            "views": str(obj.get("view_count") or ""),
            "source": "youtube_ytdlp",
            "relevance_score": round(score, 2),
        })
    scored.sort(key=lambda x: (-x["relevance_score"], x["title"].lower()))
    return scored[:max_results]


def youtube_search(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    query = str(params.get("query") or "").strip()
    max_results = max(1, min(10, int(params.get("max_results") or 5)))
    if not query:
        return {"ok": False, "data": {}, "verified": False, "error": "Requête YouTube vide", "recoverable": False}

    results = _youtube_search_ytdlp(query, max_results)
    source = "yt_dlp"

    if not results and httpx is not None:
        source = "youtube_html"
        url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&hl=fr&gl=FR"
        try:
            with httpx.Client(
                headers=_BROWSER_HEADERS,
                cookies={"CONSENT": "YES+cb.20230531-04-p0.fr+FX+908"},
                timeout=12.0,
                follow_redirects=True,
            ) as client:
                r = client.get(url)
                if r.status_code == 200:
                    results = parse_youtube_html(r.text, query, max_results=max_results)
        except Exception as exc:
            return {"ok": False, "data": {"query": query}, "verified": False, "error": f"Erreur réseau YouTube : {str(exc)[:160]}", "recoverable": True}

    ok = bool(results)
    return {
        "ok": ok,
        "data": {
            "query": query,
            "mode": "youtube",
            "source": source,
            "count": len(results),
            "results": results,
        },
        "verified": ok,
        "error": None if ok else f"Aucune vidéo YouTube pertinente trouvée pour '{query}'",
        "recoverable": True,
    }


class _DDGHtmlParser(HTMLParser):
    """Parseur minimal et robuste pour html.duckduckgo.com/html/."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[dict[str, str]] = []
        self._in_title_a = False
        self._in_snippet = False
        self._cur_title: list[str] = []
        self._cur_href = ""
        self._cur_snippet: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        cls = (attr.get("class") or "").lower()
        if tag == "a" and "result__a" in cls:
            self._in_title_a = True
            self._cur_title = []
            self._cur_href = attr.get("href") or ""
        elif tag in ("a", "div", "span") and "result__snippet" in cls:
            self._in_snippet = True
            self._cur_snippet = []

    def handle_data(self, data: str) -> None:
        if self._in_title_a:
            self._cur_title.append(data)
        elif self._in_snippet:
            self._cur_snippet.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_title_a:
            self._in_title_a = False
            title = html.unescape("".join(self._cur_title)).strip()
            url = unwrap_search_url(self._cur_href)
            if title and url.startswith(("http://", "https://")) and "duckduckgo.com/y.js" not in url:
                self.results.append({"title": title, "url": url, "snippet": "", "source": "duckduckgo"})
        elif self._in_snippet and tag in ("a", "div", "span"):
            self._in_snippet = False
            snip = re.sub(r"\s+", " ", html.unescape("".join(self._cur_snippet))).strip()
            if self.results and not self.results[-1]["snippet"] and snip:
                self.results[-1]["snippet"] = snip


def parse_ddg_html(page_html: str, max_results: int = 6) -> list[dict[str, str]]:
    parser = _DDGHtmlParser()
    parser.feed(page_html)
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for r in parser.results:
        u = r["url"]
        if u in seen:
            continue
        seen.add(u)
        out.append({
            "title": r["title"],
            "url": u,
            "snippet": r["snippet"],
            "source": r["source"],
            "published_at": "",
        })
        if len(out) >= max_results:
            break
    return out


def _search_duckduckgo(client: Any, query: str, max_results: int) -> list[dict[str, str]]:
    try:
        r = client.post(
            "https://html.duckduckgo.com/html/",
            data={"q": query, "kl": "fr-fr"},
            headers={**_BROWSER_HEADERS, "Content-Type": "application/x-www-form-urlencoded"},
        )
        if r.status_code == 200 and r.text:
            hits = parse_ddg_html(r.text, max_results=max_results)
            if hits:
                return hits
    except Exception:
        pass
    try:
        r = client.get(f"https://html.duckduckgo.com/html/?q={quote_plus(query)}&kl=fr-fr", headers=_BROWSER_HEADERS)
        if r.status_code == 200 and r.text:
            return parse_ddg_html(r.text, max_results=max_results)
    except Exception:
        pass
    return []


def _search_wikipedia(client: Any, query: str, max_results: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for lang in ("fr", "en"):
        try:
            r = client.get(
                f"https://{lang}.wikipedia.org/w/api.php",
                params={"action": "query", "list": "search", "srsearch": query, "srlimit": min(3, max_results), "format": "json"},
                headers=_BROWSER_HEADERS,
            )
            if r.status_code != 200:
                continue
            for item in (r.json().get("query") or {}).get("search") or []:
                title = str(item.get("title") or "").strip()
                snippet = re.sub(r"<[^>]+>", "", html.unescape(str(item.get("snippet") or ""))).strip()
                if title:
                    url = f"https://{lang}.wikipedia.org/wiki/{quote_plus(title.replace(' ', '_'))}"
                    out.append({"title": title, "url": url, "snippet": snippet, "source": f"wikipedia_{lang}", "published_at": ""})
            if out:
                break
        except Exception:
            continue
    return out[:max_results]


def _search_news_rss(client: Any, query: str, max_results: int) -> list[dict[str, str]]:
    q = quote_plus(query)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for rurl in (
        f"https://www.bing.com/news/search?q={q}&format=rss&setlang=fr",
        f"https://news.google.com/rss/search?q={q}&hl=fr&gl=FR&ceid=FR:fr",
    ):
        try:
            r = client.get(rurl, headers=_BROWSER_HEADERS)
            if r.status_code != 200:
                continue
            root = ET.fromstring(r.text)
            for item in root.findall(".//item"):
                title = (item.findtext("title") or "").strip()
                link = unwrap_search_url((item.findtext("link") or "").strip())
                desc = re.sub(r"<[^>]+>", "", html.unescape(item.findtext("description") or "")).strip()[:280]
                pub = (item.findtext("pubDate") or "").strip()
                if title and link.startswith(("http://", "https://")) and link not in seen:
                    seen.add(link)
                    out.append({"title": title, "url": link, "snippet": desc, "source": "news_rss", "published_at": pub})
                if len(out) >= max_results:
                    return out
        except Exception:
            continue
    return out


def smart_search(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    query = str(params.get("query") or "").strip()
    max_results = max(1, min(10, int(params.get("max_results") or 6)))
    mode = str(params.get("mode") or "auto").strip().lower()
    if not query:
        return {"ok": False, "data": {}, "verified": False, "error": "Requête vide", "recoverable": False}

    if mode == "auto":
        if _YT_INTENT_RE.search(query):
            mode = "youtube"
        elif _NEWS_INTENT_RE.search(query):
            mode = "news"
        else:
            mode = "web"

    if mode == "youtube":
        return youtube_search({"query": query, "max_results": max_results}, dry_run=dry_run)

    if httpx is None:
        return {"ok": False, "data": {}, "verified": False, "error": "httpx non installé", "recoverable": False}

    results: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def add_all(items: list[dict[str, str]]) -> None:
        for it in items:
            u = it.get("url") or ""
            if u and u not in seen_urls and len(results) < max_results:
                seen_urls.add(u)
                results.append(it)

    with httpx.Client(headers=_BROWSER_HEADERS, timeout=12.0, follow_redirects=True) as client:
        if mode == "wiki":
            add_all(_search_wikipedia(client, query, max_results))
        elif mode == "news":
            add_all(_search_duckduckgo(client, query, max_results))
            if len(results) < max_results:
                add_all(_search_news_rss(client, query, max_results - len(results)))
        else:
            add_all(_search_duckduckgo(client, query, max_results))
            if len(results) < 2:
                add_all(_search_wikipedia(client, query, max_results - len(results)))
            if not results:
                add_all(_search_news_rss(client, query, max_results))

    ok = bool(results)
    return {
        "ok": ok,
        "data": {
            "query": query,
            "mode": mode,
            "count": len(results),
            "results": results,
        },
        "verified": ok,
        "error": None if ok else f"Aucun résultat trouvé pour '{query}'",
        "recoverable": True,
    }
