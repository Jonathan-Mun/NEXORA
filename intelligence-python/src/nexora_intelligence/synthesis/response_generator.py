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

# [NEXORA V1.2 CLEAN REPLY]
_ROBOTIC_SENTENCES_RE = re.compile(
    r"[^.!?]*(?:aucun autre fichier|aucun chemin de fichier n'a [eé]t[eé]|"
    r"aucun fichier n'a [eé]t[eé] cr[eé][eé]|aucun [eé]chec ou blocage n'a [eé]t[eé]|"
    r"la recherche web effectu[eé]e via l'action|statut success)[^.!?]*[.!?]?",
    re.I,
)
_LONG_TRACKING_URL_RE = re.compile(r"\(?https?://(?:news\.google\.com/rss/\S+|\S{85,})\)?")


def clean_reply(text: str) -> str:
    """Nettoie les URLs RSS/tracking et le jargon technique hors des réponses finales."""
    s = strip_latex(text)
    s = _LONG_TRACKING_URL_RE.sub("", s)
    s = _ROBOTIC_SENTENCES_RE.sub("", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s+([.,;:!?])", r"\1", s)
    return re.sub(r"\s+", " ", s).strip()


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} octets"
    return f"{round(size_bytes / 1024, 1)} Ko"


def _format_data_fact(data: dict[str, Any]) -> str | None:
    # [NEXORA V1.2 FORMATTERS]
    if "cpu_percent" in data:
        pct = data.get("cpu_percent")
        cores = data.get("cpu_cores")
        load1 = data.get("load_avg_1m")
        procs = data.get("top_cpu_processes") or []
        parts = []
        if pct is not None:
            parts.append(f"CPU utilisé à {pct} %")
        if cores:
            parts.append(f"{cores} cœurs")
        if load1 is not None:
            parts.append(f"charge {load1}")
        head = " (".join([parts[0], ", ".join(parts[1:])]) + ")" if len(parts) > 1 else (parts[0] if parts else "CPU mesuré")
        if procs:
            top_txt = ", ".join(f"{pr.get('name')} ({pr.get('cpu_pct')} %)" for pr in procs[:3])
            return f"{head}. Plus actifs : {top_txt}."
        return f"{head}."
    if "app_names" in data and isinstance(data["app_names"], list):
        names = [str(n) for n in data["app_names"]]
        total = int(data.get("total_count") or len(names))
        if not names:
            return "Aucune application correspondante trouvée."
        sample = ", ".join(names[:35])
        more = f" (+{total - 35} autres)" if total > 35 else ""
        return f"{total} application(s) installée(s) : {sample}{more}."
    # [NEXORA V1.1 SYNTHESIS]
    if "installed" in data and "app" in data:
        app_name = str(data.get("display_name") or data.get("app"))
        if not data.get("installed"):
            sugs = data.get("install_suggestions") or []
            sug_txt = " Commandes possibles : " + " | ".join(str(x) for x in sugs[:3]) + "." if sugs else ""
            return f"L'application « {app_name} » n'est pas installée sur ce PC.{sug_txt} Veux-tu que je l'installe ?"
        if data.get("launched"):
            src = data.get("source") or "système"
            return f"Application « {app_name} » lancée en arrière-plan ({src}, terminal libre)."
        src = data.get("source") or "système"
        return f"L'application « {app_name} » est installée ({src})."
    if "selected_count" in data and "candidate_count" in data:
        sc = int(data.get("selected_count") or 0)
        cc = int(data.get("candidate_count") or 0)
        crit = data.get("criteria") or "critère"
        if sc == 0:
            return f"Aucun fichier retenu sur {cc} analysé(s) pour « {crit} »."
        sample = ", ".join(str(x.get("name") or x.get("path")) for x in (data.get("items") or [])[:8])
        more = "…" if sc > 8 else ""
        return f"{sc}/{cc} fichier(s) sélectionné(s) pour « {crit} » : {sample}{more}."
    if "results" in data and isinstance(data["results"], list) and data["results"] and data["results"][0].get("video_id"):
        top = "; ".join(
            f"{r.get('title', 'Sans titre')}"
            + (f" ({r.get('channel')})" if r.get("channel") else "")
            + f" -> {r.get('url', '')}"
            for r in data["results"][:3]
        )
        return f"Vidéos YouTube trouvées ({len(data['results'])}) : {top}."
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
    if "restored_paths" in data and isinstance(data["restored_paths"], list):
        cnt = len(data["restored_paths"])
        skipped = int(data.get("skipped_existing") or 0)
        if cnt == 0:
            return f"Aucun fichier restauré depuis la corbeille ({skipped} déjà présent(s))."
        sample = ", ".join(str(x).rsplit("/", 1)[-1] for x in data["restored_paths"][:8])
        extra = f" ({skipped} ignoré(s) car déjà existants)" if skipped else ""
        return f"{cnt} fichier(s) restauré(s) depuis la corbeille{extra} : {sample}" + ("…" if cnt > 8 else "") + "."
    if "moved_paths" in data and isinstance(data["moved_paths"], list):
        cnt = len(data["moved_paths"])
        dst = data.get("dst_dir") or "le dossier"
        if cnt == 0:
            return f"Aucun nouveau fichier à déplacer (déjà regroupés dans {dst})."
        sample = ", ".join(str(x).rsplit("/", 1)[-1] for x in data["moved_paths"][:8])
        return f"{cnt} fichier(s) déplacé(s) dans {dst} : {sample}" + ("…" if cnt > 8 else "") + "."
    if "trashed_paths" in data and isinstance(data["trashed_paths"], list):
        names = ", ".join(data["trashed_paths"][:8])
        return f"{len(data['trashed_paths'])} fichier(s) déplacé(s) vers la corbeille : {names}" + ("…" if len(data["trashed_paths"]) > 8 else "") + "."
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
    # [NEXORA V1.3 STDOUT]
    if "command" in data and "returncode" in data:
        cmd = data["command"]
        rc = data["returncode"]
        out = str(data.get("stdout") or "").strip()
        err = str(data.get("stderr") or "").strip()
        if out:
            lines = [ln.rstrip() for ln in out.splitlines() if ln.strip()]
            preview = "\n".join(lines[:25])[:1600]
            return f"Résultat de {cmd} :\n{preview}"
        if err and rc != 0:
            return f"Échec de {cmd} (code {rc}) : {err[:400]}"
        return f"Commande exécutée : {cmd} (code {rc})."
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


def _has_rich_output(d: Any) -> bool:
    if not isinstance(d, dict):
        return False
    if "results" in d or "answer_sources" in d:
        return True
    out = d.get("stdout")
    if isinstance(out, str) and len(out.strip()) > 120:
        return True
    return False


def report_needs_llm(report: dict[str, Any]) -> bool:
    for t in report.get("tasks") or []:
        if isinstance(t.get("result"), dict) and _has_rich_output(t["result"]):
            return True
        for s in t.get("subtasks") or []:
            if isinstance(s.get("data"), dict) and _has_rich_output(s["data"]):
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
        return clean_reply(resp.text)
    except Exception:
        return " ".join(direct_lines)
