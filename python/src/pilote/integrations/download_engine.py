"""Moteur universel de recherche & téléchargement de contenus publics / libres de droit."""
from __future__ import annotations

import html
import json
import re
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import quote, quote_plus, urljoin, urlparse

from pilote.integrations.contracts import Capability, IntegrationResult, IntegrationTask
from pilote.integrations.web_research import WebResearchEngine, is_safe_public_url

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36 NEXORA/3.3"
)
_MAX_DL_BYTES = 200 * 1024 * 1024
_DIRECT_EXTS = (
    ".pdf", ".epub", ".zip", ".tar.gz", ".tgz", ".tar.xz", ".deb", ".appimage",
    ".csv", ".json", ".txt", ".md", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg",
    ".mp3", ".ogg", ".wav", ".flac", ".m4a", ".mp4", ".webm", ".mkv",
)
_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")
_BLOCKED_WORDS = ("keygen", "crack", "warez", "pirat", "y2mate", "savefrom", "torrent")


def _downloads_dir() -> Path:
    try:
        out = subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], text=True, timeout=3).strip()
        if out and Path(out).is_dir():
            return Path(out)
    except Exception:
        pass
    for name in ("Téléchargements", "Downloads"):
        cand = Path.home() / name
        if cand.is_dir():
            return cand
    d = Path.home() / "Téléchargements"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _get_json(url: str, *, timeout: float = 8.0) -> Any:
    ok, reason = is_safe_public_url(url)
    if not ok:
        raise ValueError(reason)
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(4_000_000).decode("utf-8", errors="replace"))


def _safe_filename(name: str, ext: str = "") -> str:
    clean = Path(urllib.parse.unquote(name or "")).name
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", clean).strip("._-") or "fichier"
    if ext:
        e = "." + ext.lower().lstrip(".")
        if not clean.lower().endswith(e):
            clean = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", clean) + e if "." not in clean else clean
            if not clean.lower().endswith(e):
                clean += e
    return clean[:140]


def _human_size(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.2f} Mo"
    if n >= 1024:
        return f"{n / 1024:.1f} Ko"
    return f"{n} octets"


def _detect_ext_from_bytes(data: bytes, ctype: str = "", url: str = "") -> str:
    if data[:5] == b"%PDF-" or "application/pdf" in ctype:
        return "pdf"
    if data[:8] == b"\x89PNG\r\n\x1a\n" or "image/png" in ctype:
        return "png"
    if data[:3] == b"\xff\xd8\xff" or "image/jpeg" in ctype:
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"PK\x03\x04":
        return "epub" if "epub" in ctype or url.lower().endswith(".epub") else "zip"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3") or "audio/mpeg" in ctype:
        return "mp3"
    if data[:4] == b"OggS":
        return "ogg"
    if data[4:8] == b"ftyp" or "video/mp4" in ctype:
        return "mp4"
    p = urlparse(url).path.lower()
    for ext in _DIRECT_EXTS:
        if p.endswith(ext):
            return ext.lstrip(".")
    return ""


def _infer_kind(query: str, fmt: str = "", explicit: str = "") -> str:
    if explicit and explicit != "auto":
        return explicit
    q = (query + " " + fmt).lower()
    if any(k in q for k in ("fond d ecran", "fond d'ecran", "fond d'écran", "wallpaper", "ecran", "écran")):
        return "wallpaper"
    if fmt in ("png", "jpg", "jpeg", "webp", "gif", "svg") or any(k in q for k in ("photo", "image", "illustration", "dessin", "avatar", "logo", "picture")):
        return "image"
    if fmt in ("epub", "mobi") or any(k in q for k in ("livre", "ebook", "roman", "bouquin", "manga", "bd", "book")):
        return "book"
    if fmt in ("mp3", "ogg", "flac", "wav", "m4a") or any(k in q for k in ("musique", "audio", "podcast", "chanson", "son", "bruitage")):
        return "audio"
    if fmt in ("mp4", "webm", "mkv") or any(k in q for k in ("video", "vidéo", "film", "documentaire", "clip")):
        return "video"
    if fmt in ("deb", "appimage", "tar.gz", "tgz", "zip") or any(k in q for k in ("logiciel", "programme", "application", "depot", "dépôt", "repo", "github", "release")):
        return "software"
    if any(k in q for k in ("article scientifique", "paper", "papier", "arxiv", "etude", "étude", "these", "thèse", "publication")):
        return "paper"
    return "auto"


def _search_wallhaven(query: str, limit: int = 5) -> list[dict[str, Any]]:
    url = f"https://wallhaven.cc/api/v1/search?q={quote_plus(query)}&purity=100&sorting=relevance&page=1"
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for it in (data.get("data") or [])[:limit]:
        path = str(it.get("path") or "")
        if path.startswith("https://"):
            out.append({
                "title": f"Wallpaper {query} ({it.get('resolution') or 'HD'})",
                "url": path,
                "source_page": str(it.get("url") or path),
                "resolution": str(it.get("resolution") or ""),
                "source": "wallhaven",
                "kind": "wallpaper",
            })
    return out


def _search_openverse_images(query: str, limit: int = 5) -> list[dict[str, Any]]:
    url = f"https://api.openverse.org/v1/images/?q={quote_plus(query)}&page_size={limit}"
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for it in (data.get("results") or [])[:limit]:
        img_u = str(it.get("url") or "")
        if img_u.startswith(("http://", "https://")):
            w, h = it.get("width"), it.get("height")
            out.append({
                "title": str(it.get("title") or query)[:100],
                "url": img_u,
                "source_page": str(it.get("foreign_landing_url") or img_u),
                "resolution": f"{w}x{h}" if w and h else "",
                "license": str(it.get("license") or ""),
                "source": "openverse",
                "kind": "image",
            })
    return out


def _search_commons_images(query: str, limit: int = 5) -> list[dict[str, Any]]:
    url = (
        "https://commons.wikimedia.org/w/api.php?action=query&generator=search&gsrnamespace=6"
        f"&gsrsearch={quote_plus(query)}&gsrlimit={limit * 2}&prop=imageinfo&iiprop=url|size|mime&format=json"
    )
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for pg in ((data.get("query") or {}).get("pages") or {}).values():
        ii = (pg.get("imageinfo") or [{}])[0]
        mime = str(ii.get("mime") or "")
        u = str(ii.get("url") or "")
        if u and mime.startswith("image/") and "svg" not in mime:
            out.append({
                "title": str(pg.get("title") or query).replace("File:", "")[:100],
                "url": u,
                "resolution": f"{ii.get('width')}x{ii.get('height')}" if ii.get("width") else "",
                "source": "wikimedia-commons",
                "kind": "image",
            })
            if len(out) >= limit:
                break
    return out


def _search_gutendex(query: str, limit: int = 4) -> list[dict[str, Any]]:
    url = f"https://gutendex.com/books/?search={quote_plus(query)}"
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for b in (data.get("results") or [])[:limit]:
        fmts = b.get("formats") or {}
        dl = fmts.get("application/epub+zip") or fmts.get("text/plain; charset=utf-8") or fmts.get("application/pdf")
        if not dl:
            continue
        authors = ", ".join(a.get("name", "") for a in (b.get("authors") or [])[:2] if a.get("name"))
        out.append({
            "title": str(b.get("title") or query)[:120] + (f" ({authors})" if authors else ""),
            "url": str(dl),
            "source": "gutenberg",
            "kind": "book",
        })
    return out


def _archive_best_file(identifier: str, want_exts: tuple[str, ...]) -> str | None:
    try:
        meta = _get_json(f"https://archive.org/metadata/{quote(identifier)}")
    except Exception:
        return None
    files = meta.get("files") or []
    for ext in want_exts:
        for f in files:
            name = str(f.get("name") or "")
            if name.lower().endswith(ext):
                return f"https://archive.org/download/{quote(identifier)}/{quote(name)}"
    return None


def _search_internet_archive(query: str, *, mediatype: str = "", want_exts: tuple[str, ...] = (".pdf", ".epub", ".mp3", ".mp4", ".zip"), limit: int = 4) -> list[dict[str, Any]]:
    q = f"({query})" + (f" AND mediatype:({mediatype})" if mediatype else "")
    url = f"https://archive.org/advancedsearch.php?q={quote_plus(q)}&fl[]=identifier,title,mediatype&rows={limit}&output=json"
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for doc in ((data.get("response") or {}).get("docs") or [])[:limit]:
        ident = str(doc.get("identifier") or "").strip()
        if not ident:
            continue
        dl = _archive_best_file(ident, want_exts) or f"https://archive.org/details/{ident}"
        out.append({
            "title": str(doc.get("title") or ident)[:120],
            "url": dl,
            "source_page": f"https://archive.org/details/{ident}",
            "source": "internet-archive",
            "kind": mediatype or "file",
        })
    return out


def _search_github_releases(query: str, fmt: str = "", limit: int = 3) -> list[dict[str, Any]]:
    url = f"https://api.github.com/search/repositories?q={quote_plus(query)}&per_page={limit}"
    data = _get_json(url)
    out: list[dict[str, Any]] = []
    for it in (data.get("items") or [])[:limit]:
        full = str(it.get("full_name") or "")
        if not full:
            continue
        dl = f"https://github.com/{full}/archive/HEAD.zip"
        try:
            rel = _get_json(f"https://api.github.com/repos/{full}/releases/latest")
            for a in rel.get("assets") or []:
                au = str(a.get("browser_download_url") or "")
                if au and (not fmt or au.lower().endswith("." + fmt.lower())):
                    dl = au
                    break
            else:
                if rel.get("zipball_url"):
                    dl = str(rel["zipball_url"])
        except Exception:
            pass
        out.append({"title": f"{full} ({it.get('stargazers_count', 0)}★)", "url": dl, "source_page": str(it.get("html_url") or ""), "source": "github", "kind": "software"})
    return out


def _scrape_download_links(page_html: str, base_url: str, fmt: str = "") -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    want_ext = ("." + fmt.lower().lstrip(".")) if fmt else ""

    def _add(raw_u: str) -> None:
        u = urljoin(base_url, html.unescape(raw_u.strip()))
        if not u.startswith(("http://", "https://")) or u in seen:
            return
        if is_safe_public_url(u)[0]:
            seen.add(u)
            found.append(u)

    for pat in (
        r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']',
        r'<(?:audio|video|source)[^>]+src=["\']([^"\']+)["\']',
    ):
        for m in re.finditer(pat, page_html, re.I):
            if "og:image" in pat and want_ext and want_ext not in _IMAGE_EXTS:
                continue
            _add(m.group(1))
    for m in re.finditer(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', page_html, re.I | re.S):
        href, label = m.group(1), re.sub(r"<[^>]+>", " ", m.group(2) or "").lower()
        hl = href.lower().split("?")[0]
        if want_ext and hl.endswith(want_ext):
            _add(href)
        elif not want_ext and any(hl.endswith(ext) for ext in _DIRECT_EXTS):
            _add(href)
        elif any(k in label or k in href.lower() for k in ("download", "télécharger", "telecharger", "pdf")):
            if not want_ext or want_ext == ".pdf" or want_ext in href.lower():
                _add(href)
    return found


def search_open_media(query: str, *, kind: str = "auto", fmt: str = "", limit: int = 5) -> list[dict[str, Any]]:
    """Recherche universelle multi-sources (images, wallpapers, livres, articles, audio, vidéo, logiciels)."""
    k = _infer_kind(query, fmt=fmt, explicit=kind)
    providers: list[Any] = []
    if k == "wallpaper":
        providers = [lambda: _search_wallhaven(query, limit), lambda: _search_openverse_images(query, limit), lambda: _search_commons_images(query, limit)]
    elif k == "image":
        providers = [lambda: _search_openverse_images(query, limit), lambda: _search_wallhaven(query, limit), lambda: _search_commons_images(query, limit)]
    elif k == "book":
        providers = [lambda: _search_gutendex(query, limit), lambda: _search_internet_archive(query, mediatype="texts", want_exts=(".epub", ".pdf", ".txt"), limit=limit)]
    elif k == "audio":
        providers = [lambda: _search_internet_archive(query, mediatype="audio", want_exts=(".mp3", ".ogg", ".flac", ".wav"), limit=limit)]
    elif k == "video":
        providers = [lambda: _search_internet_archive(query, mediatype="movies", want_exts=(".mp4", ".webm", ".mkv"), limit=limit)]
    elif k == "software":
        providers = [lambda: _search_github_releases(query, fmt=fmt, limit=limit), lambda: _search_internet_archive(query, mediatype="software", want_exts=(".zip", ".tar.gz", ".deb", ".appimage"), limit=limit)]
    elif k == "paper":
        def _ax() -> list[dict[str, Any]]:
            r = WebResearchEngine().execute(IntegrationTask("research", "search_arxiv", {"query": query, "max_results": limit}))
            return list((r.data or {}).get("results") or []) if r.status == "success" else []
        providers = [_ax, lambda: _search_internet_archive(query, mediatype="texts", want_exts=(".pdf",), limit=limit)]
    else:
        def _web_or_wiki() -> list[dict[str, Any]]:
            wr = WebResearchEngine()
            out: list[dict[str, Any]] = []
            if fmt == "pdf":
                ax = wr.execute(IntegrationTask("research", "search_arxiv", {"query": query, "max_results": 2}))
                if ax.status == "success":
                    out.extend((ax.data or {}).get("results") or [])
            wk = wr.execute(IntegrationTask("research", "search_wikipedia", {"query": query, "lang": "fr", "max_results": 2}))
            if wk.status == "success":
                out.extend((wk.data or {}).get("results") or [])
            sw = wr.execute(IntegrationTask("research", "search_web", {"query": f"{query} {fmt}".strip(), "max_results": 3}))
            if sw.status == "success":
                out.extend((sw.data or {}).get("results") or [])
            return out
        providers = [
            lambda: _search_internet_archive(query, want_exts=((f".{fmt}",) if fmt else (".pdf", ".epub", ".mp3", ".mp4", ".zip")), limit=limit),
            _web_or_wiki,
            lambda: _search_wallhaven(query, limit),
            lambda: _search_openverse_images(query, limit),
        ]

    for fn in providers:
        try:
            items = fn()
            if items:
                return items[:limit]
        except Exception:
            continue
    return []


def resolve_download_url(source_url: str, *, fmt: str = "") -> tuple[str | None, str]:
    u = (source_url or "").strip()
    if any(b in u.lower() for b in _BLOCKED_WORDS):
        return None, "Source refusée (non libre de droit ou à risque)."
    ok, reason = is_safe_public_url(u)
    if not ok:
        return None, reason
    parsed = urlparse(u)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""

    m_ax = re.match(r"^/(?:abs|html)/([A-Za-z0-9._/-]+)", path)
    if "arxiv.org" in host and m_ax:
        return f"https://arxiv.org/pdf/{m_ax.group(1).rstrip('/')}.pdf", "arxiv_pdf"

    if "wikipedia.org" in host and "/wiki/" in path and (not fmt or fmt.lower() == "pdf"):
        return f"https://{host}/api/rest_v1/page/pdf/{path.split('/wiki/', 1)[1].split('#', 1)[0]}", "wikipedia_pdf"

    if "archive.org" in host and "/details/" in path:
        ident = path.split("/details/", 1)[1].split("/")[0]
        exts = ((f".{fmt}",) if fmt else (".pdf", ".epub", ".mp3", ".mp4", ".zip"))
        dl = _archive_best_file(ident, exts)
        if dl:
            return dl, "internet_archive"

    m_gh = re.match(r"^/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/?$", path)
    if host == "github.com" and m_gh:
        res = _search_github_releases(f"{m_gh.group(1)}/{m_gh.group(2)}", fmt=fmt, limit=1)
        if res:
            return res[0]["url"], "github_release"

    if any(path.lower().endswith(ext) for ext in _DIRECT_EXTS):
        return u, "direct_url"

    try:
        req = urllib.request.Request(u, headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=10) as r:
            ctype = str(r.headers.get("Content-Type") or "").lower()
            if any(k in ctype for k in ("application/pdf", "image/", "audio/", "video/", "application/zip", "application/epub", "application/octet-stream")):
                return r.geturl(), "direct_content_type"
            body = r.read(2_500_000).decode("utf-8", errors="replace")
        links = _scrape_download_links(body, r.geturl(), fmt=fmt)
        if links:
            return links[0], "scraped_link"
    except Exception as exc:
        return None, f"Impossible d'analyser la page : {str(exc)[:140]}"
    return None, f"Aucun lien de téléchargement {fmt.upper() or ''} trouvé sur {u}."


class DownloadEngine:
    """Recherche et téléchargement universel de contenus publics / libres de droit."""

    engine_id = "downloader"
    version = "3.3.0"

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability(
                "downloader.find_media",
                "downloader",
                "find_media",
                "Trouver des images, fonds d'écran, livres, audios, vidéos ou logiciels publics/libres de droit.",
                risk_level="low",
                required_params=("query",),
                optional_params=("kind", "format", "max_results", "open_top", "browser"),
            ),
            Capability(
                "downloader.download_file",
                "downloader",
                "download_file",
                "Trouver et télécharger n'importe quel fichier public/libre de droit vérifié dans ~/Téléchargements.",
                risk_level="moderate",
                idempotent=False,
                optional_params=("url", "query", "kind", "format", "filename", "open_after", "browser"),
            ),
        ]

    def get_status(self) -> dict[str, Any]:
        return {"engine": self.engine_id, "version": self.version, "available": True, "downloads_dir": str(_downloads_dir())}

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        p = task.params or {}
        if task.task == "find_media":
            query = str(p.get("query") or "").strip()
            if not query:
                return IntegrationResult.fail(self.engine_id, "missing_query", "Requête vide.", status="needs_info")
            kind = str(p.get("kind") or "auto").strip().lower()
            fmt = str(p.get("format") or "").strip().lower().lstrip(".")
            limit = max(1, min(int(p.get("max_results") or 5), 10))
            if any(b in query.lower() for b in _BLOCKED_WORDS):
                return IntegrationResult.fail(self.engine_id, "blocked_source", "Recherche refusée.", status="blocked")
            items = search_open_media(query, kind=kind, fmt=fmt, limit=limit)
            if not items:
                return IntegrationResult.fail(self.engine_id, "no_results", f"Aucun résultat trouvé pour « {query} ».", recoverable=True)
            top = items[0]
            return IntegrationResult(
                "success",
                self.engine_id,
                data={
                    "query": query,
                    "kind": _infer_kind(query, fmt=fmt, explicit=kind),
                    "results": items,
                    "best_result": top,
                    "url": top["url"],
                    "count": len(items),
                    "open_top": bool(p.get("open_top")),
                    "browser": str(p.get("browser") or "brave"),
                },
                verification={"performed": True, "result": f"{len(items)}_media_found"},
            )

        if task.task != "download_file":
            return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération non supportée : {task.task}")

        url = str(p.get("url") or "").strip()
        query = str(p.get("query") or "").strip()
        kind = str(p.get("kind") or "auto").strip().lower()
        fmt = str(p.get("format") or "").strip().lower().lstrip(".")
        open_after = bool(p.get("open_after"))
        browser = str(p.get("browser") or "brave").strip().lower()
        source_url = url
        title_hint = str(p.get("filename") or "").strip()

        if any(b in (url + " " + query).lower() for b in _BLOCKED_WORDS):
            return IntegrationResult.fail(self.engine_id, "blocked_source", "Téléchargement refusé : uniquement contenu public / libre de droit.", status="blocked")

        if not url and query:
            found = search_open_media(query, kind=kind, fmt=fmt, limit=4)
            if found:
                best = found[0]
                source_url = str(best.get("url") or "")
                title_hint = title_hint or str(best.get("title") or "")

        if not source_url:
            return IntegrationResult.fail(self.engine_id, "missing_source", f"Aucun contenu public téléchargeable trouvé pour « {query or 'demande'} ».", status="needs_info")

        dl_url, how = resolve_download_url(source_url, fmt=fmt)
        if not dl_url:
            return IntegrationResult.fail(self.engine_id, "download_url_not_found", how, recoverable=True)
        ok, reason = is_safe_public_url(dl_url)
        if not ok:
            return IntegrationResult.fail(self.engine_id, "blocked_url", reason, status="blocked")

        try:
            req = urllib.request.Request(dl_url, headers={"User-Agent": _UA})
            with urllib.request.urlopen(req, timeout=30) as resp:
                final_url = resp.geturl()
                if not is_safe_public_url(final_url)[0]:
                    return IntegrationResult.fail(self.engine_id, "blocked_redirect", "Redirection interdite.", status="blocked")
                ctype = str(resp.headers.get("Content-Type") or "").lower()
                cd = str(resp.headers.get("Content-Disposition") or "")
                chunks: list[bytes] = []
                total = 0
                while True:
                    block = resp.read(65536)
                    if not block:
                        break
                    total += len(block)
                    if total > _MAX_DL_BYTES:
                        return IntegrationResult.fail(self.engine_id, "file_too_large", "Fichier supérieur à 200 Mo.")
                    chunks.append(block)
                data = b"".join(chunks)
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "download_failed", str(exc)[:180], recoverable=True)

        if not data:
            return IntegrationResult.fail(self.engine_id, "empty_file", "Fichier vide reçu.")
        if "text/html" in ctype and fmt != "html":
            return IntegrationResult.fail(self.engine_id, "not_a_file", f"Le serveur a renvoyé une page HTML au lieu d'un fichier ({dl_url}).")

        inferred_ext = _detect_ext_from_bytes(data, ctype=ctype, url=final_url)
        if fmt == "pdf" and inferred_ext != "pdf":
            return IntegrationResult.fail(self.engine_id, "not_a_pdf", f"Le lien n'est pas un vrai PDF (type={ctype}).")

        m_cd = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.I)
        guessed = m_cd.group(1) if m_cd else (Path(urlparse(final_url).path).name or title_hint or query or "fichier")
        fname = _safe_filename(guessed, inferred_ext or fmt)
        dest_dir = _downloads_dir()
        dest_path = dest_dir / fname
        stem, suffix = dest_path.stem, dest_path.suffix
        i = 1
        while dest_path.exists():
            dest_path = dest_dir / f"{stem}_{i}{suffix}"
            i += 1
        dest_path.write_bytes(data)

        return IntegrationResult(
            "success",
            self.engine_id,
            data={
                "path": str(dest_path),
                "filename": dest_path.name,
                "size_bytes": len(data),
                "size_human": _human_size(len(data)),
                "content_type": ctype,
                "download_url": dl_url,
                "source_url": source_url,
                "resolved_via": how,
                "open_after": open_after,
                "browser": browser,
                "url": dl_url,
            },
            verification={"performed": True, "result": f"downloaded_{how}_{len(data)}_bytes"},
        )
