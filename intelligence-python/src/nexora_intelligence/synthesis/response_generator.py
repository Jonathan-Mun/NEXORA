"""Synthèse finale : formatage déterministe (0 appel LLM) ou synthèse LLM vérifiée."""
from __future__ import annotations

import json
import re
from typing import Any

from nexora_intelligence.models.client import LLMRequest
from nexora_intelligence.prompts.synthesis import SYNTHESIS_SYSTEM

_LATEX_MAP = [
    (r"\\times", "×"),
    (r"\\cdot", "·"),
    (r"\\le\b", "≤"),
    (r"\\ge\b", "≥"),
    (r"\\sum", "Σ"),
    (r"\\sqrt\{([^}]+)\}", r"√(\1)"),
    (r"\\frac\{([^}]+)\}\{([^}]+)\}", r"(\1)/(\2)"),
    (r"\\(?:text|mathbf|mathrm|mathit)\{([^}]+)\}", r"\1"),
    (r"\\[\[\]()]", ""),
]


def strip_latex(text: str) -> str:
    s = str(text or "")
    for pat, rep in _LATEX_MAP:
        s = re.sub(pat, rep, s)
    return re.sub(r"\s+", " ", s).strip()


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} octets"
    return f"{round(size_bytes / 1024, 1)} Ko"


def _format_data_fact(data: dict[str, Any]) -> str | None:
    if "items" in data and isinstance(data["items"], list):
        cnt = len(data["items"])
        if cnt == 0:
            return f"Aucun fichier trouvé dans {data.get('directory') or 'le dossier'}."
        sample = ", ".join(str(x.get("name") or x.get("path") or x) for x in data["items"][:8])
        return f"{cnt} fichier(s) trouvé(s) dans {data.get('directory')} : {sample}" + ("…" if cnt > 8 else "") + "."
    if "ram_total_gb" in data or "disk_total_gb" in data:
        parts = []
        if "kernel" in data:
            parts.append(f"noyau {data['kernel']}")
        if "ram_total_gb" in data:
            parts.append(f"RAM {data['ram_used_gb']}/{data['ram_total_gb']} Go")
        if "disk_total_gb" in data:
            parts.append(f"disque {data['disk_used_gb']}/{data['disk_total_gb']} Go ({data['disk_used_pct']} %)")
        if data.get("top_processes"):
            parts.append("top processus : " + ", ".join(data["top_processes"][:3]))
        return "État du PC : " + " ; ".join(parts) + "."
    if "results" in data and isinstance(data["results"], list) and data["results"]:
        top = "; ".join(f"{r.get('title', 'Sans titre')} ({r.get('url', '')})" for r in data["results"][:3])
        return f"Résultats web ({len(data['results'])}) : {top}."
    if "git_status" in data:
        st_txt = str(data["git_status"]).splitlines()
        head = st_txt[0] if st_txt else "propre"
        changes = len(st_txt) - 1 if len(st_txt) > 1 else 0
        return f"Statut Git ({data.get('repo')}) : {head} ({changes} modification(s))."
    if "url" in data and "browser" in data:
        return f"URL ouverte dans {data['browser']} : {data['url']}."
    if "content" in data and "path" in data:
        snippet = str(data.get("content") or "").strip().replace("\n", " ")[:180]
        return f"Fichier lu ({data['path']}) : « {snippet} »."
    if "path" in data and "size_bytes" in data:
        return f"Fichier vérifié : {data['path']} ({_format_size(int(data['size_bytes']))})."
    if "volume" in data:
        actual = data.get("actual_volume")
        tool = data.get("tool") or "audio"
        if actual is not None:
            mute_txt = " (muet)" if data.get("muted") else ""
            return f"Volume réglé et vérifié à {actual} %{mute_txt} via {tool}."
        return f"Volume réglé à {data['volume']} % via {tool}."
    if "app" in data:
        return f"Application lancée : {data['app']}."
    if "path" in data and "uri" in data:
        return f"Fond d'écran mis à jour et vérifié : {data['path']}."
    if "command" in data and "returncode" in data:
        cmd = data["command"]
        rc = data["returncode"]
        out = str(data.get("stdout") or "").strip()
        if out and len(out) <= 240:
            return f"Commande exécutée ({cmd}, code {rc}) : {out}."
        return f"Commande exécutée avec succès : {cmd} (code {rc})."
    if "rows" in data and "columns" in data:
        return f"CSV analysé ({data['rows']} lignes, colonnes : {', '.join(data['columns'])})."
    return None


def _format_task_fact(t: dict[str, Any]) -> str:
    st = t.get("status")
    subtasks = list(t.get("subtasks") or [])
    if len(subtasks) > 1:
        parts: list[str] = []
        for s in subtasks:
            s_st = s.get("status")
            s_data = s.get("data") if isinstance(s.get("data"), dict) else {}
            if s_st == "failed":
                parts.append(f"Échec sur {s.get('action')} : {s.get('error') or 'erreur'}.")
            elif s_st == "skipped":
                parts.append(f"Étape ignorée ({s.get('action')}).")
            else:
                fact = _format_data_fact(s_data)
                if fact:
                    parts.append(fact)
        if parts:
            return " ".join(parts)

    data = t.get("result") if isinstance(t.get("result"), dict) else {}
    if st == "failed":
        return f"Échec sur « {t.get('objective')} » : {t.get('error') or 'erreur inconnue'}."
    if st == "cancelled":
        return f"Tâche annulée : « {t.get('objective')} »."
    fact = _format_data_fact(data)
    if fact:
        return fact
    return f"Tâche « {t.get('objective')} » terminée ({st})."


def report_needs_llm(report: dict[str, Any]) -> bool:
    for t in report.get("tasks") or []:
        if isinstance(t.get("result"), dict) and "results" in t["result"]:
            return True
        for s in t.get("subtasks") or []:
            if isinstance(s.get("data"), dict) and "results" in s["data"]:
                return True
    return False


def synthesize_report(prompt: str, report: dict[str, Any], llm: Any | None = None) -> str:
    tasks = list(report.get("tasks") or [])
    if not tasks:
        return "Aucune tâche n'a été exécutée."

    direct_lines = [_format_task_fact(t) for t in tasks]
    if not report_needs_llm(report) or llm is None:
        return " ".join(direct_lines)

    try:
        resp = llm.complete(
            LLMRequest(
                messages=[
                    {"role": "system", "content": SYNTHESIS_SYSTEM},
                    {"role": "user", "content": json.dumps({"prompt": prompt, "report": report}, ensure_ascii=False)},
                ],
                max_tokens=1100,
                temperature=0.2,
            )
        )
        return strip_latex(resp.text)
    except Exception:
        return " ".join(direct_lines)
