"""Exécuteur réel (sans simulation) pour les tâches browser_task : CDP/Brave puis repli open_url."""
from __future__ import annotations

import importlib.util
import os
import urllib.error
import urllib.request
from typing import Any, Callable
from urllib.parse import urlparse


def default_cdp_url() -> str:
    return os.environ.get("NEXORA_BRAVE_CDP_URL", "http://127.0.0.1:9222").rstrip("/")


def is_playwright_available() -> bool:
    """Vérifie sans exception si Playwright est installé dans le venv actif."""
    return importlib.util.find_spec("playwright") is not None


def is_cdp_reachable(cdp_url: str | None = None, timeout: float = 0.4) -> bool:
    """Sonde rapide sur /json/version pour détecter un Brave/Chromium lancé avec --remote-debugging-port."""
    url = f"{(cdp_url or default_cdp_url()).rstrip('/')}/json/version"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return int(getattr(resp, "status", 200)) == 200
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _clean_browser(browser: str | None) -> str | None:
    if not browser:
        return None
    val = str(browser).strip().lower()
    return None if val in ("", "default") else val


def _pick_page(browser_obj: Any, target_url: str) -> Any:
    """Réutilise l'onglet correspondant déjà au domaine cible, sinon le dernier onglet ouvert."""
    contexts = list(getattr(browser_obj, "contexts", None) or [])
    if not contexts:
        ctx = browser_obj.new_context()
        return ctx.new_page()
    ctx = contexts[0]
    pages = list(getattr(ctx, "pages", None) or [])
    if not pages:
        return ctx.new_page()
    target_host = (urlparse(target_url).netloc or "").lower().removeprefix("www.")
    if target_host:
        for pg in reversed(pages):
            pg_host = (urlparse(str(getattr(pg, "url", "") or "")).netloc or "").lower().removeprefix("www.")
            if pg_host and (pg_host == target_host or pg_host.endswith("." + target_host)):
                return pg
    return pages[-1]


def _run_via_cdp(plan: dict[str, Any], action_urls: list[str], cdp_url: str) -> dict[str, Any]:
    """Pilote le vrai onglet Brave actif via Playwright connect_over_cdp (zéro mot de passe)."""
    from playwright.sync_api import sync_playwright  # type: ignore

    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp(cdp_url)
        page = _pick_page(browser, action_urls[0])
        visited: list[str] = []
        for idx, url in enumerate(action_urls[:2]):
            if idx > 0:
                # Si la page de déconnexion a déjà redirigé vers un écran de login, ne pas recharger inutilement
                cur_low = str(getattr(page, "url", "") or "").lower()
                if any(k in cur_low for k in ("login", "signin", "sign-in", "accountchooser")):
                    break
            page.goto(url, wait_until="domcontentloaded", timeout=15000)
            visited.append(url)
            if idx == 0 and len(action_urls) > 1 and hasattr(page, "wait_for_timeout"):
                page.wait_for_timeout(1200)
        if hasattr(page, "bring_to_front"):
            page.bring_to_front()
        final_url = str(getattr(page, "url", "") or visited[-1])
        note = f"Onglet actif mis à jour dans Brave ({final_url})."
        if plan.get("requires_confirmation"):
            note += " Finalisez la connexion ou la validation manuellement (aucun mot de passe manipulé)."
        return {
            "status": "success",
            "mode": "playwright_cdp",
            "executed": True,
            "opened_urls": visited,
            "final_url": final_url,
            "playwright_available": True,
            "cdp_used": True,
            "password_handling": "user_only",
            "manual_step_required": bool(plan.get("requires_confirmation")),
            "note": note,
        }


def execute_browser_task(
    plan: dict[str, Any],
    *,
    open_url_cb: Callable[[str, str | None], dict[str, Any]] | None = None,
    cdp_url: str | None = None,
    use_cdp: bool = True,
) -> dict[str, Any]:
    """Exécute réellement la partie sûre d'un browser_task sans ouvrir d'onglets inutiles.

    Ne manipule JAMAIS les mots de passe, cookies ou boutons d'envoi/paiement.
    """
    action_urls = [str(u).strip() for u in (plan.get("action_urls") or []) if str(u).strip()]
    site = str(plan.get("site") or "").strip()
    if not action_urls and site:
        action_urls = [site]

    browser = _clean_browser(plan.get("browser"))
    pw_ready = is_playwright_available()
    target_cdp = (cdp_url or default_cdp_url()).rstrip("/")
    cdp_error = ""

    # 1. Priorité : vrai Brave ouvert via CDP (1 seul onglet réutilisé, sessions conservées)
    if use_cdp and pw_ready and action_urls and is_cdp_reachable(target_cdp):
        try:
            return _run_via_cdp(plan, action_urls, target_cdp)
        except Exception as exc:
            cdp_error = str(exc)[:140]

    if not action_urls:
        return {
            "status": "failed",
            "mode": "none",
            "executed": False,
            "opened_urls": [],
            "playwright_available": pw_ready,
            "cdp_used": False,
            "password_handling": "user_only",
            "error": "Aucune URL sûre résolue pour exécuter cette tâche navigateur.",
        }

    if open_url_cb is None:
        return {
            "status": "failed",
            "mode": "no_driver",
            "executed": False,
            "opened_urls": [],
            "playwright_available": pw_ready,
            "cdp_used": False,
            "password_handling": "user_only",
            "error": "Aucun moteur d'ouverture de navigateur connecté.",
        }

    # 2. Repli honnête : ouverture réelle via pilote-engine (open_url)
    opened: list[str] = []
    errors: list[str] = []
    for url in action_urls[:2]:
        res = open_url_cb(url, browser)
        ok = str(res.get("status", "")).lower() in ("ok", "success")
        if ok:
            opened.append(url)
        else:
            errors.append(str(res.get("error") or res.get("stderr") or f"échec ouverture {url}"))

    if not opened:
        return {
            "status": "failed",
            "mode": "engine_open_url",
            "executed": False,
            "opened_urls": [],
            "playwright_available": pw_ready,
            "cdp_used": False,
            "password_handling": "user_only",
            "error": "; ".join(errors) or "Impossible d'ouvrir la page demandée.",
        }

    note_parts = [
        f"Page(s) ouverte(s) : {', '.join(opened)}"
        + (f" dans {browser}" if browser else "")
        + "."
    ]
    if plan.get("requires_confirmation"):
        note_parts.append("La connexion ou la validation finale reste à effectuer manuellement (aucun mot de passe manipulé).")
    if cdp_error:
        note_parts.append(f"(Repli open_url car CDP indisponible : {cdp_error})")
    if errors:
        note_parts.append(f"(Avertissement : {'; '.join(errors)})")

    return {
        "status": "success",
        "mode": "engine_open_url",
        "executed": True,
        "opened_urls": opened,
        "playwright_available": pw_ready,
        "cdp_used": False,
        "password_handling": "user_only",
        "manual_step_required": bool(plan.get("requires_confirmation")),
        "note": " ".join(note_parts),
    }
