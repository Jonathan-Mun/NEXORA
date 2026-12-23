"""Sources web & actualités temps réel sans clé API + filtrage strict de pertinence."""
from __future__ import annotations

import html
import re
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

_STOPWORDS = {
    "les", "des", "une", "sur", "dans", "pour", "avec", "sans", "par", "pas", "plus",
    "est", "sont", "ete", "etre", "avoir", "fait", "fais", "faire", "que", "qui", "quoi",
    "dont", "quel", "quelle", "quels", "quelles", "comment", "quand", "pourquoi", "mais",
    "donc", "car", "aux", "ces", "cet", "cette", "mon", "ton", "son", "nos", "vos", "leur",
    "the", "and", "for", "with", "from", "that", "this", "what", "when", "where", "who",
    "how", "are", "was", "were", "will", "about", "into", "over", "after", "before",
    "jour", "aujourd", "hui", "aujourdhui", "verifie", "verifier", "recherche", "profond",
    "profonde", "approfondie", "internet", "web", "google", "bah", "mme", "stp", "please",
    "trouve", "cherche", "donne", "info", "infos", "information", "informations", "news",
    "actualite", "actualites", "nouveaute", "nouveautes", "derniere", "dernier", "latest",
}

_VERSION_RE = re.compile(r"\b\d+\.\d+(?:\.\d+)?\b")
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _norm(text: str) -> str:
    low = (text or "").lower().replace("’", "'")
    return "".join(c for c in unicodedata.normalize("NFKD", low) if not unicodedata.combining(c))


def _clean_html(text: str) -> str:
    if not text:
        return ""
    s = html.unescape(text)
    s = _TAG_RE.sub(" ", s)
    return _WS_RE.sub(" ", s).strip()


def _is_safe_http_url(url: str) -> bool:
    try:
        u = urllib.parse.urlparse((url or "").strip())
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        h = u.hostname.lower()
        if h in ("localhost", "127.0.0.1", "0.0.0.0", "example.com", "example.org", "exemple.com"):
            return False
        if h.endswith(".local") or h.startswith("192.168.") or h.startswith("10.") or h.startswith("169.254."):
            return False
        return True
    except Exception:
        return False


def extract_distinctive_tokens(query: str) -> tuple[list[str], list[str]]:
    """Retourne (tokens_mots, tokens_versions) significatifs pour juger la pertinence."""
    n = _norm(query)
    versions = list(dict.fromkeys(_VERSION_RE.findall(n)))
    raw_words = re.findall(r"[a-z0-9]{2,}", n)
    words: list[str] = []
    for w in raw_words:
        if w in _STOPWORDS:
            continue
        if len(w) == 2 and not w.isdigit():
            continue
        if w not in words:
            words.append(w)
    return words, versions


def _fetch_xml(url: str, timeout: float = 7.0) -> ET.Element | None:
    if not _is_safe_http_url(url):
        return None
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(1_500_000)
        return ET.fromstring(data)
    except Exception:
        return None


def _parse_rss_items(root: ET.Element | None, source_label: str, limit: int = 8) -> list[dict[str, Any]]:
    if root is None:
        return []
    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = _clean_html(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        desc = _clean_html(item.findtext("description") or "")
        pub_date = _clean_html(item.findtext("pubDate") or "")
        if not title or not link or not _is_safe_http_url(link):
            continue
        out.append(
            {
                "title": title[:220],
                "url": link,
                "snippet": desc[:420],
                "published_at": pub_date,
                "source": source_label,
            }
        )
        if len(out) >= limit:
            break
    return out


def fetch_google_news_rss(query: str, *, lang: str = "fr", limit: int = 8, timeout: float = 7.0) -> list[dict[str, Any]]:
    q = urllib.parse.quote_plus(query.strip())
    if lang == "en":
        url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
        src = "google-news-en"
    else:
        url = f"https://news.google.com/rss/search?q={q}&hl=fr&gl=FR&ceid=FR:fr"
        src = "google-news-fr"
    return _parse_rss_items(_fetch_xml(url, timeout=timeout), src, limit=limit)


def fetch_bing_rss(query: str, *, limit: int = 8, timeout: float = 7.0) -> list[dict[str, Any]]:
    q = urllib.parse.quote_plus(query.strip())
    url = f"https://www.bing.com/search?q={q}&format=rss"
    return _parse_rss_items(_fetch_xml(url, timeout=timeout), "bing-web", limit=limit)


def _score_item(item: dict[str, Any], words: list[str], versions: list[str], freshness: str, year_now: str) -> float:
    title_n = _norm(item.get("title") or "")
    snip_n = _norm(item.get("snippet") or "")
    pub = str(item.get("published_at") or "")
    combined = f"{title_n} {snip_n}"
    if not words and not versions:
        return 0.0

    title_hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", title_n))
    body_hits = sum(1 for w in words if re.search(rf"\b{re.escape(w)}\b", combined))
    ver_hits = sum(1 for v in versions if v in combined)

    if words and body_hits == 0 and ver_hits == 0:
        return -10.0
    if len(words) >= 2 and body_hits < 2 and ver_hits == 0:
        return -5.0

    score = title_hits * 3.0 + (body_hits - title_hits) * 1.2 + ver_hits * 4.5
    if versions and ver_hits == 0:
        score -= 4.0

    url_l = (item.get("url") or "").lower()
    if freshness == "realtime":
        if "arxiv.org" in url_l or "wikipedia.org" in url_l:
            score -= 6.0
        if year_now in pub or year_now in combined:
            score += 2.5
        if item.get("source", "").startswith("google-news"):
            score += 2.0
    elif freshness == "recent":
        if year_now in pub or year_now in combined:
            score += 2.0
        if "arxiv.org" in url_l:
            score -= 2.5

    return round(score, 2)


def filter_and_rank_results(
    queries: list[str],
    items: list[dict[str, Any]],
    *,
    freshness: str = "recent",
    source_profile: str = "general_web",
    max_results: int = 8,
) -> list[dict[str, Any]]:
    """Déduplique, élimine le hors-sujet et trie par pertinence + fraîcheur."""
    ref_query = " ".join(queries)
    words, versions = extract_distinctive_tokens(ref_query)
    year_now = str(datetime.now().year)

    seen: set[str] = set()
    scored: list[dict[str, Any]] = []
    for raw in items:
        url = (raw.get("url") or "").strip()
        if not url:
            continue
        key = re.sub(r"[#?].*$", "", url.lower().rstrip("/"))
        if key in seen:
            continue
        seen.add(key)

        if source_profile in ("news_web", "media") and "arxiv.org" in url.lower():
            continue

        sc = _score_item(raw, words, versions, freshness, year_now)
        if sc <= 0.0:
            continue
        entry = dict(raw)
        entry["score"] = sc
        scored.append(entry)

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:max_results]


def search_live_multi(
    queries: list[str],
    *,
    freshness: str = "recent",
    source_profile: str = "news_web",
    max_results: int = 6,
    timeout: float = 7.0,
) -> dict[str, Any]:
    """Lance en parallèle Google News RSS (FR+EN) + Bing RSS sur toutes les requêtes."""
    clean_queries = [q.strip() for q in queries if q and q.strip()][:3]
    if not clean_queries:
        return {"status": "empty", "queries": [], "results": [], "sources_tried": []}

    raw_items: list[dict[str, Any]] = []
    sources_tried: list[str] = []
    futures = []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for idx, q in enumerate(clean_queries):
            if source_profile in ("news_web", "general_web") or freshness in ("realtime", "recent"):
                futures.append(ex.submit(fetch_google_news_rss, q, lang="fr", limit=8, timeout=timeout))
                sources_tried.append(f"google-news-fr:{q}")
                if idx == 0:
                    futures.append(ex.submit(fetch_google_news_rss, q, lang="en", limit=6, timeout=timeout))
                    sources_tried.append(f"google-news-en:{q}")
            futures.append(ex.submit(fetch_bing_rss, q, limit=8, timeout=timeout))
            sources_tried.append(f"bing-web:{q}")
        for fut in as_completed(futures):
            try:
                raw_items.extend(fut.result() or [])
            except Exception:
                pass

    ranked = filter_and_rank_results(
        clean_queries,
        raw_items,
        freshness=freshness,
        source_profile=source_profile,
        max_results=max_results,
    )
    return {
        "status": "success" if ranked else "no_relevant_results",
        "queries": clean_queries,
        "freshness": freshness,
        "source_profile": source_profile,
        "raw_count": len(raw_items),
        "results": ranked,
        "sources_tried": sources_tried,
    }
