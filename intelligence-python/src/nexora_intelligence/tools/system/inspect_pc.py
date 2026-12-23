"""Inspection système précise : vrai % CPU (/proc/stat) et liste des applications installées.

Outils additifs (ne modifient pas terminal.py ni apps.py) :
- system.cpu_usage : calcule le vrai taux d'utilisation CPU global en échantillonnant
  /proc/stat (intervalle 0.25s) + charge moyenne + top processus CPU.
- system.list_installed_apps : liste les applications installées (.desktop, Snap, Flatpak,
  config/apps.local.toml) sans doublon, filtrable par nom.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import time
import tomllib
import unicodedata
from pathlib import Path
from typing import Any

_DESKTOP_DIRS = (
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path.home() / ".local/share/applications",
    Path("/var/lib/snapd/desktop/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
    Path("/var/lib/flatpak/exports/share/applications"),
)


def _norm(text: str) -> str:
    s = "".join(
        c for c in unicodedata.normalize("NFD", str(text or "").lower())
        if unicodedata.category(c) != "Mn"
    )
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


def _parse_proc_stat_cpu(text: str) -> tuple[int, int] | None:
    """Retourne (total, idle) depuis la première ligne cpu de /proc/stat."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            parts = line.split()[1:]
            try:
                vals = [int(x) for x in parts]
            except ValueError:
                return None
            if len(vals) < 4:
                return None
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            total = sum(vals)
            return total, idle
    return None


def cpu_usage(_params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Mesure le vrai % CPU global via deux lectures rapides de /proc/stat."""
    cpu_pct: float | None = None
    try:
        s1 = _parse_proc_stat_cpu(Path("/proc/stat").read_text(encoding="utf-8"))
        time.sleep(0.25)
        s2 = _parse_proc_stat_cpu(Path("/proc/stat").read_text(encoding="utf-8"))
        if s1 and s2:
            dt = s2[0] - s1[0]
            di = s2[1] - s1[1]
            if dt > 0:
                cpu_pct = round(max(0.0, min(100.0, (dt - di) * 100.0 / dt)), 1)
    except OSError:
        cpu_pct = None

    load_1 = load_5 = load_15 = None
    try:
        load_1, load_5, load_15 = (round(x, 2) for x in os.getloadavg())
    except OSError:
        pass

    top_procs: list[dict[str, Any]] = []
    try:
        out = subprocess.check_output(
            ["ps", "-eo", "comm,%cpu,%mem", "--sort=-%cpu"],
            text=True,
            timeout=5,
        )
        for line in out.splitlines()[1:6]:
            parts = line.strip().split()
            # [NEXORA V1.3 SKIP PS]
            if len(parts) >= 3 and parts[0].lower() != "ps":
                try:
                    top_procs.append({
                        "name": parts[0],
                        "cpu_pct": float(parts[1]),
                        "mem_pct": float(parts[2]),
                    })
                except ValueError:
                    continue
    except Exception:
        pass

    data: dict[str, Any] = {
        "cpu_percent": cpu_pct,
        "cpu_cores": os.cpu_count(),
        "load_avg_1m": load_1,
        "load_avg_5m": load_5,
        "load_avg_15m": load_15,
        "top_cpu_processes": top_procs,
    }
    ok = cpu_pct is not None or bool(top_procs)
    return {
        "ok": ok,
        "data": data,
        "verified": cpu_pct is not None,
        "error": None if ok else "Impossible de lire l'utilisation CPU",
        "recoverable": False,
    }


def _parse_desktop_name(path: Path, lang: str) -> str | None:
    data: dict[str, str] = {}
    inside = False
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            inside = line == "[Desktop Entry]"
            continue
        if inside and "=" in line:
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip()
    if data.get("Type") != "Application":
        return None
    if data.get("NoDisplay", "").lower() == "true" or data.get("Hidden", "").lower() == "true":
        return None
    return data.get(f"Name[{lang}]") or data.get("Name") or path.stem


def list_installed_apps(params: dict[str, Any], dry_run: bool = False) -> dict[str, Any]:
    """Liste proprement les applications installées sur le PC (sans doublon)."""
    flt = _norm(str(params.get("filter") or ""))
    max_results = max(5, min(200, int(params.get("max_results") or 80)))
    lang = (os.environ.get("LANG") or "fr")[:2]

    found: dict[str, dict[str, str]] = {}

    def add(name: str, source: str) -> None:
        clean = str(name or "").strip()
        key = _norm(clean)
        if not key:
            return
        if flt and flt not in key:
            return
        if key not in found:
            found[key] = {"name": clean, "source": source}

    # 1. Fichiers .desktop (inclut apt, snap desktop, flatpak desktop)
    for folder in _DESKTOP_DIRS:
        if not folder.is_dir():
            continue
        src = "snap" if "snap" in str(folder) else ("flatpak" if "flatpak" in str(folder) else "système")
        for f in sorted(folder.glob("*.desktop")):
            nm = _parse_desktop_name(f, lang)
            if nm:
                add(nm, src)

    # 2. Snap CLI (uniquement si snap est présent)
    if shutil.which("snap"):
        try:
            out = subprocess.check_output(["snap", "list"], text=True, stderr=subprocess.DEVNULL, timeout=4)
            for line in out.splitlines()[1:]:
                parts = line.split()
                if parts and parts[0] not in ("bare", "core", "core18", "core20", "core22", "core24", "snapd", "gtk-common-themes", "gnome-42-2204", "gnome-46-2404", "mesa-2404"):
                    add(parts[0], "snap")
        except Exception:
            pass

    # 3. Flatpak CLI
    if shutil.which("flatpak"):
        try:
            out = subprocess.check_output(
                ["flatpak", "list", "--app", "--columns=name"],
                text=True,
                stderr=subprocess.DEVNULL,
                timeout=4,
            )
            for line in out.splitlines():
                if line.strip():
                    add(line.strip(), "flatpak")
        except Exception:
            pass

    # 4. config/apps.local.toml si présent
    root_env = os.environ.get("NEXORA_ROOT")
    cfg = (Path(root_env) / "config/apps.local.toml") if root_env else Path("config/apps.local.toml")
    if cfg.is_file():
        try:
            parsed = tomllib.loads(cfg.read_text(encoding="utf-8"))
            apps = parsed.get("apps") if isinstance(parsed, dict) else None
            if isinstance(apps, dict):
                for alias in apps:
                    add(str(alias), "local")
        except Exception:
            pass

    ordered = sorted(found.values(), key=lambda x: _norm(x["name"]))
    return {
        "ok": True,
        "data": {
            "total_count": len(ordered),
            "installed_apps": ordered[:max_results],
            "app_names": [x["name"] for x in ordered[:max_results]],
            "filter": flt,
        },
        "verified": True,
        "error": None,
        "recoverable": False,
    }
