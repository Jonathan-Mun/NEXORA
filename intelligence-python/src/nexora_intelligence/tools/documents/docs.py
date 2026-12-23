"""Outils documents & données : analyse CSV sans dépendance externe."""
from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Any


def read_csv_summary(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw = str(params.get("path") or "").strip()
    if not raw:
        return {"ok": False, "data": {}, "verified": False, "error": "Chemin CSV manquant", "recoverable": False}
    p = Path(os.path.expanduser(raw))
    if not p.is_absolute() and not p.is_file():
        candidate = Path.home() / p
        if candidate.is_file():
            p = candidate
    if not p.is_file():
        return {"ok": False, "data": {}, "verified": False, "error": f"CSV introuvable : {p}", "recoverable": False}
    with open(p, newline="", encoding="utf-8", errors="replace") as f:
        reader = csv.DictReader(f)
        cols = list(reader.fieldnames or [])
        rows = 0
        missing = {c: 0 for c in cols}
        for row in reader:
            rows += 1
            for c in cols:
                if not str(row.get(c) or "").strip():
                    missing[c] += 1
    return {
        "ok": True,
        "data": {"path": str(p.resolve()), "rows": rows, "columns": cols, "missing_values": missing},
        "verified": True,
        "error": None,
        "recoverable": False,
    }
