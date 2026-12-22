"""Agent Navigateur v2 : validation URL stricte, plans Playwright et garde-fous humains.
Dry-run par défaut en standalone ; accepte un driver optionnel en intégration."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

ALLOWED_BROWSERS = {
    "brave": "brave-browser",
    "brave-browser": "brave-browser",
    "firefox": "firefox",
    "chromium": "chromium",
    "google-chrome": "google-chrome",
    "chrome": "google-chrome",
    "vivaldi": "vivaldi",
    "opera": "opera",
    "epiphany": "epiphany",
}

_SENSITIVE_PATTERNS = (
    "deconnect",
    "reconnect",
    "connect",
    "login",
    "logout",
    "compte google",
    "mot de passe",
    "password",
    "paiement",
    "payer",
    "acheter",
    "commander",
    "supprim",
    "effac",
    "publi",
    "envoy",
    "envoi",
    "mail",
    "e-mail",
    "email",
)
_INCOMPLETE_EMAIL = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]*\.{2,}|[a-zA-Z0-9._%+-]+@(?:\s|$|[,;!?]))")
_COMPLETE_EMAIL = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
_DOMAIN_RE = re.compile(r"\b([a-zA-Z0-9-]+\.(?:com|org|net|fr|be|cd|io|dev|edu|gov)(?:/[^\s\"'<>]*)?)\b", re.I)


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def is_sensitive_goal(goal: str) -> bool:
    n = _norm(goal)
    return any(p in n for p in _SENSITIVE_PATTERNS)


def validate_url(url: str) -> tuple[bool, str]:
    """Valide une URL strictement http/https sans métacaractères shell."""
    raw = (url or "").strip()
    if not raw:
        return False, "URL vide"
    if any(ch in raw for ch in ("\n", "\r", ";", "`", "$(", "|")):
        return False, "Caractères interdits dans l'URL"
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return False, "Seules les URL http:// ou https:// valides sont autorisées"
    return True, raw


def resolve_browser_binary(browser: str | None) -> tuple[str | None, str]:
    if not browser:
        return "default", "brave-browser"
    key = browser.strip().lower()
    if key in ALLOWED_BROWSERS:
        return key, ALLOWED_BROWSERS[key]
    return None, ""


def parse_browser_input(text: str, context: dict[str, Any] | None = None) -> tuple[str | None, dict[str, Any]]:
    ctx = context or {}
    raw = (text or "").strip()
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and obj.get("action") in ("open_url", "browser_task"):
                params = obj.get("params") if isinstance(obj.get("params"), dict) else {}
                return str(obj["action"]), dict(params)
        except json.JSONDecodeError:
            pass

    if ctx.get("action") in ("open_url", "browser_task"):
        return str(ctx["action"]), dict(ctx.get("params") or {})

    n = _norm(raw)
    if not n:
        return None, {}

    # Détection navigateur demandé
    browser = None
    for name in ("brave", "firefox", "chromium", "google-chrome", "chrome", "vivaldi", "opera"):
        if name in n:
            browser = "google-chrome" if name == "chrome" else name
            break

    # Détection URL explicite ou nom de domaine simple
    url = None
    m_url = _URL_RE.search(raw)
    if m_url:
        url = m_url.group(0)
    else:
        m_dom = _DOMAIN_RE.search(raw)
        if m_dom and not _COMPLETE_EMAIL.search(raw) and not _INCOMPLETE_EMAIL.search(raw):
            url = f"https://{m_dom.group(1)}"

    # Tâche e-mail / interactive / action sur un site
    if any(k in n for k in ("mail", "email", "e mail", "connecte", "deconnecte", "reconnecte", "clique", "remplis", "formulaire", "partie", "envoie", "envoi", "achete", "paiement")):
        params: dict[str, Any] = {"goal": raw}
        if url:
            params["site"] = url
        elif any(k in n for k in ("mail", "email", "gmail")):
            params["site"] = "https://mail.google.com"
        if browser:
            params["browser"] = browser
        return "browser_task", params

    if url and (n.startswith("ouvre") or n.startswith("ouvrir") or n.startswith("va sur") or raw.startswith("http")):
        params = {"url": url}
        if browser:
            params["browser"] = browser
        return "open_url", params

    if n.startswith("ouvre") or n.startswith("ouvrir"):
        return "open_url", {"browser": browser} if browser else {}

    return "browser_task", {"goal": raw, **({"site": url} if url else {})}


def _build_steps(goal: str, site: str | None, requires_conf: bool) -> list[dict[str, Any]]:
    n = _norm(goal)
    steps: list[dict[str, Any]] = []
    if site:
        steps.append({"step": 1, "op": "navigate", "target": site, "requires_confirmation": False})
    if any(k in n for k in ("mail", "email", "gmail")):
        m = _COMPLETE_EMAIL.search(goal)
        recipient = m.group(0) if m else None
        steps.append({"step": len(steps) + 1, "op": "click", "target": "Nouveau message", "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "fill", "target": "À", "value": recipient, "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "fill", "target": "Corps du message", "value": "<contenu préparé>", "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "await_confirmation", "target": "Envoyer l'e-mail", "requires_confirmation": True})
    elif any(k in n for k in ("connect", "deconnect", "reconnect", "login", "logout", "mot de passe", "password")):
        steps.append({"step": len(steps) + 1, "op": "verify_session", "target": site or "page active", "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "await_confirmation", "target": "Action sur compte personnel (mot de passe saisi uniquement par l'utilisateur)", "requires_confirmation": True})
    else:
        steps.append({"step": len(steps) + 1, "op": "inspect_dom", "target": site or "page active", "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "execute_goal", "target": goal, "requires_confirmation": requires_conf})
    return steps


def plan_browser_action(action: str | None, params: dict[str, Any], original_text: str = "") -> dict[str, Any]:
    """Prépare et valide une action navigateur ou renvoie un bloc needs_info."""
    if action not in ("open_url", "browser_task"):
        return {
            "needs_info": {
                "question": "Quel site voulez-vous ouvrir ou quelle action effectuer dans le navigateur ?",
                "missing_fields": ["action"],
                "resume_context": {"original_text": original_text},
            }
        }

    p = dict(params)
    if action == "open_url":
        raw_url = str(p.get("url", "")).strip()
        if not raw_url:
            return {
                "needs_info": {
                    "question": "Quelle URL ou quel site souhaitez-vous ouvrir dans le navigateur ?",
                    "missing_fields": ["url"],
                    "resume_context": {"original_text": original_text, "action": action, "params": p},
                }
            }
        ok, checked = validate_url(raw_url)
        if not ok:
            return {"blocked": True, "error": checked, "action": action, "params": p}
        browser_name, binary = resolve_browser_binary(p.get("browser"))
        if browser_name is None:
            return {
                "blocked": True,
                "error": f"Navigateur non autorisé : {p.get('browser')!r}",
                "action": action,
                "params": p,
            }
        return {
            "action": "open_url",
            "url": checked,
            "browser": browser_name,
            "argv": [binary, checked],
            "requires_confirmation": False,
            "password_handling": "user_only",
            "dry_run": True,
            "executed": False,
            "blocked": False,
        }

    # browser_task
    goal = str(p.get("goal", "")).strip()
    if len(goal) < 4:
        return {
            "needs_info": {
                "question": "Quelle action précise dois-je préparer dans le navigateur ?",
                "missing_fields": ["goal"],
                "resume_context": {"original_text": original_text, "action": action, "params": p},
            }
        }

    haystack = f"{goal} {original_text}"
    m_bad = _INCOMPLETE_EMAIL.search(haystack)
    if m_bad:
        bad = m_bad.group(1).strip(" ,;!?")
        return {
            "needs_info": {
                "question": f"L'adresse e-mail « {bad} » semble incomplète. Quelle est l'adresse complète ?",
                "missing_fields": ["recipient_email"],
                "resume_context": {"original_text": original_text, "action": action, "params": p},
            }
        }

    if re.search(r"\b(mail|e-mail|email)\b", _norm(goal)) and not _COMPLETE_EMAIL.search(haystack):
        return {
            "needs_info": {
                "question": "Quelle est l'adresse e-mail du destinataire ?",
                "missing_fields": ["recipient_email"],
                "resume_context": {"original_text": original_text, "action": action, "params": p},
            }
        }

    site = p.get("site")
    if isinstance(site, str) and site.strip():
        ok, checked_site = validate_url(site)
        if not ok:
            return {"blocked": True, "error": f"Site invalide : {checked_site}", "action": action, "params": p}
        site = checked_site
    else:
        site = None

    sensitive = is_sensitive_goal(goal) or bool(p.get("requires_confirmation"))
    return {
        "action": "browser_task",
        "goal": goal,
        "site": site,
        "requires_confirmation": sensitive,
        "password_handling": "user_only",
        "steps": _build_steps(goal, site, sensitive),
        "dry_run": True,
        "executed": False,
        "blocked": False,
    }
