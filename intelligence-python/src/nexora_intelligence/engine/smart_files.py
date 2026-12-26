"""Recherche de fichiers par extensions puis nom normalisé + lecture web hors sandbox.

Conçu pour éliminer deux erreurs critiques observées en conditions réelles :
1. Filtrer d'abord par extensions réelles (récursif), puis vérifier le nom normalisé
   (insensible à la casse, aux accents, aux apostrophes et aux séparateurs _ - – : . () []).
2. Lire le vrai texte d'une page web trouvée par recherche (hors bwrap --unshare-net),
   avec protection SSRF basique, afin de se documenter avant de répondre.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

CATEGORY_EXTENSIONS: dict[str, tuple[str, ...]] = {
    "video": (".mp4", ".mkv", ".avi", ".mov", ".webm", ".flv", ".wmv", ".m4v", ".m2ts", ".mts", ".mpg", ".mpeg"),
    "audio": (".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".wma"),
    "music": (".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus", ".wma"),
    "book": (".pdf", ".epub", ".mobi", ".azw3", ".djvu", ".fb2", ".txt", ".doc", ".docx", ".odt", ".rtf"),
    "ebook": (".epub", ".pdf", ".mobi", ".azw3", ".djvu", ".fb2"),
    "document": (".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".csv", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp", ".epub"),
    "image": (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".svg", ".tiff", ".heic"),
    "archive": (".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar"),
    "code": (".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".json", ".toml", ".yaml", ".yml", ".sh", ".html", ".css", ".sql", ".c", ".cpp", ".h", ".java", ".go"),
}

_CATEGORY_ALIASES: dict[str, str] = {
    "videos": "video",
    "vidéo": "video",
    "vidéos": "video",
    "film": "video",
    "films": "video",
    "episode": "video",
    "épisode": "video",
    "anime": "video",
    "serie": "video",
    "série": "video",
    "musique": "audio",
    "musiques": "audio",
    "son": "audio",
    "sons": "audio",
    "mp3": "audio",
    "livre": "book",
    "livres": "book",
    "roman": "book",
    "romans": "book",
    "bouquin": "book",
    "books": "book",
    "ebooks": "ebook",
    "doc": "document",
    "docs": "document",
    "documents": "document",
    "images": "image",
    "photo": "image",
    "photos": "image",
    "archives": "archive",
    "any": "any",
    "all": "any",
    "tous": "any",
}

_SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    "environments",
    "miniconda3",
    "anaconda3",
    "target",
    "dist",
    "build",
    "snap",
    "flatpak",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    "Trash",
})

_PRIORITY_USER_DIRS: dict[str, int] = {
    "téléchargements": 0,
    "telechargements": 0,
    "downloads": 0,
    "vidéos": 1,
    "videos": 1,
    "movies": 1,
    "films": 1,
    "documents": 2,
    "musique": 3,
    "music": 3,
    "images": 4,
    "pictures": 4,
    "bureau": 5,
    "desktop": 5,
}

_STOP_WORDS: frozenset[str] = frozenset({
    "le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "en", "dans",
    "sur", "par", "pour", "avec", "the", "of", "and", "or", "a", "an", "in",
    "ep", "episode", "episodes", "fichier", "file", "dossier",
})


def normalize_name(text: str) -> str:
    """Normalise un nom de fichier ou une requête (casse, accents, apostrophes, séparateurs)."""
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", text.lower())
    no_acc = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    # Supprime les apostrophes internes pour que "s'effondre" corresponde aussi à "seffondre"
    no_apos = re.sub(r"['’" + chr(96) + r"]", "", no_acc)
    spaced = re.sub(r"[^a-z0-9]+", " ", no_apos)
    return re.sub(r"\s+", " ", spaced).strip()


def _tokenize_query(query: str) -> list[str]:
    norm = normalize_name(query)
    if not norm:
        return []
    raw_tokens = norm.split()
    kept = [t for t in raw_tokens if t not in _STOP_WORDS or t.isdigit()]
    return kept or raw_tokens


def _token_matches(token: str, hay_norm: str, hay_tokens: list[str], hay_compact: str) -> tuple[bool, int]:
    """Vérifie si un jeton de recherche correspond à un fichier (limites strictes pour les nombres)."""
    if token.isdigit():
        t_val = int(token)
        # Limite stricte : "17" correspond à "17" / "017" / "s02e17", jamais à "170" ni "2017"
        for ht in hay_tokens:
            if ht.isdigit() and int(ht) == t_val:
                return True, 5
            m = re.match(r"^s(\d+)e(\d+)$", ht)
            if m and int(m.group(2)) == t_val:
                return True, 5
            m_ep = re.match(r"^(?:ep|e|part|ch|t)(\d+)$", ht)
            if m_ep and int(m_ep.group(1)) == t_val:
                return True, 4
        return False, 0

    # Match exact d'un jeton texte
    if token in hay_tokens:
        return True, 4
    # Préfixe ou sous-chaîne raisonnable (>= 3 chars)
    if len(token) >= 3:
        if any(ht.startswith(token) for ht in hay_tokens):
            return True, 3
        if token in hay_norm:
            return True, 2
        # Comparaison compacte sans espaces (ex: "re zero" <-> "rezero", "s effondre" <-> "seffondre")
        if token in hay_compact:
            return True, 2
    elif token in hay_tokens:
        return True, 2
    return False, 0


def _resolve_extensions(category: str, extensions: list[str] | None) -> tuple[str, tuple[str, ...]]:
    norm_cat = normalize_name(category or "any").replace(" ", "")
    mapped = _CATEGORY_ALIASES.get(norm_cat, norm_cat)
    exts: list[str] = []
    if extensions:
        for e in extensions:
            clean = str(e).strip().lower()
            if not clean:
                continue
            if not clean.startswith("."):
                clean = "." + clean
            if clean not in exts:
                exts.append(clean)
        return mapped or "custom", tuple(exts)
    if mapped in CATEGORY_EXTENSIONS:
        return mapped, CATEGORY_EXTENSIONS[mapped]
    return "any", ()


def _default_search_root() -> Path:
    home = Path.home().resolve()
    xdg = home / ".config" / "user-dirs.dirs"
    if xdg.is_file():
        try:
            for line in xdg.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("XDG_DOWNLOAD_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'").replace("$HOME", str(home))
                    p = Path(val)
                    if p.is_dir():
                        return p
        except OSError:
            pass
    for c in ("Téléchargements", "Downloads"):
        p = home / c
        if p.is_dir():
            return p
    return home


def find_files_smart(
    query: str = "",
    *,
    category: str = "any",
    extensions: list[str] | None = None,
    root: str | None = None,
    max_results: int = 20,
    max_scan: int = 60_000,
) -> dict[str, Any]:
    """Filtre récursivement d'abord par extensions, puis vérifie le nom normalisé."""
    root_path = Path(os.path.expanduser(root)).resolve() if root else _default_search_root()
    if not root_path.exists() or not root_path.is_dir():
        return {
            "ok": False,
            "error": f"Dossier racine introuvable : {root_path}",
            "matches": [],
            "candidates": [],
        }

    cat_label, ext_tuple = _resolve_extensions(category, extensions)
    ext_set = set(ext_tuple)
    limit = max(1, min(50, int(max_results or 20)))

    # Étape 1 : filtrage strict par extensions (dossiers cachés, venvs et caches ignorés ; dossiers utilisateur prioritaires)
    typed_files: list[Path] = []
    scanned = 0
    truncated_scan = False
    for dirpath, dirnames, filenames in os.walk(str(root_path)):
        # Ignore tout environnement virtuel Python quel que soit son nom
        if "pyvenv.cfg" in filenames:
            dirnames[:] = []
            continue
        if dirpath.endswith("/logs"):
            dirnames[:] = []
            continue
        filtered_dirs = [
            d for d in dirnames
            if d not in _SKIP_DIRS and not d.startswith(".")
        ]
        # Visite d'abord les dossiers utilisateur clés (Téléchargements, Vidéos, Documents...)
        filtered_dirs.sort(key=lambda d: (_PRIORITY_USER_DIRS.get(d.lower(), 100), d.lower()))
        dirnames[:] = filtered_dirs

        for fname in filenames:
            scanned += 1
            if scanned > max_scan:
                truncated_scan = True
                break
            p = Path(dirpath) / fname
            if ext_set and p.suffix.lower() not in ext_set:
                continue
            typed_files.append(p)
        if truncated_scan:
            break

    def _entry(p: Path, score: int = 0) -> dict[str, Any]:
        try:
            st = p.stat()
            size_mb = round(st.st_size / (1024 * 1024), 2)
        except OSError:
            size_mb = 0.0
        item: dict[str, Any] = {
            "path": str(p),
            "name": p.name,
            "parent": str(p.parent),
            "ext": p.suffix.lower(),
            "size_mb": size_mb,
        }
        if score:
            item["score"] = score
        return item

    q_tokens = _tokenize_query(query)
    if not q_tokens:
        listed = sorted(typed_files, key=lambda p: p.name.lower())[:limit]
        note = "Utilise uniquement les chemins absolus exacts retournés ci-dessus (sans inventer de tags)."
        if truncated_scan:
            note += f" Attention : scan arrêté à {max_scan} fichiers ; précise un sous-dossier (ex: Téléchargements) pour être exhaustif."
        out: dict[str, Any] = {
            "ok": True,
            "root": str(root_path),
            "category": cat_label,
            "extensions": list(ext_tuple),
            "total_files_of_type": len(typed_files),
            "matches": [_entry(p) for p in listed],
            "candidates": [],
            "note": note,
        }
        if truncated_scan:
            out["truncated_scan"] = True
        return out

    # Étape 2 : vérification du nom normalisé (accent/casse/séparateur-insensible)
    scored: list[tuple[int, int, str, Path]] = []
    q_compact = "".join(q_tokens)
    for p in typed_files:
        # On score surtout sur le nom sans extension (plus fiable) + le dossier parent en bonus
        stem_norm = normalize_name(p.stem)
        stem_tokens = stem_norm.split()
        stem_compact = stem_norm.replace(" ", "")
        parent_norm = normalize_name(p.parent.name)
        parent_tokens = parent_norm.split()

        matched_count = 0
        total_score = 0
        for tok in q_tokens:
            ok, sc = _token_matches(tok, stem_norm, stem_tokens, stem_compact)
            if ok:
                matched_count += 1
                total_score += sc
            else:
                ok_p, sc_p = _token_matches(tok, parent_norm, parent_tokens, parent_norm.replace(" ", ""))
                if ok_p:
                    matched_count += 1
                    total_score += max(1, sc_p - 2)
        if matched_count == 0:
            continue
        # Bonus si la requête entière collée correspond (ex: "rezero" dans "re_zero")
        if len(q_compact) >= 4 and q_compact in stem_compact:
            total_score += 4
        all_matched = 1 if matched_count == len(q_tokens) else 0
        # Si la requête contient des chiffres (ex: épisode 17), pénalise fortement ceux qui n'ont pas ce chiffre
        numeric_tokens = [t for t in q_tokens if t.isdigit()]
        if numeric_tokens:
            num_ok = all(_token_matches(nt, stem_norm, stem_tokens, stem_compact)[0] for nt in numeric_tokens)
            if not num_ok:
                all_matched = 0
                total_score = max(0, total_score - 6)
                if total_score == 0:
                    continue
        scored.append((all_matched, total_score, p.name.lower(), p))

    scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
    strict_matches = [t for t in scored if t[0] == 1]
    chosen = strict_matches[:limit] if strict_matches else scored[:limit]
    matches = [_entry(p, score=sc) for _all, sc, _nm, p in chosen]

    candidates: list[dict[str, Any]] = []
    if not strict_matches:
        seen_paths = {m["path"] for m in matches}
        for p in sorted(typed_files, key=lambda x: x.name.lower()):
            if str(p) in seen_paths:
                continue
            candidates.append(_entry(p))
            if len(candidates) >= min(20, limit):
                break

    if strict_matches:
        note = f"{len(strict_matches)} fichier(s) exact(s) vérifié(s) sur disque (filtré d'abord par extensions puis nom normalisé)."
    elif matches:
        note = "Aucune correspondance sur TOUS les mots-clés ; voici les meilleurs résultats partiels et d'autres fichiers de ce type."
    else:
        note = f"Aucun nom ne correspond à '{query}' parmi les {len(typed_files)} fichier(s) de type {cat_label}. Consulte 'candidates' pour voir les vrais fichiers présents."
    if truncated_scan:
        note += f" Attention : scan limité à {max_scan} fichiers ; précise un sous-dossier (ex: Téléchargements) si besoin."

    out_q: dict[str, Any] = {
        "ok": True,
        "root": str(root_path),
        "category": cat_label,
        "extensions": list(ext_tuple),
        "total_files_of_type": len(typed_files),
        "matches": matches,
        "candidates": candidates,
        "note": note,
    }
    if truncated_scan:
        out_q["truncated_scan"] = True
    return out_q


class _VisibleTextExtractor(HTMLParser):
    """Extrait le titre et le texte lisible d'une page HTML sans dépendances externes."""

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self.title_parts: list[str] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "nav", "footer", "aside"):
            self._skip_depth += 1
        elif t == "title":
            self._in_title = True
        elif t in ("p", "br", "li", "h1", "h2", "h3", "h4", "tr", "div", "article", "section"):
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("script", "style", "noscript", "svg", "nav", "footer", "aside") and self._skip_depth > 0:
            self._skip_depth -= 1
        elif t == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        cleaned = " ".join(data.split())
        if not cleaned:
            return
        if self._in_title:
            self.title_parts.append(cleaned)
        else:
            self.text_parts.append(cleaned + " ")


def _is_public_url(url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Seuls les schémas http:// et https:// sont autorisés."
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "ip6-localhost"):
        return False, "Hôte local interdit."
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        # Si résolution impossible ici, laisse urllib signaler l'erreur proprement
        return True, ""
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                return False, f"Adresse réseau interne interdite ({ip_str})."
        except ValueError:
            continue
    return True, ""


def web_read_page(url: str, *, max_chars: int = 5_000, timeout: float = 15.0) -> dict[str, Any]:
    """Télécharge et extrait le texte principal d'une page web (hors sandbox bwrap)."""
    clean_url = str(url or "").strip()
    ok_url, reason = _is_public_url(clean_url)
    if not ok_url:
        return {"ok": False, "url": clean_url, "error": reason}

    cap = max(500, min(12_000, int(max_chars or 5_000)))
    req = urllib.request.Request(
        clean_url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get("Content-Type") or "").lower()
            raw = resp.read(250_000)
            charset = "utf-8"
            m = re.search(r"charset=([a-zA-Z0-9_-]+)", ctype)
            if m:
                charset = m.group(1)
            decoded = raw.decode(charset, errors="replace")
            final_url = str(resp.geturl() or clean_url)
    except urllib.error.HTTPError as exc:
        return {"ok": False, "url": clean_url, "error": f"HTTP {exc.code} lors de la lecture de la page."}
    except Exception as exc:
        return {"ok": False, "url": clean_url, "error": f"Impossible de lire la page : {type(exc).__name__}: {exc}"}

    if "html" in ctype or "<html" in decoded[:500].lower():
        parser = _VisibleTextExtractor()
        try:
            parser.feed(decoded)
        except Exception:
            pass
        title = " ".join(parser.title_parts).strip()
        raw_text = "".join(parser.text_parts)
    else:
        title = ""
        raw_text = decoded

    lines = [ln.strip() for ln in raw_text.splitlines()]
    lines = [ln for ln in lines if len(ln) >= 2]
    text = "\n".join(lines)
    truncated = len(text) > cap
    if truncated:
        text = text[:cap] + "\n...[page tronquée]..."

    return {
        "ok": True,
        "url": final_url,
        "title": title,
        "text": text,
        "truncated": truncated,
    }
