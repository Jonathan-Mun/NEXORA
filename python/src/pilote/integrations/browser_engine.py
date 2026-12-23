"""Browser Engine Phase 3 (contrat IntegrationEngine complet, zéro simulation)."""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote_plus, urlparse

from pilote.agents.browser import ACCOUNT_ROUTES, KNOWN_SITES, resolve_action_urls, validate_url
from pilote.agents.browser_driver import default_cdp_url, is_cdp_reachable, is_playwright_available
from pilote.integrations.contracts import Capability, IntegrationResult, IntegrationTask


def detect_browser_binary(preferred: str | None = "brave") -> tuple[str | None, str | None]:
    """Détecte le vrai binaire installé (gère Snap /snap/bin/brave automatiquement)."""
    pref = (preferred or "brave").strip().lower()
    candidates: list[tuple[str, list[str]]] = {
        "brave": [("brave", ["brave-browser", "brave-browser-stable", "brave", "/snap/bin/brave"])],
        "chrome": [("chrome", ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"])],
        "chromium": [("chromium", ["chromium", "chromium-browser", "google-chrome"])],
        "firefox": [("firefox", ["firefox", "/snap/bin/firefox"])],
    }.get(pref, [("brave", ["brave-browser", "brave-browser-stable", "brave", "/snap/bin/brave"])])
    for name, bins in candidates:
        for b in bins:
            found = shutil.which(b) or (b if b.startswith("/") and os.path.isfile(b) and os.access(b, os.X_OK) else None)
            if found:
                return name, found
    return None, None


def profile_dir_for_browser(binary_path: str | None) -> str:
    """Choisit un profil persistant compatible avec le confinement Snap si nécessaire."""
    home = Path.home()
    if binary_path and "/snap/" in binary_path:
        return str(home / "snap" / "brave" / "common" / "nexora-brave")
    return str(home / ".config" / "nexora-brave")


def _normalize_url(raw: str | None) -> tuple[bool, str]:
    s = (raw or "").strip()
    if not s:
        return False, "URL ou site vide."
    low = s.lower()
    if low in KNOWN_SITES:
        return True, KNOWN_SITES[low]
    if "://" not in s and "." in s and " " not in s:
        s = "https://" + s
    return validate_url(s)


def _host_of(url: str | None) -> str:
    if not url:
        return ""
    return (urlparse(url).netloc or "").lower().removeprefix("www.")


class BrowserEngine:
    """Moteur navigateur Phase 3 unifié (Browser/Tab/Nav/DOM/Session/Interaction/Download)."""

    engine_id = "browser"
    version = "3.0.0"

    def __init__(
        self,
        *,
        open_url_cb: Callable[[str, str | None], dict[str, Any]] | None = None,
        cdp_url: str | None = None,
        playwright_factory: Callable[[], Any] | None = None,
        cdp_probe: Callable[[str], bool] | None = None,
        pw_available_probe: Callable[[], bool] | None = None,
        download_dir: str | None = None,
    ) -> None:
        self.open_url_cb = open_url_cb
        self.cdp_url = (cdp_url or default_cdp_url()).rstrip("/")
        self._playwright_factory = playwright_factory
        self._cdp_probe = cdp_probe or is_cdp_reachable
        self._pw_available_probe = pw_available_probe or is_playwright_available
        self.download_dir = Path(download_dir) if download_dir else (Path.home() / "Downloads")
        self.last_site: str | None = None
        self.last_browser: str = "brave"
        self._pw: Any = None
        self._browser: Any = None
        self._ctx: Any = None
        self._mode: str = "none"

    def initialize(self) -> None:
        pass

    def shutdown(self) -> None:
        if self._browser is not None and self._mode == "persistent_playwright":
            try:
                self._ctx.close()
            except Exception:
                pass
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self._pw = None
        self._browser = None
        self._ctx = None
        self._mode = "none"

    def get_capabilities(self) -> list[Capability]:
        return [
            Capability("browser.open_url", "browser", "open_url", "Ouvrir une URL http/https (réutilise l'onglet ou ouvre un nouvel onglet si new_tab=True).", risk_level="low", required_params=("url",), optional_params=("browser", "new_tab")),
            Capability("browser.search", "browser", "search", "Rechercher sur un site (web, YouTube, GitHub, Wikipédia) sans multiplier les onglets.", risk_level="low", required_params=("query",), optional_params=("target", "max_results")),
            Capability("browser.inspect_page", "browser", "inspect_page", "Lire le titre, l'URL, le texte visible et les éléments interactifs de la page active.", risk_level="low", optional_params=("url",)),
            Capability("browser.inspect_session", "browser", "inspect_session", "Vérifier l'état de connexion visible d'un site (sans exposer cookies ni mots de passe).", risk_level="low", optional_params=("url", "site")),
            Capability("browser.extract_data", "browser", "extract_data", "Extraire titres, liens et métadonnées structurées depuis la page active.", risk_level="low", optional_params=("url", "selector", "max_results")),
            Capability("browser.click", "browser", "click", "Cliquer sur un bouton ou lien visible par rôle/texte.", risk_level="moderate", idempotent=False, optional_params=("text", "selector", "role")),
            Capability("browser.fill_form", "browser", "fill_form", "Remplir des champs non sensibles (refuse strictement les champs mot de passe).", risk_level="moderate", requires_confirmation=True, idempotent=False, required_params=("fields",), optional_params=("submit",)),
            Capability("browser.download", "browser", "download", "Déclencher un téléchargement et vérifier que le fichier existe et sa taille.", risk_level="moderate", idempotent=False, required_params=("url",), optional_params=("filename",)),
            Capability("browser.navigate_back", "browser", "navigate_back", "Revenir à la page précédente dans l'onglet actif.", risk_level="low"),
            Capability("browser.navigate_forward", "browser", "navigate_forward", "Avancer à la page suivante dans l'onglet actif.", risk_level="low"),
            Capability("browser.reload", "browser", "reload", "Actualiser l'onglet actif.", risk_level="low"),
            Capability("browser.list_tabs", "browser", "list_tabs", "Lister les onglets ouverts dans l'instance contrôlée.", risk_level="low"),
            Capability("browser.switch_tab", "browser", "switch_tab", "Activer un onglet existant par URL/domaine ou index.", risk_level="low", optional_params=("target", "index")),
            Capability("browser.close_tab", "browser", "close_tab", "Fermer un onglet cible ou l'onglet actif.", risk_level="moderate", idempotent=False, optional_params=("target", "index")),
            Capability("browser.switch_account", "browser", "switch_account", "Déconnecter/changer de compte sur un site (laisser l'utilisateur saisir le mot de passe/MFA).", risk_level="high", requires_confirmation=True, idempotent=False, optional_params=("site", "url", "browser", "goal")),
            Capability("browser.close_browser", "browser", "close_browser", "Fermer la session Playwright contrôlée par NEXORA.", risk_level="moderate", idempotent=False),
        ]

    def get_status(self) -> dict[str, Any]:
        bname, bpath = detect_browser_binary(self.last_browser)
        pw_ok = bool(self._pw_available_probe())
        cdp_ok = bool(self._cdp_probe(self.cdp_url))
        strategy = "cdp" if (pw_ok and cdp_ok) else ("persistent_playwright" if (pw_ok and bpath) else "engine_open_url")
        return {
            "engine": self.engine_id,
            "version": self.version,
            "available": bool(bpath or self.open_url_cb or cdp_ok),
            "browser_detected": bname,
            "binary_path": bpath,
            "is_snap": bool(bpath and "/snap/" in bpath),
            "profile_dir": profile_dir_for_browser(bpath),
            "playwright_installed": pw_ok,
            "cdp_url": self.cdp_url,
            "cdp_reachable": cdp_ok,
            "active_strategy": strategy,
            "last_site": self.last_site,
        }

    # --- Gestion d'instance Playwright (CDP prioritaire, profil persistant sinon) ---

    def _ensure_context(self, *, allow_launch: bool = True) -> tuple[Any | None, str, str]:
        if self._ctx is not None:
            return self._ctx, self._mode, ""
        if not self._pw_available_probe():
            return None, "none", "Playwright n'est pas installé dans l'environnement actif."
        try:
            if self._playwright_factory is not None:
                pw = self._playwright_factory()
            else:
                from playwright.sync_api import sync_playwright  # type: ignore
                pw = sync_playwright().start()
        except Exception as exc:
            return None, "none", f"Impossible de démarrer Playwright : {str(exc)[:140]}"

        if self._cdp_probe(self.cdp_url):
            try:
                browser = pw.chromium.connect_over_cdp(self.cdp_url)
                ctxs = list(getattr(browser, "contexts", None) or [])
                ctx = ctxs[0] if ctxs else browser.new_context()
                self._pw, self._browser, self._ctx, self._mode = pw, browser, ctx, "cdp"
                return ctx, "cdp", ""
            except Exception as exc:
                cdp_err = str(exc)[:120]
        else:
            cdp_err = "CDP non actif sur " + self.cdp_url

        if not allow_launch:
            try:
                pw.stop()
            except Exception:
                pass
            return None, "none", cdp_err

        _, bpath = detect_browser_binary(self.last_browser)
        prof = profile_dir_for_browser(bpath)
        try:
            Path(prof).mkdir(parents=True, exist_ok=True)
            kwargs: dict[str, Any] = {"user_data_dir": prof, "headless": False}
            if bpath:
                kwargs["executable_path"] = bpath
            ctx = pw.chromium.launch_persistent_context(**kwargs)
            self._pw, self._browser, self._ctx, self._mode = pw, ctx, ctx, "persistent_playwright"
            return ctx, "persistent_playwright", ""
        except Exception as exc:
            try:
                pw.stop()
            except Exception:
                pass
            return None, "none", f"{cdp_err} ; lancement persistant impossible : {str(exc)[:140]}"

    def _pick_page(self, ctx: Any, target_url: str | None = None) -> Any:
        pages = list(getattr(ctx, "pages", None) or [])
        if not pages:
            return ctx.new_page()
        host = _host_of(target_url)
        if host:
            for pg in reversed(pages):
                pg_host = _host_of(str(getattr(pg, "url", "") or ""))
                if pg_host and (pg_host == host or pg_host.endswith("." + host)):
                    return pg
        return pages[-1]

    def _inspect_page_state(self, page: Any) -> dict[str, Any]:
        """Lit l'état sûr du DOM (sans valeur de mot de passe, cookie ou token)."""
        url = str(getattr(page, "url", "") or "")
        title = ""
        try:
            title = str(page.title() or "")
        except Exception:
            pass
        snapshot: dict[str, Any] = {"url": url, "title": title, "visible_text": "", "buttons": [], "links": [], "inputs": [], "has_password_field": False, "has_captcha": False}
        if hasattr(page, "evaluate"):
            try:
                js_data = page.evaluate(
                    """() => {
                        const txt = (document.body?.innerText || '').slice(0, 1500);
                        const btns = Array.from(document.querySelectorAll('button, [role="button"]'))
                          .slice(0, 20).map(b => (b.innerText || b.getAttribute('aria-label') || '').trim()).filter(Boolean);
                        const links = Array.from(document.querySelectorAll('a[href]'))
                          .slice(0, 20).map(a => ({ text: (a.innerText || '').trim().slice(0, 80), href: a.href }));
                        const inputs = Array.from(document.querySelectorAll('input, textarea, select'))
                          .slice(0, 20).map(el => ({
                            tag: el.tagName.toLowerCase(),
                            type: (el.getAttribute('type') || 'text').toLowerCase(),
                            name: el.getAttribute('name') || el.getAttribute('aria-label') || el.getAttribute('placeholder') || ''
                          }));
                        const hasPwd = inputs.some(i => i.type === 'password');
                        const low = txt.toLowerCase();
                        const hasCaptcha = low.includes('captcha') || low.includes('recaptcha') || low.includes('hcaptcha') || low.includes('vérification en deux étapes');
                        return { visible_text: txt, buttons: btns, links, inputs, has_password_field: hasPwd, has_captcha: hasCaptcha };
                    }"""
                )
                if isinstance(js_data, dict):
                    snapshot.update(js_data)
            except Exception:
                pass
        return snapshot

    def _detect_session_from_dom(self, dom: dict[str, Any]) -> dict[str, Any]:
        low = " ".join([
            str(dom.get("visible_text") or ""),
            " ".join(str(b) for b in (dom.get("buttons") or [])),
            str(dom.get("url") or ""),
        ]).lower()
        has_logout = any(k in low for k in ("log out", "logout", "sign out", "déconnexion", "se déconnecter"))
        has_login = bool(dom.get("has_password_field")) or any(k in low for k in ("log in", "sign in", "connexion", "se connecter", "accountchooser"))
        if dom.get("has_captcha"):
            return {"authenticated": False, "state": "human_verification_required", "account": None}
        if has_logout and not dom.get("has_password_field"):
            return {"authenticated": True, "state": "authenticated", "account": None}
        if has_login:
            return {"authenticated": False, "state": "login_required", "account": None}
        return {"authenticated": None, "state": "unknown", "account": None}

    def execute(self, task: IntegrationTask) -> IntegrationResult:
        op = task.task
        p = task.params or {}
        if op == "open_url":
            return self._op_open_url(p)
        if op == "search":
            return self._op_search(p, task.constraints)
        if op == "inspect_page":
            return self._op_inspect_page(p)
        if op == "inspect_session":
            return self._op_inspect_session(p)
        if op == "extract_data":
            return self._op_extract_data(p)
        if op == "click":
            return self._op_click(p)
        if op == "fill_form":
            return self._op_fill_form(p)
        if op == "download":
            return self._op_download(p)
        if op in ("navigate_back", "navigate_forward", "reload"):
            return self._op_nav_simple(op)
        if op == "list_tabs":
            return self._op_list_tabs()
        if op == "switch_tab":
            return self._op_switch_tab(p)
        if op == "close_tab":
            return self._op_close_tab(p)
        if op == "switch_account":
            return self._op_switch_account(p)
        if op == "close_browser":
            self.shutdown()
            return IntegrationResult("success", self.engine_id, data={"closed": True}, verification={"performed": True, "result": "browser_closed"})
        return IntegrationResult.fail(self.engine_id, "unsupported_operation", f"Opération navigateur non supportée : {op}")

    def _op_open_url(self, p: dict[str, Any]) -> IntegrationResult:
        ok, url = _normalize_url(str(p.get("url") or ""))
        if not ok:
            return IntegrationResult.fail(self.engine_id, "invalid_url", url, status="blocked", verification_result="blocked_invalid_url")
        browser_req = str(p.get("browser") or self.last_browser or "brave").strip().lower()
        self.last_browser = browser_req

        ctx, mode, err = self._ensure_context(allow_launch=False)
        if ctx is not None:
            try:
                if p.get("new_tab") and hasattr(ctx, "new_page"):
                    page = ctx.new_page()
                else:
                    page = self._pick_page(ctx, url)
                page.goto(url, wait_until="domcontentloaded", timeout=15000)
                if hasattr(page, "bring_to_front"):
                    page.bring_to_front()
                final_url = str(getattr(page, "url", "") or url)
                title = str(page.title() or "") if hasattr(page, "title") else ""
                self.last_site = final_url
                return IntegrationResult(
                    "success",
                    self.engine_id,
                    data={"browser": browser_req, "website": _host_of(final_url), "url": final_url, "title": title, "mode": mode},
                    actions=[{"operation": "open_url", "status": "success", "mode": mode}],
                    verification={"performed": True, "result": "navigation_verified"},
                )
            except Exception as exc:
                err = str(exc)[:140]

        if self.open_url_cb is not None:
            res = self.open_url_cb(url, browser_req)
            if str(res.get("status", "")).lower() in ("ok", "success"):
                self.last_site = url
                return IntegrationResult(
                    "success",
                    self.engine_id,
                    data={"browser": browser_req, "website": _host_of(url), "url": url, "mode": "engine_open_url", "note": err or "Ouvert via pilote-engine (DOM non inspecté sans CDP)."},
                    actions=[{"operation": "open_url", "status": "success", "mode": "engine_open_url"}],
                    verification={"performed": True, "result": "url_open_requested_no_dom"},
                )
            return IntegrationResult.fail(self.engine_id, "open_url_failed", str(res.get("error") or "Échec ouverture URL."), recoverable=True)
        return IntegrationResult.fail(self.engine_id, "browser_unavailable", err or "Aucun pilote navigateur disponible.")

    def _op_search(self, p: dict[str, Any], constraints: dict[str, Any]) -> IntegrationResult:
        query = str(p.get("query") or "").strip()
        target = str(p.get("target") or "web").strip().lower()
        max_results = int(p.get("max_results") or constraints.get("max_results") or 5)
        if not query:
            return IntegrationResult.fail(self.engine_id, "missing_query", "Requête de recherche vide.", status="needs_info")
        q = quote_plus(query)
        search_url = {
            "youtube": f"https://www.youtube.com/results?search_query={q}",
            "github": f"https://github.com/search?q={q}&type=repositories",
            "wikipedia": f"https://fr.wikipedia.org/w/index.php?search={q}",
        }.get(target, f"https://search.brave.com/search?q={q}")

        scraped_results: list[dict[str, Any]] = []
        try:
            from pilote.integrations.web_research import WebResearchEngine
            wres = WebResearchEngine()
            r_op = "search_youtube" if target == "youtube" else ("search_wikipedia" if target == "wikipedia" else "search_web")
            sr = wres.execute(IntegrationTask("research", r_op, {"query": query, "max_results": max_results}))
            if sr.status == "success" and isinstance(sr.data, dict):
                scraped_results = list(sr.data.get("results") or sr.data.get("videos") or [])[:max_results]
        except Exception:
            pass
        if scraped_results and not p.get("open_browser", True):
            return IntegrationResult("success", self.engine_id, data={"query": query, "target": target, "search_url": search_url, "results": scraped_results, "mode": "headless_scrape"}, actions=[{"operation": "search", "status": "success"}], verification={"performed": True, "result": f"{len(scraped_results)}_results_scraped"})

        res = self._op_open_url({"url": search_url, "browser": p.get("browser") or self.last_browser})
        if res.status != "success":
            if scraped_results:
                return IntegrationResult("success", self.engine_id, data={"query": query, "target": target, "search_url": search_url, "results": scraped_results, "mode": "headless_scrape"}, actions=[{"operation": "search", "status": "success"}], verification={"performed": True, "result": f"{len(scraped_results)}_results_scraped"})
            return res
        data = dict(res.data or {})
        data["query"] = query
        data["target"] = target
        data["max_results"] = max_results
        if scraped_results:
            data["results"] = scraped_results
        elif data.get("mode") in ("cdp", "persistent_playwright") and self._ctx is not None:
            dom = self._inspect_page_state(self._pick_page(self._ctx, search_url))
            data["results"] = (dom.get("links") or [])[:max_results]
        return IntegrationResult("success", self.engine_id, data=data, actions=[{"operation": "search", "status": "success"}], verification=res.verification)

    def _op_inspect_page(self, p: dict[str, Any]) -> IntegrationResult:
        ctx, mode, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            if p.get("url"):
                ok, norm = _normalize_url(str(p["url"]))
                if ok:
                    try:
                        from pilote.integrations.web_research import WebResearchEngine
                        fres = WebResearchEngine().execute(IntegrationTask("research", "fetch_page", {"url": norm}))
                        if fres.status == "success" and isinstance(fres.data, dict):
                            fd = fres.data
                            return IntegrationResult(
                                "success",
                                self.engine_id,
                                data={
                                    "browser": "headless",
                                    "mode": fd.get("mode") or "http_dom",
                                    "website": _host_of(norm),
                                    "url": norm,
                                    "title": fd.get("title") or "",
                                    "visible_text": fd.get("text_excerpt") or "",
                                    "headings": fd.get("headings") or [],
                                    "buttons": [],
                                    "links": fd.get("links") or [],
                                    "inputs": [],
                                    "vision_needed": False,
                                },
                                actions=[{"operation": "inspect_page", "status": "success"}],
                                verification={"performed": True, "result": "dom_inspected_headless"},
                            )
                    except Exception:
                        pass
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Inspection DOM impossible sans Playwright/CDP actif ({err}).", recoverable=True)
        target_url = None
        if p.get("url"):
            ok, norm = _normalize_url(str(p["url"]))
            if not ok:
                return IntegrationResult.fail(self.engine_id, "invalid_url", norm, status="blocked")
            target_url = norm
        page = self._pick_page(ctx, target_url)
        if target_url:
            page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
        dom = self._inspect_page_state(page)
        vision_needed = not dom.get("buttons") and not dom.get("links") and not dom.get("inputs")
        return IntegrationResult(
            "success",
            self.engine_id,
            data={"browser": self.last_browser, "mode": mode, "website": _host_of(dom.get("url")), **dom, "vision_needed": vision_needed},
            actions=[{"operation": "inspect_page", "status": "success"}],
            verification={"performed": True, "result": "dom_inspected"},
        )

    def _op_inspect_session(self, p: dict[str, Any]) -> IntegrationResult:
        site_raw = str(p.get("url") or p.get("site") or self.last_site or "").strip()
        target_url = None
        if site_raw:
            ok, norm = _normalize_url(site_raw)
            if not ok:
                return IntegrationResult.fail(self.engine_id, "invalid_url", norm, status="blocked")
            target_url = norm
        ctx, mode, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(
                self.engine_id,
                "cdp_required",
                f"Impossible de vérifier la session réelle sans Playwright/CDP actif ({err}).",
                recoverable=True,
                verification_result="session_not_verified_no_cdp",
            )
        page = self._pick_page(ctx, target_url)
        if target_url and _host_of(str(getattr(page, "url", "") or "")) != _host_of(target_url):
            page.goto(target_url, wait_until="domcontentloaded", timeout=15000)
        dom = self._inspect_page_state(page)
        session = self._detect_session_from_dom(dom)
        return IntegrationResult(
            "success",
            self.engine_id,
            data={"browser": self.last_browser, "mode": mode, "website": _host_of(dom.get("url")), "url": dom.get("url"), "session": session},
            actions=[{"operation": "inspect_session", "status": "success"}],
            verification={"performed": True, "result": session["state"]},
        )

    def _op_extract_data(self, p: dict[str, Any]) -> IntegrationResult:
        insp = self._op_inspect_page(p)
        if insp.status != "success":
            return insp
        limit = int(p.get("max_results") or 10)
        d = insp.data or {}
        return IntegrationResult(
            "success",
            self.engine_id,
            data={
                "url": d.get("url"),
                "title": d.get("title"),
                "links": (d.get("links") or [])[:limit],
                "text_excerpt": str(d.get("visible_text") or "")[:800],
            },
            actions=[{"operation": "extract_data", "status": "success"}],
            verification={"performed": True, "result": "data_extracted"},
        )

    def _op_click(self, p: dict[str, Any]) -> IntegrationResult:
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Clic DOM impossible sans CDP/Playwright ({err}).")
        page = self._pick_page(ctx)
        text = str(p.get("text") or "").strip()
        selector = str(p.get("selector") or "").strip()
        role = str(p.get("role") or "button").strip()
        try:
            if selector:
                page.locator(selector).first.click(timeout=5000)
            elif text:
                page.get_by_role(role, name=text).first.click(timeout=5000)
            else:
                return IntegrationResult.fail(self.engine_id, "missing_target", "Précisez text ou selector pour cliquer.", status="needs_info")
            return IntegrationResult(
                "success",
                self.engine_id,
                data={"clicked": selector or text, "url": str(getattr(page, "url", "") or "")},
                actions=[{"operation": "click", "status": "success"}],
                verification={"performed": True, "result": "click_dispatched"},
            )
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "element_not_found", f"Élément introuvable ou non cliquable : {str(exc)[:140]}", recoverable=False)

    def _op_fill_form(self, p: dict[str, Any]) -> IntegrationResult:
        fields = p.get("fields")
        if not isinstance(fields, dict) or not fields:
            return IntegrationResult.fail(self.engine_id, "missing_fields", "Aucun champ fourni pour le formulaire.", status="needs_info")
        for key in fields:
            if any(s in str(key).lower() for s in ("password", "mot de passe", "passwd", "secret", "cvv", "carte")):
                return IntegrationResult.fail(
                    self.engine_id,
                    "sensitive_field_blocked",
                    f"Champ sensible « {key} » interdit : l'utilisateur doit le saisir lui-même.",
                    status="blocked",
                    verification_result="blocked_sensitive_field",
                )
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Remplissage impossible sans CDP/Playwright ({err}).")
        page = self._pick_page(ctx)
        filled: list[str] = []
        try:
            for label, val in fields.items():
                page.get_by_label(str(label)).first.fill(str(val), timeout=5000)
                filled.append(str(label))
            return IntegrationResult(
                "success",
                self.engine_id,
                data={"filled_fields": filled, "submitted": False, "url": str(getattr(page, "url", "") or "")},
                actions=[{"operation": "fill_form", "status": "success"}],
                verification={"performed": True, "result": "fields_filled_not_submitted"},
            )
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "fill_failed", f"Échec remplissage formulaire : {str(exc)[:140]}", recoverable=False)

    def _op_download(self, p: dict[str, Any]) -> IntegrationResult:
        ok, url = _normalize_url(str(p.get("url") or ""))
        if not ok:
            return IntegrationResult.fail(self.engine_id, "invalid_url", url, status="blocked")
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Téléchargement vérifié impossible sans Playwright/CDP ({err}).")
        page = self._pick_page(ctx, url)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        try:
            with page.expect_download(timeout=30000) as dl_info:
                page.goto(url)
            dl = dl_info.value
            fname = str(p.get("filename") or dl.suggested_filename or "download.bin")
            dest = self.download_dir / Path(fname).name
            dl.save_as(str(dest))
            size = dest.stat().st_size if dest.exists() else 0
            if not dest.exists() or size <= 0:
                return IntegrationResult.fail(self.engine_id, "download_empty", "Fichier téléchargé vide ou introuvable.")
            return IntegrationResult(
                "success",
                self.engine_id,
                data={"path": str(dest), "size_bytes": size, "url": url},
                actions=[{"operation": "download", "status": "success"}],
                verification={"performed": True, "result": "file_verified_non_empty"},
            )
        except Exception as exc:
            return IntegrationResult.fail(self.engine_id, "download_failed", f"Téléchargement échoué : {str(exc)[:140]}", recoverable=True)

    def _op_nav_simple(self, op: str) -> IntegrationResult:
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Navigation impossible sans CDP/Playwright ({err}).")
        page = self._pick_page(ctx)
        if op == "navigate_back":
            page.go_back(wait_until="domcontentloaded", timeout=10000)
        elif op == "navigate_forward":
            page.go_forward(wait_until="domcontentloaded", timeout=10000)
        else:
            page.reload(wait_until="domcontentloaded", timeout=10000)
        return IntegrationResult(
            "success",
            self.engine_id,
            data={"url": str(getattr(page, "url", "") or "")},
            actions=[{"operation": op, "status": "success"}],
            verification={"performed": True, "result": "navigation_verified"},
        )

    def _op_list_tabs(self) -> IntegrationResult:
        ctx, mode, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Impossible de lister les onglets sans CDP/Playwright ({err}).")
        pages = list(getattr(ctx, "pages", None) or [])
        tabs = [
            {"index": i, "url": str(getattr(pg, "url", "") or ""), "title": str(pg.title() or "") if hasattr(pg, "title") else ""}
            for i, pg in enumerate(pages)
        ]
        return IntegrationResult("success", self.engine_id, data={"mode": mode, "tabs": tabs}, verification={"performed": True, "result": f"{len(tabs)}_tabs"})

    def _op_switch_tab(self, p: dict[str, Any]) -> IntegrationResult:
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Changement d'onglet impossible sans CDP/Playwright ({err}).")
        pages = list(getattr(ctx, "pages", None) or [])
        if not pages:
            return IntegrationResult.fail(self.engine_id, "no_tabs", "Aucun onglet ouvert.")
        if p.get("index") is not None:
            idx = int(p["index"])
            if idx < 0 or idx >= len(pages):
                return IntegrationResult.fail(self.engine_id, "invalid_tab_index", f"Index d'onglet invalide : {idx}")
            pg = pages[idx]
        else:
            tgt = str(p.get("target") or "").strip().lower()
            pg = None
            if tgt:
                for cand in reversed(pages):
                    curl = str(getattr(cand, "url", "") or "").lower()
                    ctitle = ""
                    try:
                        ctitle = str(cand.title() or "").lower()
                    except Exception:
                        pass
                    if tgt in curl or tgt in ctitle:
                        pg = cand
                        break
            if pg is None:
                pg = self._pick_page(ctx, tgt)
        if hasattr(pg, "bring_to_front"):
            pg.bring_to_front()
        self.last_site = str(getattr(pg, "url", "") or "") or self.last_site
        return IntegrationResult("success", self.engine_id, data={"url": self.last_site}, verification={"performed": True, "result": "tab_focused"})

    def _op_close_tab(self, p: dict[str, Any]) -> IntegrationResult:
        ctx, _, err = self._ensure_context(allow_launch=False)
        if ctx is None:
            return IntegrationResult.fail(self.engine_id, "cdp_required", f"Fermeture d'onglet impossible sans CDP/Playwright ({err}).")
        pages = list(getattr(ctx, "pages", None) or [])
        if not pages:
            return IntegrationResult.fail(self.engine_id, "no_tabs", "Aucun onglet à fermer.")
        tgt_c = str(p.get("target") or "").strip().lower()
        pg = None
        if p.get("index") is not None and 0 <= int(p["index"]) < len(pages):
            pg = pages[int(p["index"])]
        elif tgt_c:
            for cand in reversed(pages):
                curl = str(getattr(cand, "url", "") or "").lower()
                ctitle = ""
                try:
                    ctitle = str(cand.title() or "").lower()
                except Exception:
                    pass
                if tgt_c in curl or tgt_c in ctitle:
                    pg = cand
                    break
        if pg is None:
            pg = self._pick_page(ctx, tgt_c)
        url = str(getattr(pg, "url", "") or "")
        pg.close()
        return IntegrationResult("success", self.engine_id, data={"closed_url": url}, verification={"performed": True, "result": "tab_closed"})

    def _op_switch_account(self, p: dict[str, Any]) -> IntegrationResult:
        site_raw = str(p.get("site") or p.get("url") or self.last_site or "").strip()
        goal = str(p.get("goal") or "déconnecte et reconnecte un autre compte").strip()
        browser_req = str(p.get("browser") or self.last_browser or "brave").strip().lower()
        ok, site = _normalize_url(site_raw) if site_raw else (False, "")
        if site_raw and not ok:
            return IntegrationResult.fail(self.engine_id, "invalid_url", site, status="blocked")
        urls = resolve_action_urls(goal, site if ok else None)
        if not urls:
            return IntegrationResult.fail(self.engine_id, "missing_site", "Précisez le site pour changer de compte.", status="needs_info")

        # Si CDP/Playwright est actif, on réutilise l'ONGLET EXISTANT et on vérifie l'état réel
        ctx, mode, _ = self._ensure_context(allow_launch=False)
        if ctx is not None:
            page = self._pick_page(ctx, urls[0])
            visited: list[str] = []
            for idx, u in enumerate(urls[:2]):
                if idx > 0:
                    cur_low = str(getattr(page, "url", "") or "").lower()
                    if any(k in cur_low for k in ("login", "signin", "sign-in", "accountchooser")):
                        break
                page.goto(u, wait_until="domcontentloaded", timeout=15000)
                visited.append(u)
                if idx == 0 and len(urls) > 1 and hasattr(page, "wait_for_timeout"):
                    page.wait_for_timeout(1200)
            if hasattr(page, "bring_to_front"):
                page.bring_to_front()
            dom = self._inspect_page_state(page)
            session = self._detect_session_from_dom(dom)
            return IntegrationResult(
                "success",
                self.engine_id,
                data={
                    "browser": browser_req,
                    "website": _host_of(dom.get("url") or urls[0]),
                    "mode": mode,
                    "opened_urls": visited,
                    "final_url": dom.get("url"),
                    "session": session,
                    "password_handling": "user_only",
                    "manual_step_required": True,
                },
                actions=[{"operation": "open_account_flow", "status": "success", "mode": mode}],
                verification={"performed": True, "result": session["state"]},
            )

        # Repli honnête via pilote-engine (sans prétendre que la session est changée)
        if self.open_url_cb is None:
            return IntegrationResult.fail(self.engine_id, "browser_unavailable", "Aucun moteur navigateur disponible.")
        opened: list[str] = []
        for u in urls[:2]:
            res = self.open_url_cb(u, browser_req)
            if str(res.get("status", "")).lower() in ("ok", "success"):
                opened.append(u)
        if not opened:
            return IntegrationResult.fail(self.engine_id, "open_url_failed", "Impossible d'ouvrir la page de changement de compte.")
        return IntegrationResult(
            "success",
            self.engine_id,
            data={
                "browser": browser_req,
                "website": _host_of(site if ok else opened[0]),
                "mode": "engine_open_url",
                "opened_urls": opened,
                "session": {"authenticated": None, "state": "manual_auth_required", "account": None},
                "password_handling": "user_only",
                "manual_step_required": True,
            },
            actions=[{"operation": "open_account_flow", "status": "success", "mode": "engine_open_url"}],
            verification={"performed": True, "result": "manual_auth_required"},
        )
