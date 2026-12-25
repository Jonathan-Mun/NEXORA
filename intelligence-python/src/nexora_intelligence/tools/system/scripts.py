"""Exécution de scripts multi-lignes (bash / sh / python3), toujours après confirmation du Garde Rust."""
from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

_INTERPRETERS = {"bash": "/bin/bash", "sh": "/bin/sh", "python3": "python3"}


def _fail(msg: str, **data: Any) -> dict[str, Any]:
    return {"ok": False, "data": data, "verified": False, "error": msg, "recoverable": False}


def run_script(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    interp = str(params.get("interpreter") or "bash")
    body = str(params.get("script") or "")
    if interp not in _INTERPRETERS:
        return _fail(f"Interpréteur non autorisé : {interp}")
    if not body.strip():
        return _fail("Script vide")
    if len(body) > 20000:
        return _fail("Script trop long (20000 caractères au plus)")
    timeout = max(1, min(int(params.get("timeout") or 120), 900))
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "interpreter": interp, "lines": len(body.splitlines())}, "verified": True, "error": None, "recoverable": False}
    # Le script est écrit dans ~/.nexora/scripts : trace conservée, exécution avec le même interpréteur que demandé.
    folder = Path.home() / ".nexora" / "scripts"
    folder.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"run_{int(time.time())}_", suffix=".py" if interp == "python3" else ".sh", dir=folder)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(body if body.endswith("\n") else body + "\n")
    os.chmod(name, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)
    argv = [_INTERPRETERS[interp]] + (["-e", name] if interp in {"bash", "sh"} else [name])
    cwd = str(Path.home())
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, cwd=cwd, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "data": {"script_file": name}, "verified": False, "error": f"Délai dépassé ({timeout}s)", "recoverable": True}
    ok = proc.returncode == 0
    return {
        "ok": ok,
        "data": {"script_file": name, "interpreter": interp, "returncode": proc.returncode, "stdout": proc.stdout[:6000], "stderr": proc.stderr[:2000]},
        "verified": ok,
        "error": None if ok else (proc.stderr.strip()[:300] or f"code retour {proc.returncode}"),
        "recoverable": False,
    }
