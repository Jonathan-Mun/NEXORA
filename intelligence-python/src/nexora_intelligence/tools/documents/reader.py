"""Lecture de documents (§17) : TXT/MD/CSV, PDF, DOCX, ODT. Ne prétend jamais avoir lu ce qui n'a pas été extrait."""
from __future__ import annotations

import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from nexora_intelligence.tools.system.filesystem import _safe_home_path

_TEXT = {".txt", ".md", ".csv", ".log", ".py", ".rs", ".json", ".toml", ".yaml", ".yml", ".html", ".css", ".js", ".ts", ".sh", ".c", ".cpp"}
MAX_CHARS = 60000


def _fail(msg: str, **data: Any) -> dict[str, Any]:
    return {"ok": False, "data": data, "verified": False, "error": msg, "recoverable": False}


def _xml_text(zf: zipfile.ZipFile, member: str, para_tags: tuple[str, ...]) -> str:
    root = ET.fromstring(zf.read(member))
    paras = ["".join(el.itertext()) for el in root.iter() if el.tag.split("}")[-1] in para_tags]
    return "\n".join(p for p in paras if p.strip())


def extract_text(path: Path) -> tuple[str, str]:
    """Retourne (texte, méthode). Lève ValueError si le contenu ne peut pas être extrait."""
    ext = path.suffix.lower()
    if ext in _TEXT:
        return path.read_text(encoding="utf-8", errors="replace"), "texte"
    if ext == ".pdf":
        if shutil.which("pdftotext"):
            p = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=30)
            text = p.stdout
        else:
            try:
                from pypdf import PdfReader  # type: ignore
            except ImportError as exc:
                raise ValueError("Aucun extracteur PDF (installer poppler-utils ou pypdf)") from exc
            text = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages)
        if len(text.strip()) < 20:
            raise ValueError("PDF sans couche texte (scanné ?) : un OCR est nécessaire")
        return text, "pdf"
    if ext in {".docx", ".odt"}:
        try:
            with zipfile.ZipFile(path) as zf:
                if ext == ".docx":
                    text = _xml_text(zf, "word/document.xml", ("p",))
                else:
                    text = _xml_text(zf, "content.xml", ("p", "h"))
        except (zipfile.BadZipFile, KeyError, ET.ParseError) as exc:
            raise ValueError(f"Fichier {ext} illisible ou corrompu") from exc
        return text, ext[1:]
    raise ValueError(f"Format non pris en charge : {ext or 'sans extension'}")


def read(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        p = _safe_home_path(str(params.get("path") or ""))
    except Exception as exc:
        return _fail(str(exc))
    if not p.is_file():
        return _fail(f"Introuvable : {p}")
    try:
        text, method = extract_text(p)
    except ValueError as exc:
        return _fail(str(exc), path=str(p))
    start = max(0, int(params.get("offset") or 0))
    chunk = text[start:start + min(int(params.get("max_chars") or 12000), MAX_CHARS)]
    return {"ok": True, "data": {"path": str(p), "method": method, "total_chars": len(text), "offset": start,
                                 "chars": len(chunk), "truncated": start + len(chunk) < len(text), "content": chunk},
            "verified": bool(chunk.strip()), "error": None if chunk.strip() else "Document vide", "recoverable": False}


def search_content(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Retrouve des documents par leur contenu (§16.3) : recherche de mots dans les textes extraits."""
    query = str(params.get("query") or "").strip().lower()
    if not query:
        return _fail("Requête vide")
    try:
        base = _safe_home_path(str(params.get("directory") or "Documents"))
    except Exception as exc:
        return _fail(str(exc))
    if not base.is_dir():
        return _fail(f"Dossier introuvable : {base}")
    words = [w for w in re.split(r"\s+", query) if w]
    limit = max(1, min(int(params.get("max_results") or 20), 100))
    hits, scanned, skipped = [], 0, 0
    for f in base.rglob("*"):
        if len(hits) >= limit or scanned >= 2000:
            break
        if not f.is_file() or any(part in {".git", "node_modules", "__pycache__", ".cache"} for part in f.parts) or f.is_symlink():
            continue
        if f.suffix.lower() not in _TEXT | {".pdf", ".docx", ".odt"}:
            continue
        scanned += 1
        try:
            text, _ = extract_text(f)
        except Exception:
            skipped += 1
            continue
        low = text.lower()
        if all(w in low for w in words):
            i = low.find(words[0])
            hits.append({"path": str(f), "extract": " ".join(text[max(0, i - 60): i + 120].split())})
    return {"ok": True, "data": {"count": len(hits), "items": hits, "scanned": scanned, "unreadable": skipped}, "verified": True, "error": None, "recoverable": False}
