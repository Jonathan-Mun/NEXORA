"""Filtrage strict (non-récursif, multi-extensions) et sélection intelligente par nom de fichier.

Outils additifs (ne modifient pas system.find_files ni system.move_files/trash_files) :
- system.list_files_filtered : liste les fichiers d'un dossier sous $HOME en respectant strictement
  recursive=false (ne descend jamais dans les sous-dossiers) et extensions=[".epub", ".pdf"].
- system.select_files_by_name : lit les noms de fichiers candidats et sélectionne ceux qui
  correspondent au critère demandé (ex: "romans", "cours", "factures") avec explication par fichier.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

_FORBIDDEN_PARTS = {".ssh", ".gnupg", ".aws", ".env"}

_KIND_EXTS: dict[str, set[str]] = {
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".flv", ".wmv"},
    "image": {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"},
    "audio": {".mp3", ".flac", ".wav", ".ogg", ".m4a", ".aac", ".opus"},
    "document": {".pdf", ".docx", ".doc", ".odt", ".txt", ".md", ".csv", ".xlsx", ".epub", ".mobi"},
    "book": {".epub", ".pdf", ".mobi", ".azw3", ".fb2", ".djvu"},
    "ebook": {".epub", ".mobi", ".azw3", ".fb2", ".pdf"},
    "archive": {".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar"},
    "code": {".py", ".rs", ".ts", ".tsx", ".js", ".jsx", ".c", ".cpp", ".h", ".go", ".java", ".json", ".toml", ".yaml", ".yml"},
}

_FOLDER_ALIASES: dict[str, tuple[str, ...]] = {
    "downloads": ("Téléchargements", "Downloads"),
    "telechargements": ("Téléchargements", "Downloads"),
    "documents": ("Documents",),
    "pictures": ("Images", "Pictures"),
    "images": ("Images", "Pictures"),
    "videos": ("Vidéos", "Videos"),
    "music": ("Musique", "Music"),
    "musique": ("Musique", "Music"),
    "desktop": ("Bureau", "Desktop"),
    "bureau": ("Bureau", "Desktop"),
}

_ACADEMIC_OR_TECH_PATTERNS = re.compile(
    r"\b(rapport|report|tp\d*|td\d*|cm\d*|cours|course|lecture|exercice|exercise|"
    r"corrige|solution|examen|exam|partiel|syllabus|annale|resume|cv|facture|"
    r"invoice|devis|attestation|certificat|bulletin|memoire|these|thesis|"
    r"presentation|slides|diapo|dataset|schema|diagramme|mri|irm|model|modele|"
    r"lab\d*|notebook|projet|project|readme|changelog|license|contrat|contract|"
    r"notice|datasheet|specification|spec|manuel\s+technique|manuel\s+utilisation)\b",
    re.I,
)

_NOVEL_HINT_PATTERNS = re.compile(
    r"\b(roman|novel|tome|vol\d*|volume|trilogie|saga|fable|conte|recit|"
    r"histoire|edition|poche|folio|pocket|penguin|fiction|nuances|nuisances|"
    r"d?epictete|stoic\w*|philosoph\w*|poesie|theatre|biographie|memoires|"
    r"petit\s+prince|harry\s+potter|dune|seigneur\s+des\s+anneaux|germinal|"
    r"etranger|miserables|comte\s+de\s+monte|1984|foundation|fondation)\b",
    re.I,
)

_CATEGORY_PATTERNS: dict[str, tuple[re.Pattern[str], re.Pattern[str] | None]] = {
    "cours": (re.compile(r"\b(cours|course|cm\d*|td\d*|tp\d*|lecture|syllabus|exercice|chapitre|lesson|ml|ia)\b", re.I), None),
    "tp": (re.compile(r"\b(tp\d*|lab\d*|rapport|mri|irm|model)\b", re.I), None),
    "rapport": (re.compile(r"\b(rapport|report|compte.?rendu|memoire|these|synthesis|synthese)\b", re.I), None),
    "facture": (re.compile(r"\b(facture|invoice|devis|recu|receipt|paie|bulletin|rib|attestation)\b", re.I), None),
    "cv": (re.compile(r"\b(cv|curriculum|resume|lettre\s+de\s+motivation)\b", re.I), None),
    "archive": (re.compile(r"\.(zip|tar|gz|bz2|xz|7z|rar)$", re.I), None),
}


def _norm(text: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"[_\-\.]+", " ", s).strip()


def _resolve_dir_under_home(raw_dir: str | None) -> Path:
    home = Path.home().resolve()
    if not raw_dir or not str(raw_dir).strip():
        return home
    s = str(raw_dir).strip()
    norm_s = _norm(s)
    p = Path(os.path.expanduser(s))
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    resolved.relative_to(home)
    if any(part in _FORBIDDEN_PARTS for part in resolved.parts):
        raise PermissionError("Accès refusé à un dossier sensible")
    if resolved.exists():
        return resolved
    for cand in _FOLDER_ALIASES.get(norm_s, ()):
        cp = (home / cand).resolve()
        if cp.is_dir():
            return cp
    return resolved


def _parse_extensions(raw_exts: Any) -> list[str]:
    if not raw_exts:
        return []
    tokens: list[str] = []
    if isinstance(raw_exts, str):
        tokens = re.split(r"[,;\s]+", raw_exts.strip())
    elif isinstance(raw_exts, (list, tuple, set)):
        for x in raw_exts:
            tokens.extend(re.split(r"[,;\s]+", str(x).strip()))
    out: list[str] = []
    seen: set[str] = set()
    for t in tokens:
        t = t.strip().lower()
        if not t:
            continue
        if not t.startswith("."):
            t = "." + t
        if re.fullmatch(r"\.[a-z0-9]{1,10}", t) and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("true", "1", "yes", "oui"):
        return True
    if s in ("false", "0", "no", "non"):
        return False
    return default


def _entry_info(fp: Path) -> dict[str, Any] | None:
    try:
        st = fp.stat()
    except OSError:
        return None
    return {
        "path": str(fp),
        "name": fp.name,
        "ext": fp.suffix.lower(),
        "size_bytes": st.st_size,
        "mtime_iso": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
    }


def list_files_filtered(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw_dir = str(params.get("directory") or "").strip() or None
    recursive = _as_bool(params.get("recursive"), default=False)
    pattern = str(params.get("pattern") or "").strip().lower()
    kind = str(params.get("kind") or "any").strip().lower()
    max_results = max(1, min(500, int(params.get("max_results") or 100)))
    explicit_exts = _parse_extensions(params.get("extensions"))

    try:
        base = _resolve_dir_under_home(raw_dir)
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": f"Chemin refusé : {exc}", "recoverable": False}

    if not base.is_dir():
        return {"ok": False, "data": {}, "verified": False, "error": f"Dossier introuvable : {base}", "recoverable": False}

    allowed_exts: set[str] | None = set(explicit_exts) if explicit_exts else _KIND_EXTS.get(kind)
    items: list[dict[str, Any]] = []

    if not recursive:
        try:
            with os.scandir(base) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    try:
                        if not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    fp = Path(entry.path)
                    if allowed_exts and fp.suffix.lower() not in allowed_exts:
                        continue
                    if pattern and pattern not in entry.name.lower():
                        continue
                    info = _entry_info(fp)
                    if info:
                        items.append(info)
                    if len(items) >= max_results:
                        break
        except OSError as exc:
            return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    else:
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".git", ".venv")]
            for fn in files:
                if fn.startswith("."):
                    continue
                fp = Path(root) / fn
                if allowed_exts and fp.suffix.lower() not in allowed_exts:
                    continue
                if pattern and pattern not in fn.lower():
                    continue
                info = _entry_info(fp)
                if info:
                    items.append(info)
                if len(items) >= max_results:
                    break
            if len(items) >= max_results:
                break

    items.sort(key=lambda x: x["name"].lower())
    return {
        "ok": True,
        "data": {
            "directory": str(base),
            "recursive": recursive,
            "kind": kind,
            "extensions": sorted(allowed_exts) if allowed_exts else [],
            "pattern": pattern,
            "count": len(items),
            "items": items,
            "paths": [x["path"] for x in items],
        },
        "verified": True,
        "error": None,
        "recoverable": False,
    }


def _heuristic_select(candidates: list[dict[str, Any]], criteria: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    crit_norm = _norm(criteria)
    selected: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    want_novel = any(k in crit_norm for k in ("roman", "livre", "book", "ebook", "novel", "fiction", "lecture", "litterature"))
    matched_cat: str | None = None
    if not want_novel:
        for cat in _CATEGORY_PATTERNS:
            if cat in crit_norm:
                matched_cat = cat
                break

    stop = {"ceux", "qui", "sont", "des", "les", "une", "pour", "dans", "avec", "tout", "tous", "toutes", "fichier", "fichiers", "nom", "noms", "de", "du", "la", "le", "et", "ou", "est", "un", "sur", "pas", "selectionne", "lis", "leur", "mettre", "met", "roman", "romans", "livre", "livres"}
    crit_tokens = [t for t in crit_norm.split() if len(t) >= 3 and t not in stop]

    for c in candidates:
        name = str(c.get("name") or Path(str(c.get("path") or "")).name)
        ext = str(c.get("ext") or Path(name).suffix).lower()
        stem_norm = _norm(Path(name).stem)

        if want_novel:
            if _ACADEMIC_OR_TECH_PATTERNS.search(stem_norm):
                rejected.append({"name": name, "reason": "Document académique, technique ou administratif exclu"})
                continue
            if ext in (".epub", ".mobi", ".azw3", ".fb2"):
                selected.append({**c, "name": name, "reason": f"Format livre/e-book ({ext})"})
                continue
            if _NOVEL_HINT_PATTERNS.search(stem_norm):
                selected.append({**c, "name": name, "reason": "Titre ou mot-clé évoquant un roman/livre"})
                continue
            has_digits_heavy = bool(re.search(r"\b\d{4,}\b", stem_norm)) or bool(re.search(r"\b(v\d+|rev\d+|scan|img|doc)\b", stem_norm))
            if ext == ".pdf" and not has_digits_heavy and len(stem_norm.split()) >= 2:
                rejected.append({"name": name, "reason": "PDF ambigu (ni indice explicite de roman ni rapport évident)"})
                continue
            rejected.append({"name": name, "reason": "Ne semble pas être un roman"})
            continue

        if matched_cat:
            pos_re, neg_re = _CATEGORY_PATTERNS[matched_cat]
            target_text = name if matched_cat == "archive" else stem_norm
            if pos_re.search(target_text) and not (neg_re and neg_re.search(target_text)):
                selected.append({**c, "name": name, "reason": f"Correspond à la catégorie '{matched_cat}'"})
            else:
                rejected.append({"name": name, "reason": f"Ne correspond pas à '{matched_cat}'"})
            continue

        if crit_tokens and any(t in stem_norm for t in crit_tokens):
            hit_tok = next(t for t in crit_tokens if t in stem_norm)
            selected.append({**c, "name": name, "reason": f"Contient le mot-clé '{hit_tok}'"})
        else:
            rejected.append({"name": name, "reason": "Critère non détecté dans le nom"})

    return selected, rejected


def _try_llm_select(candidates: list[dict[str, Any]], criteria: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Raffine la sélection uniquement sur les NOMS de fichiers via le routeur LLM configuré."""
    try:
        from nexora_intelligence.models.client import FallbackLLMRouter, LLMRequest
        from nexora_intelligence.schemas.contracts import extract_json_object
    except Exception:
        return None
    root_env = os.environ.get("NEXORA_ROOT")
    repo_root = Path(root_env) if root_env else Path.cwd()
    router = FallbackLLMRouter.from_config(repo_root, role="planner")
    if not router.clients:
        return None

    numbered = [{"index": i, "name": c["name"], "ext": c.get("ext", "")} for i, c in enumerate(candidates)]
    sys_prompt = (
        "Tu es un classifieur strict de noms de fichiers. "
        "À partir d'une liste numérotée de fichiers (uniquement leur nom et extension) et d'un critère utilisateur, "
        "sélectionne UNIQUEMENT les fichiers qui correspondent réellement au critère. "
        "Exclus les rapports de TP, cours, factures, documents administratifs si l'utilisateur demande des romans/livres. "
        "Réponds UNIQUEMENT en JSON strict : "
        '{"selected":[{"index":0,"reason":"courte raison en français"}],"rejected":[{"index":1,"reason":"courte raison"}]}'
    )
    user_payload = json.dumps({"criteria": criteria, "files": numbered}, ensure_ascii=False)
    try:
        resp = router.complete(
            LLMRequest(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_payload},
                ],
                max_tokens=900,
                temperature=0.0,
                json_mode=True,
            )
        )
        obj = extract_json_object(resp.text)
    except Exception:
        return None

    raw_sel = obj.get("selected")
    if not isinstance(raw_sel, list):
        return None

    selected: list[dict[str, Any]] = []
    chosen_idxs: set[int] = set()
    for item in raw_sel:
        if not isinstance(item, dict):
            continue
        try:
            idx = int(item.get("index"))
        except (TypeError, ValueError):
            continue
        if idx < 0 or idx >= len(candidates) or idx in chosen_idxs:
            continue
        chosen_idxs.add(idx)
        reason = str(item.get("reason") or "Sélectionné selon le critère").strip()[:120]
        selected.append({**candidates[idx], "reason": reason})

    rej_reasons: dict[int, str] = {}
    if isinstance(obj.get("rejected"), list):
        for r in obj["rejected"]:
            if isinstance(r, dict):
                try:
                    rej_reasons[int(r.get("index"))] = str(r.get("reason") or "Exclu").strip()[:120]
                except (TypeError, ValueError):
                    continue

    rejected = [
        {"name": c["name"], "reason": rej_reasons.get(i, "Non sélectionné")}
        for i, c in enumerate(candidates)
        if i not in chosen_idxs
    ]
    return selected, rejected


def select_files_by_name(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    criteria = str(params.get("criteria") or params.get("category") or "").strip()
    if not criteria:
        return {"ok": False, "data": {}, "verified": False, "error": "Critère de sélection manquant", "recoverable": False}

    use_llm = _as_bool(params.get("use_llm"), default=True)
    raw_items = params.get("items")
    candidates: list[dict[str, Any]] = []
    base_dir = ""
    recursive = _as_bool(params.get("recursive"), default=False)

    if isinstance(raw_items, list) and raw_items:
        for entry in raw_items:
            if isinstance(entry, dict) and entry.get("path"):
                fp = Path(str(entry["path"]))
                candidates.append({
                    "path": str(fp),
                    "name": str(entry.get("name") or fp.name),
                    "ext": str(entry.get("ext") or fp.suffix).lower(),
                    "size_bytes": int(entry.get("size_bytes") or 0),
                })
            elif isinstance(entry, str) and entry.strip():
                fp = Path(entry.strip())
                candidates.append({
                    "path": str(fp),
                    "name": fp.name,
                    "ext": fp.suffix.lower(),
                    "size_bytes": 0,
                })
    else:
        listed = list_files_filtered({
            "directory": params.get("directory") or "Téléchargements",
            "recursive": recursive,
            "extensions": params.get("extensions"),
            "kind": params.get("kind") or "any",
            "pattern": params.get("pattern") or "",
            "max_results": params.get("max_results") or 100,
        })
        if not listed["ok"]:
            return listed
        base_dir = listed["data"]["directory"]
        candidates = list(listed["data"]["items"])

    if not candidates:
        return {
            "ok": True,
            "data": {
                "directory": base_dir,
                "recursive": recursive,
                "criteria": criteria,
                "method": "empty",
                "candidate_count": 0,
                "selected_count": 0,
                "items": [],
                "paths": [],
                "rejected_items": [],
            },
            "verified": True,
            "error": None,
            "recoverable": False,
        }

    method = "heuristic"
    res: tuple[list[dict[str, Any]], list[dict[str, Any]]] | None = None
    if use_llm:
        res = _try_llm_select(candidates, criteria)
        if res is not None:
            method = "llm+verified"

    if res is None:
        res = _heuristic_select(candidates, criteria)

    selected, rejected = res
    return {
        "ok": True,
        "data": {
            "directory": base_dir,
            "recursive": recursive,
            "criteria": criteria,
            "method": method,
            "candidate_count": len(candidates),
            "selected_count": len(selected),
            "items": selected,
            "paths": [x["path"] for x in selected],
            "rejected_items": rejected[:25],
        },
        "verified": True,
        "error": None,
        "recoverable": False,
    }
