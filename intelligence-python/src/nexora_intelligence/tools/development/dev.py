"""Outils développement : état Git en lecture seule."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any


def git_status(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    raw_repo = str(params.get("repo") or ".").strip()
    repo_path = Path(os.path.expanduser(raw_repo)).resolve()
    if not repo_path.is_dir():
        return {"ok": False, "data": {}, "verified": False, "error": f"Dépôt introuvable : {repo_path}", "recoverable": False}
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_path), "status", "--short", "--branch"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()[:200] or f"code retour {proc.returncode}"
            return {"ok": False, "data": {"repo": str(repo_path)}, "verified": False, "error": err, "recoverable": False}
        out = proc.stdout.strip()
        return {"ok": True, "data": {"repo": str(repo_path), "git_status": out}, "verified": True, "error": None, "recoverable": False}
    except Exception as exc:
        return {"ok": False, "data": {}, "verified": False, "error": str(exc)[:200], "recoverable": False}
