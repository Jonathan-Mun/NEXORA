"""Planner Phase 3 : produit des IntegrationTask structurées à partir du registre de capacités."""
from __future__ import annotations

import re
import unicodedata
from typing import Any

from pilote.agents.browser import KNOWN_SITES
from pilote.integrations.contracts import IntegrationTask
from pilote.integrations.registry import IntegrationRegistry

_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.I)
_REPO_RE = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b")
_PHONE_RE = re.compile(r"\+?\d[\d\s.-]{7,16}\d")


def _norm(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9./:+@-]+", " ", s).strip()


def _detect_site(raw: str, n: str) -> str | None:
    m_url = _URL_RE.search(raw)
    if m_url:
        return m_url.group(0)
    for key, url in KNOWN_SITES.items():
        if re.search(rf"\b{re.escape(key)}\b", n):
            return url
    return None


def _detect_browser(n: str) -> str | None:
    for b in ("brave", "chrome", "chromium", "firefox"):
        if re.search(rf"\b{b}\b", n):
            return b
    return None


class Phase3Planner:
    """Traduit les demandes spécialisées Phase 3 en tâches validées contre le registre."""

    def __init__(self, registry: IntegrationRegistry) -> None:
        self.registry = registry

    def _has(self, capability_id: str) -> bool:
        return self.registry.get_capability(capability_id) is not None

    def capabilities_summary(self) -> list[dict[str, Any]]:
        return self.registry.describe_for_planner()

    def plan(
        self,
        user_text: str,
        *,
        last_site: str | None = None,
        last_browser: str | None = None,
    ) -> list[IntegrationTask]:
        raw = (user_text or "").strip()
        if not raw:
            return []
        n = _norm(raw)
        site = _detect_site(raw, n)
        browser = _detect_browser(n) or last_browser or "brave"

        # 1. WhatsApp (préparation ou envoi contrôlé)
        if "whatsapp" in n or "wa.me" in n:
            m_quote = re.search(r'[«"]([^»"]+)[»"]', raw)
            msg = m_quote.group(1).strip() if m_quote else re.sub(r".*?(?:message|whatsapp|dis(?:[- ]lui)?|ecris)s*(?:sur whatsapp)?s*:?s*", "", raw, flags=re.I).strip()
            m_phone = _PHONE_RE.search(raw)
            phone = m_phone.group(0) if m_phone else ""
            wants_send = any(k in n for k in ("envoie", "envoyer", "envoi")) and "prepare" not in n
            op = "send_message" if (wants_send and self._has("whatsapp.send_message")) else "prepare_message"
            if self._has(f"whatsapp.{op}"):
                return [IntegrationTask(engine="whatsapp", task=op, params={"message": msg or raw, "phone": phone}, task_id="p3_wa_1")]

        # 2. GitHub (recherche dépôts / issues)
        if "github" in n or ("depot" in n and any(k in n for k in ("cherche", "trouve", "recherche"))):
            if "issue" in n:
                m_repo = _REPO_RE.search(raw)
                if m_repo and self._has("github.list_issues"):
                    return [IntegrationTask(engine="github", task="list_issues", params={"repo": m_repo.group(1)}, task_id="p3_gh_1")]
            if any(k in n for k in ("cherche", "trouve", "recherche", "search")) and self._has("github.search_repositories"):
                q = re.sub(r".*?(?:cherche|trouve|recherche|search)(?:-moi)?s+(?:un|des|le|ce)?s*(?:depot|repo|repository|projets?)?s*", "", raw, flags=re.I)
                q = re.sub(r"\s*(?:sur|dans)\s+github.*$", "", q, flags=re.I).strip(" .,!?")
                return [IntegrationTask(engine="github", task="search_repositories", params={"query": q or raw}, task_id="p3_gh_1")]

        # 3. Spotify (contrôle MPRIS réel ou recherche)
        if "spotify" in n or any(k in n for k in ("morceau suivant", "chanson suivante", "morceau precedent", "musique en cours", "quel morceau")):
            if any(k in n for k in ("pause", "mets en pause", "stop musique")) and self._has("spotify.pause"):
                return [IntegrationTask(engine="spotify", task="pause", task_id="p3_sp_1")]
            if any(k in n for k in ("reprends", "reprendre", "play", "relance")) and not any(k in n for k in ("lance ", "cherche")) and self._has("spotify.resume"):
                return [IntegrationTask(engine="spotify", task="resume", task_id="p3_sp_1")]
            if "suivant" in n and self._has("spotify.next"):
                return [IntegrationTask(engine="spotify", task="next", task_id="p3_sp_1")]
            if "precedent" in n and self._has("spotify.previous"):
                return [IntegrationTask(engine="spotify", task="previous", task_id="p3_sp_1")]
            if any(k in n for k in ("en cours", "quel morceau", "quelle chanson", "titre actuel")) and self._has("spotify.current_track"):
                return [IntegrationTask(engine="spotify", task="current_track", task_id="p3_sp_1")]
            if any(k in n for k in ("cherche", "trouve", "lance", "joue", "mets")) and self._has("spotify.search_tracks"):
                q = re.sub(r".*?(?:cherche|trouve|lance|joue|mets)(?:-moi)?s+", "", raw, flags=re.I)
                q = re.sub(r"\s*(?:sur|dans)\s+spotify.*$", "", q, flags=re.I).strip(" .,!?")
                return [IntegrationTask(engine="spotify", task="search_tracks", params={"query": q or raw}, task_id="p3_sp_1")]

        # 4. YouTube (recherche catalogue)
        if "youtube" in n and any(k in n for k in ("cherche", "trouve", "recherche", "cours", "video", "tutoriel")):
            if self._has("youtube.search_videos"):
                q = re.sub(r".*?(?:cherche|trouve|recherche)(?:-moi)?s+", "", raw, flags=re.I)
                q = re.sub(r"\s*(?:sur|dans)\s+youtube.*$", "", q, flags=re.I).strip(" .,!?")
                return [IntegrationTask(engine="youtube", task="search_videos", params={"query": q or raw, "max_results": 5}, task_id="p3_yt_1")]

        # 5. Browser Engine avancé (onglets, inspection DOM/session, extraction, téléchargement, switch_account)
        if any(k in n for k in ("liste les onglets", "quels onglets", "onglets ouverts")) and self._has("browser.list_tabs"):
            return [IntegrationTask(engine="browser", task="list_tabs", task_id="p3_br_1")]
        if any(k in n for k in ("ferme l onglet", "fermer l onglet", "ferme cet onglet")) and self._has("browser.close_tab"):
            return [IntegrationTask(engine="browser", task="close_tab", task_id="p3_br_1")]
        if any(k in n for k in ("page precedente", "retour arriere")) and self._has("browser.navigate_back"):
            return [IntegrationTask(engine="browser", task="navigate_back", task_id="p3_br_1")]
        if any(k in n for k in ("actualise la page", "recharge la page", "rafraichis")) and self._has("browser.reload"):
            return [IntegrationTask(engine="browser", task="reload", task_id="p3_br_1")]
        if any(k in n for k in ("quel compte est connecte", "verifie mon compte", "verifie quel compte", "etat de session", "suis je connecte")) and self._has("browser.inspect_session"):
            target = site or last_site
            return [IntegrationTask(engine="browser", task="inspect_session", params={"site": target} if target else {}, task_id="p3_br_1")]
        if any(k in n for k in ("inspecte la page", "lis la page", "analyse la page", "que contient la page")) and self._has("browser.inspect_page"):
            return [IntegrationTask(engine="browser", task="inspect_page", params={"url": site} if site else {}, task_id="p3_br_1")]
        if "telecharge" in n and _URL_RE.search(raw) and self._has("browser.download"):
            return [IntegrationTask(engine="browser", task="download", params={"url": _URL_RE.search(raw).group(0)}, task_id="p3_br_1")]
        if any(k in n for k in ("deconnecte", "reconnecte", "autre compte", "change de compte", "changer de compte")) and (site or last_site):
            tasks: list[IntegrationTask] = []
            target = site or last_site
            if site and any(k in n for k in ("ouvre", "va sur", "lance")):
                tasks.append(IntegrationTask(engine="browser", task="open_url", params={"url": site, "browser": browser}, task_id="p3_br_open"))
            tasks.append(
                IntegrationTask(
                    engine="browser",
                    task="switch_account",
                    params={"site": target, "browser": browser, "goal": raw},
                    task_id="p3_br_switch",
                    depends_on=["p3_br_open"] if tasks else [],
                )
            )
            return tasks
        if any(k in n for k in ("ferme brave", "ferme le navigateur", "fermer le navigateur")) and self._has("browser.close_browser"):
            return [IntegrationTask(engine="browser", task="close_browser", task_id="p3_br_1")]

        return []
