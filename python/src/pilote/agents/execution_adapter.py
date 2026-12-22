"""Adaptateur indépendant d'exécution NEXORA v2 (dry-run par défaut, pré-Garde local).
Ne remplace pas pilote.agents.paths ni pilote.agents.brain : les complète pour le mode modulaire."""
from __future__ import annotations

import json
import re
import shlex
import unicodedata
from typing import Any

ACTIONS = {
    "date",
    "pwd",
    "notify",
    "set_volume",
    "open_folder",
    "open_app",
    "run_command",
    "move_to_trash",
    "write_file",
    "launch_program",
}

FOLDER_MAP = {
    "downloads": "Downloads",
    "telechargements": "Downloads",
    "documents": "Documents",
    "pictures": "Pictures",
    "images": "Pictures",
    "photos": "Pictures",
    "desktop": "Desktop",
    "bureau": "Desktop",
}

# Pré-contrôle aligné sur la politique du Garde Rust (pilote-guard).
# La décision finale reste TOUJOURS celle du Garde Rust lors d'une vraie exécution.
_BLOCK_PATTERNS = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f[a-z]*\s+/(?:\s|$|\*)", re.I),
    re.compile(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", re.I),
    re.compile(r"\bmkfs\b", re.I),
    re.compile(r"\bdd\s+.*\bof=/dev/", re.I),
    re.compile(r"\b(?:curl|wget)\b.*\|\s*(?:sh|bash)\b", re.I),
    re.compile(r"\bchmod\s+-R\s+777\s+/(?:\s|$)", re.I),
)
_CONFIRM_PATTERNS = (
    re.compile(r"^\s*sudo\b", re.I),
    re.compile(r"\brm\s+", re.I),
    re.compile(r"\bmv\s+", re.I),
    re.compile(r"\bchmod\b", re.I),
    re.compile(r"\bchown\b", re.I),
    re.compile(r"\b(?:apt|apt-get|dpkg)\s+(?:remove|purge|install|upgrade|autoremove)\b", re.I),
    re.compile(r"\bsystemctl\s+(?:stop|restart|disable|mask)\b", re.I),
)
_FORBIDDEN_LAUNCH = ("nohup", "setsid")


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def _expand_home(path: str, home: str | None) -> str:
    p = path.strip()
    if home and (p == "~" or p.startswith("~/")):
        return home.rstrip("/") + p[1:]
    return p


def evaluate_local_guard(command: str) -> str:
    """Retourne 'block', 'confirm' ou 'allow' (pré-contrôle local, ne remplace pas pilote-guard)."""
    cmd = (command or "").strip()
    if not cmd:
        return "block"
    for pat in _BLOCK_PATTERNS:
        if pat.search(cmd):
            return "block"
    for pat in _CONFIRM_PATTERNS:
        if pat.search(cmd):
            return "confirm"
    return "allow"


def parse_execution_input(text: str, context: dict[str, Any] | None = None) -> tuple[str | None, dict[str, Any]]:
    """Parse soit un JSON structuré {"action": ..., "params": {...}}, soit une phrase simple en français."""
    ctx = context or {}
    raw = (text or "").strip()
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "action" in obj:
                act = obj.get("action")
                if act in ACTIONS:
                    params = obj.get("params") if isinstance(obj.get("params"), dict) else {}
                    return str(act), dict(params)
                return None, {"rejected_action": str(act)}
        except json.JSONDecodeError:
            pass

    if isinstance(ctx.get("action"), str) and ctx["action"] in ACTIONS:
        params = ctx.get("params") if isinstance(ctx.get("params"), dict) else {}
        return ctx["action"], dict(params)

    n = _norm(raw)
    if not n:
        return None, {}

    if n in ("date", "heure", "quelle heure", "quelle heure est il", "quel jour"):
        return "date", {}
    if n in ("pwd", "dossier courant", "ou suis je"):
        return "pwd", {}

    # Volume relatif : "baisse le volume de 15%" / "monte le son de 10"
    m_rel = re.search(r"\b(baisse|diminue|reduis|monte|augmente)\b.*\b(\d{1,3})\s*%?", n)
    if m_rel and ("volume" in n or "son" in n):
        val = int(m_rel.group(2))
        sign = -1 if m_rel.group(1) in ("baisse", "diminue", "reduis") else 1
        return "set_volume", {"delta": sign * val}

    # Volume absolu : "volume à 40"
    m_abs = re.search(r"\b(?:volume|son)\b.*\b(\d{1,3})\s*%?", n)
    if m_abs:
        return "set_volume", {"percent": int(m_abs.group(1))}
    if "volume" in n or "son" in n:
        return "set_volume", {}

    # Corbeille
    m_trash = re.search(r"\b(?:mets?|d[eé]place|envoie)\s+(.+?)\s+[aà]\s+la\s+corbeille\b", raw, re.I)
    if m_trash:
        return "move_to_trash", {"path": m_trash.group(1).strip().strip('"\'')}
    if "corbeille" in n:
        return "move_to_trash", {}

    # Dossier
    if "ouvre" in n or "ouvrir" in n:
        for key in ("telechargements", "downloads", "documents", "images", "photos", "pictures", "bureau", "desktop"):
            if key in n:
                return "open_folder", {"folder": key}

    # Écriture de fichier simple : crée todo.txt avec "acheter du pain"
    m_wf = re.search(r"\bcr[eé]e?\s+(?:le\s+fichier\s+)?([^\s]+)(?:\s+avec\s+[\"']?(.+?)[\"']?)?$", raw, re.I)
    if m_wf and ("." in m_wf.group(1) or "/" in m_wf.group(1)):
        params: dict[str, Any] = {"path": m_wf.group(1).strip(), "mode": "create"}
        if m_wf.group(2):
            params["content"] = m_wf.group(2).strip()
        return "write_file", params

    # Notification
    if n.startswith("notifie") or n.startswith("envoie une notification"):
        return "notify", {}

    # Ouvrir application
    m_app = re.match(r"^(?:ouvre|ouvrir|lance)\s+([a-zA-Z0-9._-]+)$", n)
    if m_app:
        return "open_app", {"app": m_app.group(1)}

    # Par défaut : commande shell directe soumise au pré-Garde
    return "run_command", {"command": raw}


def plan_execution(action: str | None, params: dict[str, Any], context: dict[str, Any] | None = None, original_text: str = "") -> dict[str, Any]:
    """Construit le plan d'exécution validé, ou un descripteur needs_info si des données manquent."""
    ctx = context or {}
    home = ctx.get("home") if isinstance(ctx.get("home"), str) else None

    if not action or action not in ACTIONS:
        rejected = params.get("rejected_action")
        if rejected is not None:
            return {
                "action": rejected,
                "params": {},
                "command": "",
                "launch": False,
                "guard_precheck": "block",
                "requires_confirmation": False,
                "blocked": True,
                "dry_run": True,
                "executed": False,
                "reason": f"Action « {rejected} » non prise en charge par l'agent execution (ex: open_url/browser_task relèvent de browser).",
            }
        return {
            "needs_info": {
                "question": "Quelle action système souhaitez-vous exécuter (ex: date, volume, dossier, fichier, commande) ?",
                "missing_fields": ["action"],
                "resume_context": {"original_text": original_text},
            }
        }

    p = dict(params)
    risk = "allow"
    command = ""
    launch = False

    if action == "date":
        command = 'date "+%Y-%m-%d %H:%M:%S"'
    elif action == "pwd":
        command = "pwd"
    elif action == "notify":
        title = str(p.get("title", "")).strip()
        body = str(p.get("body", "")).strip()
        if not title or not body:
            missing = [k for k in ("title", "body") if not str(p.get(k, "")).strip()]
            return {
                "needs_info": {
                    "question": "Quel titre et quel message voulez-vous afficher dans la notification ?",
                    "missing_fields": missing,
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        command = f"notify-send {shlex.quote(title)} {shlex.quote(body)}"
    elif action == "set_volume":
        has_pct, has_delta = "percent" in p, "delta" in p
        if has_pct == has_delta:
            return {
                "needs_info": {
                    "question": "À quel pourcentage voulez-vous régler le volume (ou de combien faut-il le monter/baisser) ?",
                    "missing_fields": ["percent_or_delta"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        if has_pct:
            pct = p["percent"]
            if isinstance(pct, bool) or not isinstance(pct, int) or not (0 <= pct <= 100):
                return {
                    "needs_info": {
                        "question": "Le volume absolu doit être un entier entre 0 et 100 %. Quelle valeur souhaitez-vous ?",
                        "missing_fields": ["percent"],
                        "resume_context": {"original_text": original_text, "action": action, "params": p},
                    }
                }
            command = f"pactl set-sink-volume @DEFAULT_SINK@ {pct}%"
        else:
            delta = p["delta"]
            if isinstance(delta, bool) or not isinstance(delta, int) or not (-100 <= delta <= 100):
                return {
                    "needs_info": {
                        "question": "L'ajustement de volume doit être compris entre -100 et +100 %. Quelle variation souhaitez-vous ?",
                        "missing_fields": ["delta"],
                        "resume_context": {"original_text": original_text, "action": action, "params": p},
                    }
                }
            sign = "+" if delta >= 0 else ""
            command = f"pactl set-sink-volume @DEFAULT_SINK@ {sign}{delta}%"
    elif action == "open_folder":
        folder_key = _norm(str(p.get("folder", "")))
        xdg = FOLDER_MAP.get(folder_key)
        if not xdg:
            return {
                "needs_info": {
                    "question": "Quel dossier souhaitez-vous ouvrir (Téléchargements, Documents, Images ou Bureau) ?",
                    "missing_fields": ["folder"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        base = home.rstrip("/") if home else "~"
        target = f"{base}/{xdg}"
        p["folder"] = xdg.lower()
        command = f"xdg-open {shlex.quote(target)}"
        launch = True
    elif action == "open_app":
        app = str(p.get("app", "")).strip()
        if not app:
            return {
                "needs_info": {
                    "question": "Quelle application souhaitez-vous ouvrir ?",
                    "missing_fields": ["app"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        command = f"gtk-launch {shlex.quote(app)}"
        launch = True
    elif action == "move_to_trash":
        path = str(p.get("path", "")).strip()
        if not path:
            return {
                "needs_info": {
                    "question": "Quel fichier ou dossier souhaitez-vous mettre à la corbeille ?",
                    "missing_fields": ["path"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        resolved = _expand_home(path, home)
        p["path"] = resolved
        command = f"gio trash {shlex.quote(resolved)}"
    elif action == "write_file":
        path = str(p.get("path", "")).strip()
        content = p.get("content")
        mode = str(p.get("mode", "create"))
        missing = []
        if not path:
            missing.append("path")
        allow_empty = bool(p.get("allow_empty"))
        if not isinstance(content, str) or (not content and not allow_empty):
            missing.append("content")
        if missing:
            return {
                "needs_info": {
                    "question": "Précisez le chemin du fichier et le texte à écrire dedans." if len(missing) == 2
                    else ("Quel est le chemin du fichier ?" if missing == ["path"] else f"Quel texte voulez-vous écrire dans « {path} » ?"),
                    "missing_fields": missing,
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        if mode not in ("create", "append", "overwrite"):
            mode = "create"
        resolved = _expand_home(path, home)
        p["path"] = resolved
        p["mode"] = mode
        risk = "confirm" if mode == "overwrite" else "allow"
        command = f"write_file({mode}, {resolved!r}, len={len(content)})"
    elif action == "launch_program":
        cmd = str(p.get("command", "")).strip()
        if not cmd:
            return {
                "needs_info": {
                    "question": "Quel programme graphique souhaitez-vous lancer ?",
                    "missing_fields": ["command"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        if any(tok in cmd.split() for tok in _FORBIDDEN_LAUNCH) or cmd.endswith("&"):
            risk = "block"
        else:
            risk = evaluate_local_guard(cmd)
        command = cmd
        launch = True
    elif action == "run_command":
        cmd = str(p.get("command", "")).strip()
        if not cmd:
            return {
                "needs_info": {
                    "question": "Quelle commande Linux souhaitez-vous soumettre au Garde ?",
                    "missing_fields": ["command"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        risk = evaluate_local_guard(cmd)
        command = cmd

    return {
        "action": action,
        "params": p,
        "command": command,
        "launch": launch,
        "guard_precheck": risk,
        "requires_confirmation": risk == "confirm",
        "blocked": risk == "block",
        "dry_run": True,
        "executed": False,
    }
