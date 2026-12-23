"""Opérations fichiers confinées au dossier personnel."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any


def _safe_home_path(raw: str) -> Path:
    home = Path.home().resolve()
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    resolved.relative_to(home)
    for forbidden in (".ssh", ".gnupg", ".aws", ".env"):
        if forbidden in resolved.parts:
            raise PermissionError(f"Accès interdit à {forbidden}")
    return resolved


def verify_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw = str(params.get("path") or "").strip()
    if not raw:
        return {"ok": False, "data": {}, "verified": False, "error": "Chemin manquant", "recoverable": False}
    p = Path(os.path.expanduser(raw))
    exists = p.is_file()
    size = p.stat().st_size if exists else 0
    ok = exists and size > 0
    return {
        "ok": ok,
        "data": {"path": str(p), "exists": exists, "size_bytes": size},
        "verified": ok,
        "error": None if ok else ("Fichier vide" if exists else "Fichier introuvable"),
        "recoverable": False,
    }


def read_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        p = _safe_home_path(str(params.get("path") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    if not p.is_file():
        return {"ok": False, "data": {}, "verified": False, "error": f"Introuvable : {p}", "recoverable": False}
    text = p.read_text(encoding="utf-8", errors="replace")[:12000]
    return {"ok": True, "data": {"path": str(p), "content": text, "chars": len(text)}, "verified": True, "error": None, "recoverable": False}


def write_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        p = _safe_home_path(str(params.get("path") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    content = str(params.get("content") or "")
    mode = str(params.get("mode") or "overwrite")
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "path": str(p), "bytes": len(content.encode())}, "verified": True, "error": None, "recoverable": False}
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a" if mode == "append" else "w", encoding="utf-8") as f:
        f.write(content)
    return {"ok": True, "data": {"path": str(p), "exists": p.is_file(), "size_bytes": p.stat().st_size}, "verified": p.is_file(), "error": None, "recoverable": False}


def move_file(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        src = _safe_home_path(str(params.get("src") or ""))
        dst = _safe_home_path(str(params.get("dst") or ""))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    if not src.exists():
        return {"ok": False, "data": {}, "verified": False, "error": f"Source introuvable : {src}", "recoverable": False}
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "src": str(src), "dst": str(dst)}, "verified": True, "error": None, "recoverable": False}
    dst.parent.mkdir(parents=True, exist_ok=True)
    final = shutil.move(str(src), str(dst))
    return {"ok": True, "data": {"path": str(final), "exists": Path(final).exists()}, "verified": Path(final).exists(), "error": None, "recoverable": False}
