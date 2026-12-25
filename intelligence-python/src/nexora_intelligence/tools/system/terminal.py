"""Outils système : info machine, recherche de fichiers, commande contrôlée."""
from __future__ import annotations

import fnmatch
import os
import re
import platform
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".flv", ".wmv"}
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
_DOC_EXTS = {".pdf", ".docx", ".doc", ".odt", ".txt", ".md", ".csv", ".xlsx"}


def _resolve_under_home(raw_path: str | None, default_subdir: str = "") -> Path:
    home = Path.home().resolve()
    if not raw_path:
        target = (home / default_subdir) if default_subdir else home
        return target.resolve()
    p = Path(os.path.expanduser(raw_path))
    if not p.is_absolute():
        p = home / p
    resolved = p.resolve()
    resolved.relative_to(home)
    return resolved


def find_files(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    kind = str(params.get("kind") or "any").strip().lower()
    pattern = str(params.get("pattern") or "").strip().lower()
    max_results = max(1, min(200, int(params.get("max_results") or 50)))
    max_size_kb = params.get("max_size_kb")
    max_size_bytes = int(float(max_size_kb) * 1024) if max_size_kb not in (None, "") else None
    raw_dir = str(params.get("directory") or "").strip() or None
    try:
        base = _resolve_under_home(raw_dir)
    except Exception:
        return {"ok": False, "data": {}, "verified": False, "error": "Chemin hors du dossier personnel refusé", "recoverable": False}

    # Support FR/EN courant pour Téléchargements/Downloads
    if not base.exists() and raw_dir and raw_dir.lower() in ("downloads", "téléchargements", "telechargements"):
        for cand in ("Téléchargements", "Downloads"):
            c = Path.home() / cand
            if c.is_dir():
                base = c
                break
    if not base.is_dir():
        return {"ok": False, "data": {}, "verified": False, "error": f"Dossier introuvable : {base}", "recoverable": False}

    exts = {"video": _VIDEO_EXTS, "image": _IMAGE_EXTS, "document": _DOC_EXTS}.get(kind)
    items: list[dict[str, Any]] = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", ".git")]
        for fn in files:
            fp = Path(root) / fn
            if exts and fp.suffix.lower() not in exts:
                continue
            if pattern:
                fn_low = fn.lower()
                if any(ch in pattern for ch in "*?[]"):
                    if not fnmatch.fnmatch(fn_low, pattern):
                        continue
                else:
                    tokens = [t for t in re.split(r"[\s,;]+", pattern) if t]
                    if len(tokens) > 1:
                        if not all(t in fn_low for t in tokens):
                            continue
                    elif pattern not in fn_low:
                        continue
            try:
                st = fp.stat()
            except OSError:
                continue
            if max_size_bytes is not None and st.st_size > max_size_bytes:
                continue
            items.append({"path": str(fp), "name": fn, "size_bytes": st.st_size})
            if len(items) >= max_results:
                break
        if len(items) >= max_results:
            break
    items.sort(key=lambda x: x["name"].lower())
    return {
        "ok": True,
        "data": {"directory": str(base), "kind": kind, "count": len(items), "items": items},
        "verified": True,
        "error": None,
        "recoverable": False,
    }


def system_info(_params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {
        "os": platform.platform(),
        "kernel": platform.release(),
        "cpu_count": os.cpu_count(),
    }
    try:
        du = shutil.disk_usage("/")
        info["disk_total_gb"] = round(du.total / (1024**3), 1)
        info["disk_used_gb"] = round(du.used / (1024**3), 1)
        info["disk_free_gb"] = round(du.free / (1024**3), 1)
        info["disk_used_pct"] = round(du.used * 100 / max(du.total, 1), 1)
    except OSError:
        pass
    try:
        with open("/proc/meminfo", encoding="utf-8") as f:
            mem = {}
            for line in f:
                parts = line.split(":")
                if len(parts) == 2:
                    mem[parts[0].strip()] = int(parts[1].strip().split()[0])
        if "MemTotal" in mem and "MemAvailable" in mem:
            tot = mem["MemTotal"] / (1024**2)
            avail = mem["MemAvailable"] / (1024**2)
            info["ram_total_gb"] = round(tot, 2)
            info["ram_used_gb"] = round(tot - avail, 2)
            info["ram_available_gb"] = round(avail, 2)
    except OSError:
        pass
    try:
        out = subprocess.check_output(["ps", "-eo", "comm,%cpu,%mem", "--sort=-%mem"], text=True, timeout=5)
        info["top_processes"] = [ln.strip() for ln in out.splitlines()[1:6] if ln.strip()]
    except Exception:
        pass
    return {"ok": True, "data": info, "verified": True, "error": None, "recoverable": False}


def run_command(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    cmd = str(params.get("command") or "").strip()
    if not cmd:
        return {"ok": False, "data": {}, "verified": False, "error": "Commande vide", "recoverable": False}
    if re.search(r"\$[A-Za-z_]\w*\.[A-Za-z_]", cmd):
        return {
            "ok": False,
            "data": {"command": cmd},
            "verified": False,
            "error": "Référence NEXORA non résolue dans la commande shell — utilise un outil dédié (ex: system.trash_files) avec items: '$cle.items'",
            "recoverable": False,
        }
    if dry_run:
        return {"ok": True, "data": {"dry_run": True, "command": cmd, "stdout": f"[DRY-RUN] {cmd}"}, "verified": True, "error": None, "recoverable": False}

    # Autorité du Garde Rust : on n'exécute QUE l'argv qu'il a résolu (jamais la chaîne brute du modèle).
    resolved = params.get("_resolved")
    if not isinstance(resolved, dict) or not resolved.get("program"):
        return {"ok": False, "data": {"command": cmd}, "verified": False,
                "error": "Commande non approuvée par le Garde (argv résolu absent) : exécution refusée", "recoverable": False}
    argv = [str(resolved["program"])] + [str(a) for a in (resolved.get("args") or [])]
    timeout = max(1, min(int(params.get("timeout") or 20), 600))
    shown = " ".join(shlex.quote(a) for a in argv)

    if os.path.basename(argv[0]) == "sudo":
        try:
            with open("/dev/tty", "r+b", buffering=0) as tty:
                proc = subprocess.run(argv, stdin=tty, stdout=tty, stderr=tty, timeout=300)
        except OSError:
            return {"ok": False, "data": {"command": cmd}, "verified": False, "error": "sudo interactif indisponible sans terminal (/dev/tty)", "recoverable": False}
        except subprocess.TimeoutExpired:
            return {"ok": False, "data": {"command": cmd}, "verified": False, "error": "Délai sudo dépassé (300s)", "recoverable": False}
        ok = proc.returncode == 0
        return {"ok": ok, "data": {"command": cmd, "returncode": proc.returncode, "interactive_tty": True},
                "verified": ok, "error": None if ok else f"Commande sudo terminée avec le code {proc.returncode}", "recoverable": False}

    if resolved.get("detached"):
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            return {"ok": False, "data": {"command": cmd}, "verified": False, "error": f"Lancement impossible : {exc}", "recoverable": False}
        alive = proc.poll() is None
        return {"ok": alive, "data": {"command": cmd, "pid": proc.pid, "detached": True},
                "verified": alive, "error": None if alive else f"Le programme s'est arrêté (code {proc.returncode})", "recoverable": False}

    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        ok = proc.returncode == 0
        return {
            "ok": ok,
            "data": {"command": cmd, "executed": shown, "returncode": proc.returncode, "stdout": proc.stdout[:4000], "stderr": proc.stderr[:1000]},
            "verified": ok,
            "error": None if ok else (proc.stderr.strip()[:300] or f"code retour {proc.returncode}"),
            "recoverable": False,
        }
    except FileNotFoundError:
        return {"ok": False, "data": {"command": cmd}, "verified": False, "error": f"Programme introuvable : {argv[0]}", "recoverable": False}
    except subprocess.TimeoutExpired:
        return {"ok": False, "data": {}, "verified": False, "error": f"Délai d'exécution dépassé ({timeout}s)", "recoverable": True}
