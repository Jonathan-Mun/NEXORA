"""Moteur de recherche et scraping web autonome (sans navigateur visible ni clé API)."""
from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Any, Callable
from urllib.parse import parse_qs, quote, quote_plus, unquote, urlparse

from pilote.integrations.contracts import Capability, IntegrationResult, IntegrationTask

_DEFAULT_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
_MAX_BYTES = 4_500_000
_SKIP_DOMAINS = (
    "duckduckgo.com",
    "google.com",
    "bing.com",
    "doubleclick.net",
    "googleadservices.com",
    "facebook.com/tr",
)


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Vérifie http(s) et bloque loopback / réseaux privés / link-local (anti-SSRF)."""
    raw = (url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        return False, "URL invalide ou contenant des espaces."
    if "<" in raw or ">" in raw or "{" in raw or "}" in raw:
        return False, "URL placeholder invalide."
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        return False, f"Schéma interdit : {parsed.scheme or 'vide'}"
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return False, "Hôte manquant."
    if host in ("localhost", "ip6-localhost", "metadata.google.internal") or host.endswith(".local"):
        return False, f"Hôte interne interdit : {host}"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, f"Adresse IP privée/interne interdite : {host}"
        return True, raw
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, f"Hôte résolvant vers une IP privée interdite : {host}"
    except Exception:
        pass
    return True, raw


def _http_get_text(url: str, *, timeout: float = 8.0, headers: dict[str, str] | None = None) -> str:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(reason)
    hdrs = {
        "User-Agent": _DEFAULT_UA,
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
        **(headers or {}),
    }
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(_MAX_BYTES)
        ctype = str(resp.headers.get("Content-Type") or "")
    m_cs = re.search(r"charset=([A-Za-z0-9_\-]+)", ctype, flags=re.I)
    encoding = m_cs.group(1) if m_cs else "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")



def _http_post_form_text(url: str, fields: dict[str, str], *, timeout: float = 8.0) -> str:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(reason)
    data = "&".join(f"{quote_plus(k)}={quote_plus(v)}" for k, v in fields.items()).encode("utf-8")
    hdrs = {
        "User-Agent": _DEFAULT_UA,
        "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "fr-FR,fr;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(_MAX_BYTES)
    return raw.decode("utf-8", errors="replace")


_ARXIV_ALIASES = {
    "rag": "Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks",
    "transformer": "Attention Is All You Need",
    "transformers": "Attention Is All You Need",
    "bert": "BERT Pre-training of Deep Bidirectional Transformers",
    "gpt": "Language Models are Few-Shot Learners",
    "lora": "LoRA Low-Rank Adaptation of Large Language Models",
    "diffusion": "Denoising Diffusion Probabilistic Models",
}


def parse_arxiv_atom(xml_text: str, max_results: int = 5) -> list[dict[str, str]]:
    """Extrait les articles scientifiques (titre, auteurs, date, résumé, URL https) depuis arXiv."""
    try:
        root = ET.fromstring(xml_text or "")
    except Exception:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    out: list[dict[str, str]] = []
    for entry in root.findall("a:entry", ns)[:max_results]:
        title = re.sub(r"\s+", " ", entry.findtext("a:title", "", ns) or "").strip()
        raw_id = (entry.findtext("a:id", "", ns) or "").strip()
        if raw_id.startswith("http://"):
            raw_id = "https://" + raw_id[len("http://"):]
        authors = [a.findtext("a:name", "", ns) or "" for a in entry.findall("a:author", ns)]
        authors_txt = ", ".join(a for a in authors[:3] if a) + (" et al." if len(authors) > 3 else "")
        pub = (entry.findtext("a:published", "", ns) or "")[:4]
        summary = re.sub(r"\s+", " ", entry.findtext("a:summary", "", ns) or "").strip()[:360]
        if title and raw_id:
            out.append({
                "title": title,
                "authors": authors_txt,
                "year": pub,
                "url": raw_id,
                "snippet": summary,
                "source": "arxiv",
            })
    return out

def _clean_text(raw: str) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))
    return re.sub(r"\s+", " ", txt).strip()


def _decode_ddg_url(href: str) -> str:
    h = html.unescape((href or "").strip())
    if h.startswith("//"):
        h = "https:" + h
    parsed = urlparse(h)
    if "duckduckgo.com" in (parsed.netloc or "").lower() and parsed.path.startswith("/l/"):
        qs = parse_qs(parsed.query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return unquote(target)
    return h


def parse_ddg_html(page_html: str, max_results: int = 6) -> list[dict[str, str]]:
    """Extrait les résultats (title, url, snippet) depuis DuckDuckGo HTML ou Lite."""
    results: list[dict[str, str]] = []
    seen: set[str] = set()

    link_re = re.compile(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        re.I | re.S,
    )
    snippet_re = re.compile(
        r'<(?:a|div)[^>]+class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
        re.I | re.S,
    )
    matches = list(link_re.finditer(page_html or ""))
    if matches:
        for idx, m in enumerate(matches):
            url = _decode_ddg_url(m.group(1))
            if not url.startswith(("http://", "https://")) or url in seen:
                continue
            host = (urlparse(url).hostname or "").lower()
            if any(sd in host for sd in _SKIP_DOMAINS):
                continue
            title = _clean_text(m.group(2))
            if not title:
                continue
            end_pos = matches[idx + 1].start() if idx + 1 < len(matches) else min(len(page_html), m.end() + 1800)
            chunk = page_html[m.end():end_pos]
            ms = snippet_re.search(chunk)
            snippet = _clean_text(ms.group(1))[:260] if ms else ""
            seen.add(url)
            results.append({"title": title, "url": url, "snippet": snippet, "source": "duckduckgo"})
            if len(results) >= max_results:
                break
        if results:
            return results

    lite_re = re.compile(
        r'<a[^>]+class="[^"]*result-link[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        re.I | re.S,
    )
    lite_snip_re = re.compile(r'<td[^>]+class="[^"]*result-snippet[^"]*"[^>]*>(.*?)</td>', re.I | re.S)
    lmatches = list(lite_re.finditer(page_html or ""))
    for idx, m in enumerate(lmatches):
        url = _decode_ddg_url(m.group(1))
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        title = _clean_text(m.group(2))
        if not title:
            continue
        end_pos = lmatches[idx + 1].start() if idx + 1 < len(lmatches) else min(len(page_html), m.end() + 1200)
        ms = lite_snip_re.search(page_html[m.end():end_pos])
        snippet = _clean_text(ms.group(1))[:260] if ms else ""
        seen.add(url)
        results.append({"title": title, "url": url, "snippet": snippet, "source": "duckduckgo-lite"})
        if len(results) >= max_results:
            break
    return results


def _walk_yt_videos(node: Any, out: list[dict[str, str]], seen: set[str], limit: int) -> None:
    if len(out) >= limit:
        return
    if isinstance(node, dict):
        vr = node.get("videoRenderer")
        if isinstance(vr, dict):
            vid = str(vr.get("videoId") or "").strip()
            if vid and vid not in seen:
                title_obj = vr.get("title") or {}
                title = "".join(str(r.get("text") or "") for r in (title_obj.get("runs") or [])) or str(title_obj.get("simpleText") or "")
                ch_obj = vr.get("ownerText") or vr.get("longBylineText") or {}
                channel = "".join(str(r.get("text") or "") for r in (ch_obj.get("runs") or []))
                dur = str((vr.get("lengthText") or {}).get("simpleText") or "")
                views = str((vr.get("shortViewCountText") or vr.get("viewCountText") or {}).get("simpleText") or "")
                sn_runs = ((vr.get("detailedMetadataSnippets") or [{}])[0].get("snippetText") or {}).get("runs") or []
                snippet = "".join(str(r.get("text") or "") for r in sn_runs)[:220]
                if title.strip():
                    seen.add(vid)
                    out.append({
                        "title": title.strip(),
                        "channel": channel.strip(),
                        "url": f"https://www.youtube.com/watch?v={vid}",
                        "duration": dur.strip(),
                        "views": views.strip(),
                        "snippet": snippet.strip(),
                        "source": "youtube-scrape",
                    })
                    if len(out) >= limit:
                        return
        for v in node.values():
            _walk_yt_videos(v, out, seen, limit)
    elif isinstance(node, list):
        for item in node:
            _walk_yt_videos(item, out, seen, limit)


def parse_youtube_html(page_html: str, max_results: int = 5) -> list[dict[str, str]]:
    """Extrait de vraies vidéos (titre, chaîne, URL, durée, vues) depuis le HTML YouTube."""
    videos: list[dict[str, str]] = []
    seen: set[str] = set()
    marker_idx = (page_html or "").find("ytInitialData")
    if marker_idx >= 0:
        brace_idx = page_html.find("{", marker_idx)
        if brace_idx >= 0:
            try:
                payload, _ = json.JSONDecoder().raw_decode(page_html, brace_idx)
                _walk_yt_videos(payload, videos, seen, max_results)
            except Exception:
                pass
    if not videos:
        for vid in re.findall(r'"videoId":"([A-Za-z0-9_-]{11})"', page_html or ""):
            if vid in seen:
                continue
            seen.add(vid)
            videos.append({
                "title": f"Vidéo YouTube ({vid})",
                "channel": "",
                "url": f"https://www.youtube.com/watch?v={vid}",
                "duration": "",
                "views": "",
                "snippet": "",
                "source": "youtube-regex",
            })
            if len(videos) >= max_results:
                break
    return videos


class _ArticleExtractor(HTMLParser):
    """Parseur HTML léger vers texte lisible, titres et liens."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header", "aside", "iframe"}
    _BLOCK_TAGS = {"p", "div", "section", "article", "li", "br", "h1", "h2", "h3", "h4", "blockquote", "tr"}

    def __init__(self, base_url: str = "") -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self._skip_depth = 0
        self._in_title = False
        self._in_heading: str | None = None
        self._heading_buf: list[str] = []
        self._cur_href: str | None = None
        self._link_buf: list[str] = []
        self.title_parts: list[str] = []
        self.meta_description = ""
        self.text_parts: list[str] = []
        self.headings: list[str] = []
        self.links: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        if t == "meta" and not self.meta_description:
            name = (ad.get("name") or ad.get("property") or "").lower()
            if name in ("description", "og:description"):
                self.meta_description = ad.get("content", "").strip()[:400]
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
            return
        if t == "title":
            self._in_title = True
        if self._skip_depth > 0:
            return
        if t in ("h1", "h2", "h3"):
            self._in_heading = t
            self._heading_buf = []
        if t == "a" and ad.get("href"):
            href = ad["href"].strip()
            if href.startswith(("http://", "https://")):
                self._cur_href = href
                self._link_buf = []
        if t in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if t == "title":
            self._in_title = False
        if t == self._in_heading:
            h = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            if h and len(self.headings) < 12:
                self.headings.append(h[:180])
            self._in_heading = None
        if t == "a" and self._cur_href:
            label = re.sub(r"\s+", " ", "".join(self._link_buf)).strip()
            if label and len(self.links) < 20:
                self.links.append({"text": label[:100], "href": self._cur_href})
            self._cur_href = None
        if t in self._BLOCK_TAGS:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        if self._skip_depth > 0:
            return
        if self._in_heading is not None:
            self._heading_buf.append(data)
        if self._cur_href is not None:
            self._link_buf.append(data)
        self.text_parts.append(data)


def extract_page_content(page_html: str, url: str = "", max_chars: int = 2200) -> dict[str, Any]:
    """Convertit une page HTML en dictionnaire structuré propre."""
    parser = _ArticleExtractor(base_url=url)
    try:
        parser.feed(page_html or "")
    except Exception:
        pass
    title = re.sub(r"\s+", " ", "".join(parser.title_parts)).strip()[:200]
    raw_text = "".join(parser.text_parts)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_text.splitlines()]
    compact = "\n".join(ln for ln in lines if len(ln) >= 25 or (ln and len(ln) > 3 and ln.endswith(":")))
    if not compact:
        compact = re.sub(r"\s+", " ", raw_text).strip()
    return {
        "url": url,
        "title": title,
        "meta_description": parser.meta_description,
        "headings": parser.headings,
        "links": parser.links,
        "text_excerpt": compact[:max_chars],
        "char_count": len(compact),
    }


def _fetch_html_with_headless_fallback(url: str, http_get_text: Callable[..., str]) -> tuple[str, str]:
    """Essaie HTTP direct (rapide, invisible), puis Playwright headless si le DOM semble vide/JS."""
    html_text = ""
    mode = "http"
    http_err = ""
    try:
        html_text = http_get_text(url)
    except Exception as exc:
        http_err = str(exc)[:160]

    extracted = extract_page_content(html_text, url=url, max_chars=600) if html_text else {"char_count": 0}
    if extracted.get("char_count", 0) >= 180:
        return html_text, mode

    ok, _ = is_safe_public_url(url)
    if ok:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    page = browser.new_page(user_agent=_DEFAULT_UA)
                    page.goto(url, wait_until="domcontentloaded", timeout=12000)
                    page.wait_for_timeout(800)
                    rendered = page.content()
                    if rendered and len(rendered) > len(html_text):
                        return rendered, "headless_playwright"
                finally:
                    browser.close()
        except Exception:
            pass

    if not html_text and http_err:
        raise RuntimeError(http_err)
    return html_text, mode


def search_youtube_scrape(
    query: str,
    max_results: int = 5,
    *,
    http_get_text: Callable[..., str] | None = None,
) -> list[dict[str, str]]:
    """Recherche YouTube réelle par scraping HTML (sans clé API ni navigateur visible)."""
    getter = http_get_text or _http_get_text
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
    body = getter(search_url)
    return parse_youtube_html(body, max_results=max_results)


class WebResearchEngine:
    """Moteur autonome de recherche web, YouTube, Wikipédia et lecture d'articles."""

    engine_id = "research"
    version = "3.0.0"

    def __init__(self, *, http_get_text: Callable[..., str] | None = None) -> None:
        self._http_get_text = http_get_text or _http_get_text

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability(
                "research.search_web",
                "research",
                "search_web",
                "Rechercher sur le web via scraping DuckDuckGo (sans navigateur ni clé API).",
                risk_level="low",
                required_params=("query",),
                optional_params=("max_results", "lang", "open_top"),
            ),
            Capability(
                "research.search_youtube",
                "research",
                "search_youtube",
                "Rechercher des vidéos YouTube par scraping HTML (titre, chaîne, URL, durée).",
                risk_level="low",
                required_params=("query",),
                optional_params=("max_results", "open_top"),
            ),
            Capability(
                "research.search_wikipedia",
                "research",
                "search_wikipedia",
                "Rechercher et résumer un article Wikipédia via l'API publique.",
                risk_level="low",
                required_params=("query",),
                optional_params=("lang", "max_results", "open_top"),
            ),
            Capability(
                "research.fetch_page",
                "research",
                "fetch_page",
                "Lire et extraire proprement le contenu d'une page web (HTTP ou headless).",
                risk_level="low",
                required_params=("url",),
                optional_params=("max_chars",),
            ),
            Capability(
                "research.search_arxiv",
                "research",
                "search_arxiv",
                "Rechercher des articles scientifiques sur arXiv (sans navigateur ni clé API).",
                risk_level="low",
                required_params=("query",),
                optional_params=("max_results", "open_top"),
            ),
            Capability(
                "research.find_and_read",
                "research",
                "find_and_read",
                "Recherche multi-étapes : cherche, choisit le meilleur résultat et lit la page.",
                risk_level="low",
                required_params=("query",),
                optional_params=("source", "lang", "max_results", "max_chars", "open_top"),
            ),
        ]

    def get_status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": True,
            "mode": "direct_http_scraping_plus_headless_fallback",
            "api_key_required": False,
        }

    def _search_web_raw(self, query: str, max_results: int) -> tuple[list[dict[str, str]], str]:
        urls = [
            f"https://html.duckduckgo.com/html/?q={quote_plus(query)}",
            f"https://lite.duckduckgo.com/lite/?q={quote_plus(query)}",
        ]
        last_err = ""
        try:
            body = _http_post_form_text("https://html.duckduckgo.com/html/", {"q": query, "kl": "fr-fr"})
            items = parse_ddg_html(body, max_results=max_results)
            if items:
                return items, urls[0]
        except Exception as exc:
            last_err = str(exc)[:140]
        for u in urls:
            try:
                body = self._http_get_text(u)
                items = parse_ddg_html(body, max_results=max_results)
                if items:
                    return items, u
            except Exception as exc:
                last_err = str(exc)[:140]
        if last_err:
            raise RuntimeError(f"Recherche web indisponible ({last_err})")
        return [], urls[0]

    def _search_wikipedia_raw(self, query: str, lang: str = "fr", max_results: int = 3) -> list[dict[str, str]]:
        code = "fr" if str(lang or "fr").lower().startswith("fr") else "en"
        fetch_limit = min(max_results + 4, 10)
        api_url = (
            f"https://{code}.wikipedia.org/w/api.php?action=query&list=search"
            f"&srsearch={quote_plus(query)}&srlimit={fetch_limit}&format=json&utf8=1"
        )
        raw = self._http_get_text(api_url, headers={"User-Agent": "NEXORA-Research/3.1"})
        payload = json.loads(raw)
        items = (payload.get("query") or {}).get("search") or []
        results: list[dict[str, str]] = []
        disambig_fallback: list[dict[str, str]] = []
        for it in items:
            title = str(it.get("title") or "").strip()
            if not title:
                continue
            slug = quote(title.replace(" ", "_"))
            page_url = f"https://{code}.wikipedia.org/wiki/{slug}"
            snippet = _clean_text(str(it.get("snippet") or ""))[:260]
            entry = {"title": title, "url": page_url, "snippet": snippet, "source": f"wikipedia-{code}"}
            is_disambig = False
            try:
                sum_url = f"https://{code}.wikipedia.org/api/rest_v1/page/summary/{slug}"
                sum_data = json.loads(self._http_get_text(sum_url, headers={"User-Agent": "NEXORA-Research/3.1"}))
                stype = str(sum_data.get("type") or "").lower()
                sextract = str(sum_data.get("extract") or "").strip()
                if stype == "disambiguation" or "peut faire référence à" in sextract.lower() or "désigne plusieurs choses" in sextract.lower():
                    is_disambig = True
                elif sextract:
                    entry["snippet"] = sextract[:260]
                    entry["summary"] = sextract
            except Exception:
                pass
            if is_disambig:
                disambig_fallback.append(entry)
            else:
                results.append(entry)
                if len(results) >= max_results:
                    break
        return results if results else disambig_fallback[:max_results]

    def _search_arxiv_raw(self, query: str, max_results: int = 4) -> list[dict[str, str]]:
        q_clean = query.strip()
        alias = _ARXIV_ALIASES.get(q_clean.lower())
        srch = f'ti:"{alias}"' if alias else f"all:{q_clean}"
        url = (
            f"https://export.arxiv.org/api/query?search_query={quote_plus(srch)}"
            f"&start=0&max_results={max_results}&sortBy=relevance&sortOrder=descending"
        )
        xml_text = self._http_get_text(url, headers={"User-Agent": "NEXORA-Research/3.1"})
        items = parse_arxiv_atom(xml_text, max_results=max_results)
        if not items and alias:
            url2 = (
                f"https://export.arxiv.org/api/query?search_query={quote_plus('all:' + alias)}"
                f"&start=0&max_results={max_results}&sortBy=relevance&sortOrder=descending"
            )
            items = parse_arxiv_atom(self._http_get_text(url2, headers={"User-Agent": "NEXORA-Research/3.1"}), max_results=max_results)
        return items

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        op = task.task
        p = task.params or {}
        max_results = max(1, min(int(p.get("max_results") or task.constraints.get("max_results") or 5), 10))
        max_chars = max(300, min(int(p.get("max_chars") or 1800), 6000))
        lang = str(p.get("lang") or "fr").strip().lower()
        open_top = bool(p.get("open_top"))

        try:
            if op == "search_web":
                query = str(p.get("query") or "").strip()
                if not query:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête vide.", status="needs_info")
                results, search_url = self._search_web_raw(query, max_results)
                if not results:
                    try:
                        results = self._search_wikipedia_raw(query, lang=lang, max_results=min(3, max_results))
                    except Exception:
                        pass
                top = results[0] if results else None
                return IntegrationResult(
                    "success" if results else "error",
                    self.engine_id,
                    data={
                        "query": query,
                        "search_url": search_url,
                        "results": results,
                        "best_result": top,
                        "url": top["url"] if top else search_url,
                        "count": len(results),
                        "open_top": open_top,
                    },
                    error=None if results else {"code": "no_results", "message": f"Aucun résultat exploitable pour « {query} ».", "recoverable": True},
                    verification={"performed": True, "result": f"{len(results)}_results_scraped"},
                )

            if op == "search_youtube":
                query = str(p.get("query") or "").strip()
                if not query:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête YouTube vide.", status="needs_info")
                search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}"
                videos = search_youtube_scrape(query, max_results=max_results, http_get_text=self._http_get_text)
                top = videos[0] if videos else None
                return IntegrationResult(
                    "success" if videos else "error",
                    self.engine_id,
                    data={
                        "query": query,
                        "search_url": search_url,
                        "videos": videos,
                        "results": videos,
                        "best_result": top,
                        "url": top["url"] if top else search_url,
                        "count": len(videos),
                        "open_top": open_top,
                        "mode": "html_scrape_no_api",
                    },
                    error=None if videos else {"code": "no_videos", "message": f"Aucune vidéo extraite pour « {query} ».", "recoverable": True},
                    verification={"performed": True, "result": f"{len(videos)}_videos_scraped"},
                )

            if op == "search_wikipedia":
                query = str(p.get("query") or "").strip()
                if not query:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête Wikipédia vide.", status="needs_info")
                results = self._search_wikipedia_raw(query, lang=lang, max_results=max_results)
                if not results and lang != "en":
                    results = self._search_wikipedia_raw(query, lang="en", max_results=max_results)
                top = results[0] if results else None
                excerpt = ""
                if top:
                    try:
                        title_slug = top["url"].rsplit("/wiki/", 1)[-1]
                        wiki_host = urlparse(top["url"]).netloc
                        sum_url = f"https://{wiki_host}/api/rest_v1/page/summary/{title_slug}"
                        sum_data = json.loads(self._http_get_text(sum_url, headers={"User-Agent": "NEXORA-Research/3.0"}))
                        excerpt = str(sum_data.get("extract") or "")[:max_chars]
                    except Exception:
                        excerpt = top.get("snippet") or ""
                return IntegrationResult(
                    "success" if results else "error",
                    self.engine_id,
                    data={
                        "query": query,
                        "results": results,
                        "best_result": top,
                        "url": top["url"] if top else "",
                        "article_excerpt": excerpt,
                        "count": len(results),
                        "open_top": open_top,
                    },
                    error=None if results else {"code": "no_wiki_result", "message": f"Aucun article Wikipédia trouvé pour « {query} ».", "recoverable": True},
                    verification={"performed": True, "result": f"{len(results)}_wiki_found"},
                )

            if op == "fetch_page":
                url = str(p.get("url") or "").strip()
                ok, reason = is_safe_public_url(url)
                if not ok:
                    return IntegrationResult.fail(self.engine_id, "invalid_url", reason, status="blocked", verification_result="blocked_ssrf_or_invalid")
                page_html, mode = _fetch_html_with_headless_fallback(url, self._http_get_text)
                extracted = extract_page_content(page_html, url=url, max_chars=max_chars)
                extracted["mode"] = mode
                return IntegrationResult(
                    "success",
                    self.engine_id,
                    data=extracted,
                    verification={"performed": True, "result": f"page_extracted_{mode}"},
                )

            if op == "search_arxiv":
                query = str(p.get("query") or "").strip()
                if not query:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête arXiv vide.", status="needs_info")
                items = self._search_arxiv_raw(query, max_results=max_results)
                top = items[0] if items else None
                return IntegrationResult(
                    "success" if items else "error",
                    self.engine_id,
                    data={
                        "query": query,
                        "source": "arxiv",
                        "results": items,
                        "best_result": top,
                        "url": top["url"] if top else "",
                        "article_excerpt": (top or {}).get("snippet") or "",
                        "count": len(items),
                        "open_top": open_top,
                    },
                    error=None if items else {"code": "no_arxiv", "message": f"Aucun article arXiv trouvé pour « {query} ».", "recoverable": True},
                    verification={"performed": True, "result": f"{len(items)}_arxiv_found"},
                )

            if op == "find_and_read":
                query = str(p.get("query") or "").strip()
                source = str(p.get("source") or "web").strip().lower()
                if not query:
                    return IntegrationResult.fail(self.engine_id, "missing_query", "Requête vide.", status="needs_info")
                if source == "youtube":
                    return self.execute(IntegrationTask("research", "search_youtube", {"query": query, "max_results": max_results, "open_top": open_top}))
                if source == "arxiv":
                    return self.execute(IntegrationTask("research", "search_arxiv", {"query": query, "max_results": max_results, "open_top": open_top}))
                if source == "wikipedia":
                    return self.execute(IntegrationTask("research", "search_wikipedia", {"query": query, "lang": lang, "max_results": max_results, "max_chars": max_chars, "open_top": open_top}))
                results, search_url = self._search_web_raw(query, max_results)
                if not results:
                    results = self._search_wikipedia_raw(query, lang=lang, max_results=min(3, max_results))
                top = results[0] if results else None
                excerpt = ""
                read_mode = "snippet_only"
                if top:
                    try:
                        page_html, rmode = _fetch_html_with_headless_fallback(top["url"], self._http_get_text)
                        parsed = extract_page_content(page_html, url=top["url"], max_chars=max_chars)
                        excerpt = parsed.get("text_excerpt") or parsed.get("meta_description") or top.get("snippet") or ""
                        read_mode = rmode
                    except Exception:
                        excerpt = top.get("snippet") or ""
                return IntegrationResult(
                    "success" if results else "error",
                    self.engine_id,
                    data={
                        "query": query,
                        "source": source,
                        "search_url": search_url,
                        "results": results,
                        "best_result": top,
                        "url": top["url"] if top else search_url,
                        "article_excerpt": excerpt,
                        "read_mode": read_mode,
                        "count": len(results),
                        "open_top": open_top,
                    },
                    error=None if results else {"code": "no_results", "message": f"Aucun article trouvé pour « {query} ».", "recoverable": True},
                    verification={"performed": True, "result": f"find_and_read_{read_mode}" if results else "no_results"},
                )

            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération research non supportée : {op}")
        except urllib.error.HTTPError as exc:
            return IntegrationResult.fail(self.engine_id, f"research_http_{exc.code}", f"HTTP {exc.code}", recoverable=exc.code >= 500)
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "research_error", str(exc)[:180], recoverable=True)
