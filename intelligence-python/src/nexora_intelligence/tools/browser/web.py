"""Outils Web réels : recherche RSS/arXiv, ouverture URL et téléchargement vérifié."""
from __future__ import annotations

import ipaddress
import re
import shutil
import socket
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

try:
    import httpx
except ImportError:  # pragma: no cover
    httpx = None  # type: ignore

_HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) NEXORA/1.0"}


def is_safe_public_url(url: str) -> bool:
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


def _sanitize_subdir(name: str) -> str:
    raw = (name or "").strip()
    if not raw or ".." in raw or "/" in raw or "\\" in raw:
        return ""
    return re.sub(r"[^\wÀ-ÿ .-]", "", raw).strip(" .-")[:40]




def unwrap_result_url(url: str) -> str:
    """Extrait l'URL finale d'une redirection Bing News RSS (`apiclick.aspx?url=...`)."""
    raw = (url or "").strip()
    try:
        u = urlparse(raw)
        if "bing.com" in (u.hostname or "") and "apiclick" in (u.path or ""):
            qs = parse_qs(u.query)
            if qs.get("url"):
                target = unquote(qs["url"][0]).strip()
                if target.startswith(("http://", "https://")):
                    return target
    except Exception:
        pass
    return raw


def web_search(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    query = str(params.get("query") or "").strip()
    max_results = max(1, min(10, int(params.get("max_results") or 5)))
    if not query:
        return {"ok": False, "data": {}, "verified": False, "error": "Requête vide", "recoverable": False}
    if httpx is None:
        return {"ok": False, "data": {}, "verified": False, "error": "httpx non installé", "recoverable": False}

    results: list[dict[str, str]] = []
    q = quote_plus(query)
    rss_urls = [
        f"https://www.bing.com/news/search?q={q}&format=rss",
        f"https://news.google.com/rss/search?q={q}&hl=fr&gl=FR&ceid=FR:fr",
    ]
    with httpx.Client(headers=_HEADERS, timeout=12.0, follow_redirects=True) as client:
        for rurl in rss_urls:
            try:
                r = client.get(rurl)
                if r.status_code != 200:
                    continue
                root = ET.fromstring(r.text)
                for item in root.findall(".//item"):
                    title = (item.findtext("title") or "").strip()
                    link = unwrap_result_url((item.findtext("link") or "").strip())
                    pub = (item.findtext("pubDate") or "").strip()
                    if title and link.startswith(("http://", "https://")):
                        results.append({"title": title, "url": link, "published_at": pub})
                    if len(results) >= max_results:
                        break
            except Exception:
                continue
            if len(results) >= max_results:
                break
    ok = bool(results)
    return {
        "ok": ok,
        "data": {"query": query, "count": len(results), "results": results},
        "verified": ok,
        "error": None if ok else "Aucun résultat trouvé",
        "recoverable": True,
    }


def open_url(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    url = str(params.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "data": {}, "verified": False, "error": "URL http/https invalide", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "url": url}, "verified": True, "error": None, "recoverable": False}
    launcher = shutil.which("brave-browser") or shutil.which("brave") or shutil.which("xdg-open")
    if not launcher:
        return {"ok": False, "data": {}, "verified": False, "error": "Aucun navigateur détecté", "recoverable": False}
    subprocess.Popen([launcher, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return {"ok": True, "data": {"url": url, "browser": Path(launcher).name}, "verified": True, "error": None, "recoverable": False}


def download_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    url = str(params.get("url") or "").strip()
    if not is_safe_public_url(url):
        return {"ok": False, "data": {}, "verified": False, "error": "URL refusée par politique anti-SSRF", "recoverable": False}
    subdir = _sanitize_subdir(str(params.get("subdir") or ""))
    base_dir = Path.home() / "Téléchargements"
    if not base_dir.exists() and (Path.home() / "Downloads").exists():
        base_dir = Path.home() / "Downloads"
    dest_dir = (base_dir / subdir) if subdir else base_dir
    fname = re.sub(r"[^\w.-]", "_", Path(urlparse(url).path).name) or "download.bin"
    target = dest_dir / fname
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "url": url, "path": str(target)}, "verified": True, "error": None, "recoverable": False}
    if httpx is None:
        return {"ok": False, "data": {}, "verified": False, "error": "httpx non installé", "recoverable": False}
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with httpx.Client(headers=_HEADERS, timeout=25.0, follow_redirects=True) as client:
            r = client.get(url)
            if r.status_code >= 400:
                return {"ok": False, "data": {}, "verified": False, "error": f"HTTP {r.status_code}", "recoverable": r.status_code >= 500 or r.status_code == 429}
            data = r.content
            if not data:
                return {"ok": False, "data": {}, "verified": False, "error": "Contenu téléchargé vide", "recoverable": True}
            target.write_bytes(data)
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc)[:200], "recoverable": True}
    return {
        "ok": True,
        "data": {"path": str(target), "exists": target.is_file(), "size_bytes": target.stat().st_size, "url": url},
        "verified": target.is_file() and target.stat().st_size > 0,
        "error": None,
        "recoverable": False,
    }
