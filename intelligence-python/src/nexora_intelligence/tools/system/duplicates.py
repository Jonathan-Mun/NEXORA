"""Recherche de doublons (§16.9) : même taille, puis même empreinte SHA-256. Ne supprime jamais rien."""
from __future__ import annotations

import hashlib
from collections import defaultdict
from pathlib import Path
from typing import Any

from nexora_intelligence.tools.system.filesystem import _safe_home_path


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def duplicate_search(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    try:
        base = _safe_home_path(str(params.get("directory") or "Téléchargements"))
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc), "recoverable": False}
    if not base.is_dir():
        return {"ok": False, "data": {}, "verified": False, "error": f"Dossier introuvable : {base}", "recoverable": False}
    min_size = max(1, int(params.get("min_size_bytes") or 1))
    by_size: dict[int, list[Path]] = defaultdict(list)
    for f in base.rglob("*"):
        if f.is_symlink() or not f.is_file() or any(p in {".git", "node_modules", ".cache"} for p in f.parts):
            continue
        size = f.stat().st_size
        if size >= min_size:
            by_size[size].append(f)
    groups = []
    for size, files in by_size.items():
        if len(files) < 2:
            continue
        by_hash: dict[str, list[Path]] = defaultdict(list)
        for f in files:
            by_hash[_sha256(f)].append(f)
        for digest, same in by_hash.items():
            if len(same) > 1:
                groups.append({"sha256": digest, "size_bytes": size, "files": [str(x) for x in sorted(same)]})
    groups.sort(key=lambda g: -g["size_bytes"] * (len(g["files"]) - 1))
    wasted = sum(g["size_bytes"] * (len(g["files"]) - 1) for g in groups)
    return {"ok": True, "data": {"groups": groups[:50], "group_count": len(groups), "wasted_bytes": wasted, "note": "Même contenu uniquement ; aucune suppression effectuée"},
            "verified": True, "error": None, "recoverable": False}
