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

KNOWN_SITES = {
    "chess": "https://www.chess.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "wikipedia": "https://fr.wikipedia.org",
    "wiki": "https://fr.wikipedia.org",
    "whatsapp": "https://web.whatsapp.com",
    "reddit": "https://www.reddit.com",
    "linkedin": "https://www.linkedin.com",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "discord": "https://discord.com/app",
}

ACCOUNT_ROUTES = {
    "chess.com": {
        "logout": ["https://www.chess.com/logout"],
        "login": ["https://www.chess.com/login_and_go"],
        "switch": ["https://www.chess.com/logout", "https://www.chess.com/login_and_go"],
    },
    "google.com": {
        "logout": ["https://accounts.google.com/Logout"],
        "login": ["https://accounts.google.com/AccountChooser"],
        "switch": ["https://accounts.google.com/AccountChooser"],
    },
    "mail.google.com": {
        "logout": ["https://accounts.google.com/Logout"],
        "login": ["https://accounts.google.com/AccountChooser?service=mail"],
        "switch": ["https://accounts.google.com/AccountChooser?service=mail"],
    },
    "youtube.com": {
        "logout": ["https://accounts.google.com/Logout"],
        "login": ["https://accounts.google.com/AccountChooser?service=youtube"],
        "switch": ["https://accounts.google.com/AccountChooser?service=youtube"],
    },
    "github.com": {
        "logout": ["https://github.com/logout"],
        "login": ["https://github.com/login"],
        "switch": ["https://github.com/logout", "https://github.com/login"],
    },
    "linkedin.com": {
        "logout": ["https://www.linkedin.com/m/logout/"],
        "login": ["https://www.linkedin.com/login"],
        "switch": ["https://www.linkedin.com/m/logout/", "https://www.linkedin.com/login"],
    },
}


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

    # Détection URL explicite, nom de domaine ou site connu
    url = None
    m_url = _URL_RE.search(raw)
    if m_url:
        url = m_url.group(0)
    else:
        m_dom = _DOMAIN_RE.search(raw)
        if m_dom and not _COMPLETE_EMAIL.search(raw) and not _INCOMPLETE_EMAIL.search(raw):
            url = f"https://{m_dom.group(1)}"
        else:
            for key, known_url in KNOWN_SITES.items():
                if re.search(rf"\b{re.escape(key)}\b", n):
                    url = known_url
                    break

    if not url and isinstance(ctx.get("last_site"), str) and ctx.get("last_site"):
        url = str(ctx["last_site"])
    if not browser and isinstance(ctx.get("last_browser"), str) and ctx.get("last_browser"):
        browser = str(ctx["last_browser"])

    # Tâche e-mail / interactive / action sur un site
    if any(k in n for k in ("mail", "email", "e mail", "connecte", "deconnecte", "reconnecte", "compte", "clique", "remplis", "formulaire", "partie", "envoie", "envoi", "achete", "paiement")):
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


def _host_key(site: str | None) -> str:
    if not site:
        return ""
    host = (urlparse(site).netloc or "").lower().removeprefix("www.")
    for key in ACCOUNT_ROUTES:
        if host == key or host.endswith("." + key):
            return key
    return host


def resolve_action_urls(goal: str, site: str | None) -> list[str]:
    """Résout les URL sûres à ouvrir pour exécuter la partie réelle d'un browser_task."""
    n = _norm(goal)
    if any(k in n for k in ("mail", "email", "gmail")):
        m = _COMPLETE_EMAIL.search(goal)
        if m:
            from urllib.parse import quote
            return [f"https://mail.google.com/mail/?view=cm&fs=1&to={quote(m.group(0))}"]
        return [site or "https://mail.google.com"]

    host = _host_key(site)
    routes = ACCOUNT_ROUTES.get(host)
    if routes:
        wants_out = any(k in n for k in ("deconnect", "logout", "sign out"))
        wants_in = any(k in n for k in ("reconnect", "autre compte", "login", "sign in", "changer de compte", "connect"))
        if wants_out and wants_in:
            return list(routes["switch"])
        if wants_out:
            return list(routes["logout"])
        if wants_in:
            return list(routes["login"])

    if "google" in n and any(k in n for k in ("compte", "connect", "deconnect", "reconnect")):
        if "deconnect" in n and "reconnect" not in n and "autre" not in n:
            return ["https://accounts.google.com/Logout"]
        return ["https://accounts.google.com/AccountChooser"]

    return [site] if site else []


def _build_steps(goal: str, site: str | None, requires_conf: bool) -> list[dict[str, Any]]:
    n = _norm(goal)
    steps: list[dict[str, Any]] = []
    action_urls = resolve_action_urls(goal, site)
    if site:
        steps.append({"step": 1, "op": "navigate", "target": site, "requires_confirmation": False})
    if any(k in n for k in ("mail", "email", "gmail")):
        m = _COMPLETE_EMAIL.search(goal)
        recipient = m.group(0) if m else None
        steps.append({"step": len(steps) + 1, "op": "compose_draft", "target": action_urls[0], "value": recipient, "requires_confirmation": False})
        steps.append({"step": len(steps) + 1, "op": "await_confirmation", "target": "Vérifier et envoyer l'e-mail manuellement", "requires_confirmation": True})
    elif any(k in n for k in ("connect", "deconnect", "reconnect", "login", "logout", "mot de passe", "password", "autre compte")):
        for u in action_urls:
            steps.append({"step": len(steps) + 1, "op": "open_account_page", "target": u, "requires_confirmation": True})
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

    site = p.get("site") or p.get("url")
    if isinstance(site, str) and site.strip():
        s_raw = site.strip()
        if s_raw.lower() in KNOWN_SITES:
            site = KNOWN_SITES[s_raw.lower()]
        else:
            ok, checked_site = validate_url(s_raw)
            if not ok:
                return {"blocked": True, "error": f"Site invalide : {checked_site}", "action": action, "params": p}
            site = checked_site
    else:
        site = None

    browser_name = None
    if p.get("browser"):
        resolved_b, _ = resolve_browser_binary(str(p.get("browser")))
        if resolved_b is None:
            return {"blocked": True, "error": f"Navigateur non autorisé : {p.get('browser')!r}", "action": action, "params": p}
        browser_name = None if resolved_b == "default" else resolved_b

    action_urls = resolve_action_urls(goal, site)
    sensitive = is_sensitive_goal(goal) or bool(p.get("requires_confirmation"))
    return {
        "action": "browser_task",
        "goal": goal,
        "site": site,
        "browser": browser_name,
        "action_urls": action_urls,
        "requires_confirmation": sensitive,
        "password_handling": "user_only",
        "steps": _build_steps(goal, site, sensitive),
        "dry_run": True,
        "executed": False,
        "blocked": False,
    }
