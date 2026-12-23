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

_LOCAL_WORDS = (
    "fichier", "dossier", "repertoire", "pc", "ordinateur", "disque", "stockage",
    "memoire", "ram", "cpu", "processus", "batterie", "ecran", "mpv", "vlc",
    "telechargements", "documents", "bureau", "paquet", "apt", "dpkg", "service",
)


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


def _wants_open_top(n: str) -> bool:
    return any(
        k in n
        for k in (
            "puis lance", "et lance", "puis ouvre", "et ouvre", "ouvre la page",
            "ouvre le lien", "ouvre l article", "m ouvre", "m ouvrir", "directement",
            "lance la video", "ouvre la video", "regarde", "lance le lien",
        )
    )


def _clean_search_query(raw: str, *, platform: str = "") -> str:
    q = (raw or "").strip()
    q = re.sub(
        r"^.*?(?:cherche(?:r)?|trouve(?:r)?|recherche(?:r)?|search|donne)(?:[\s-]+moi)?\s+",
        "",
        q,
        flags=re.I,
    )
    q = re.sub(
        r"\s+(?:puis|et)\s+(?:(?:tu|vous)\s+)?(?:peux\s+|vas\s+)?(?:me\s+|m['’])?(?:lance[rs]?|ouvre[rs]?|ouvrir|envoie[rs]?|send|donne[rs]?|regarde[rs]?|lis).*$",
        "",
        q,
        flags=re.I,
    )
    if platform:
        q = re.sub(rf"\s*(?:sur|dans|via)\s+{re.escape(platform)}\b.*$", "", q, flags=re.I)
    q = re.sub(
        r"^(?:(?:un|une|des|le|la|les)\s+)?(?:(?:tres|très)\s+)?(?:(?:bon(?:ne)?|meilleur(?:e)?|super)\s+)?"
        r"(?:article|page|site|info(?:rmation)?s?|tutoriel|tuto|video|vidéo|cours|depot|dépôt|repo|repository|projets?)\s*"
        r"(?:(?:sur|a propos de|à propos de|de|d['’])\s+)?",
        "",
        q,
        flags=re.I,
    )
    q = re.sub(r"^(?:(?:un|une|des|le|la|les|du)\s+)+", "", q, flags=re.I)
    q = re.sub(r"\s+directement\s*$", "", q, flags=re.I)
    return q.strip(" .,!?«»\"'")


def _extract_tab_target(n: str) -> str | None:
    m = re.search(r"onglet\s+([a-z0-9.-]+)", n)
    if m:
        cand = m.group(1)
        if cand not in ("ouvert", "actuel", "actif", "precedent", "suivant", "ferme", "nouvel"):
            return cand
    return None



# === V9_INTENT_HELPERS ===
_V9_LOCAL_SYS_RE = re.compile(
    r"\b(?:"
    r"(?:mon|ma|mes|ce|cet|cette)\s+(?:pc|ordi|ordinateur|machine|laptop|disque|ssd|hdd|ram|memoire|batterie|cpu|processeur|gpu|wifi|reseau|terminal|systeme|ubuntu|noyau|kernel|service|processus|port|dossier|fichier|ecran|son|volume)|"
    r"j['’]utilise|chez\s+moi|en\s+local|sur\s+ma\s+machine|sur\s+ce\s+pc|sur\s+mon\s+pc|"
    r"quel\s+noyau\s+j|ma\s+version\s+de|pourquoi\s+(?:ca|mon\s+pc|ma\s+machine)\s+rame|"
    r"espace\s+disque|disque\s+plein|qui\s+utilise\s+le\s+port|"
    r"systemd|journalctl|dmesg|lsblk|lspci|lsusb|htop|uptime|free\s+-h"
    r")\b",
    re.I,
)

_V9_NON_WEB_EXCLUDE_RE = re.compile(
    r"\b(?:youtube|youtu\.be|video|videos|spotify|musique|chanson|whatsapp|photo|photos|image|images|"
    r"wallpaper|wallpapers|fond\s+d['’]ecran|telecharge[rs]?|download|livre|ebook|epub|fichier\s+local)\b",
    re.I,
)

_V9_EXPLICIT_DEEP_RE = re.compile(
    r"\b(?:"
    r"deep\s+(?:search|recherche)|"
    r"recherch\w*\s+(?:profond\w*|approfond\w*|complet\w*|detail\w*)|"
    r"(?:fais|fait|faire|lance[rz]?|effectue[rz]?)\s+(?:moi\s+)?une?\s+recherch\w*|"
    r"en\s+profondeur|meilleures?\s+sources?|croise\w*\s+les\s+sources?"
    r")\b",
    re.I,
)

_V9_GENERAL_WEB_RE = re.compile(
    r"\b(?:"
    r"article|articles|sur\s+le\s+web|sur\s+internet|sur\s+google|en\s+ligne|"
    r"documentation|doc\s+officielle|infos?\s+sur|informations?\s+sur|"
    r"actualites?\s+(?:de|du|sur)|nouveautes?\s+(?:de|du|sur)|derniere\s+version\s+(?:de|du)|"
    r"tutoriel|tuto|guide\s+(?:sur|de|du)|comparatif|"
    r"recherch\w*(?:\s+(?:sur|a\s+propos|concernant))?|"
    r"renseigne[\s-]+toi|documente[\s-]+toi|"
    r"c['’]est\s+quoi|qu['’]est[\s-]+ce\s+que|parle[\s-]+moi\s+d[e']|explique[\s-]+moi\s+(?:le|la|les|ce\s+qu|l['’])"
    r")\b",
    re.I,
)

def _v9_is_local_system(norm_text: str) -> bool:
    return bool(_V9_LOCAL_SYS_RE.search(norm_text))

def _v9_is_explicit_deep(norm_text: str) -> bool:
    if _v9_is_local_system(norm_text) or _V9_NON_WEB_EXCLUDE_RE.search(norm_text):
        return False
    return bool(_V9_EXPLICIT_DEEP_RE.search(norm_text))

def _v9_is_general_web_research(norm_text: str) -> bool:
    if _v9_is_local_system(norm_text) or _V9_NON_WEB_EXCLUDE_RE.search(norm_text):
        return False
    return bool(_V9_EXPLICIT_DEEP_RE.search(norm_text) or _V9_GENERAL_WEB_RE.search(norm_text))

def _v9_clean_deep_query(raw: str) -> str:
    q = (raw or "").strip()
    patterns = [
        r"^(?:s['’]il\s+te\s+plait\s+|stp\s+|peux[\s-]+tu\s+|tu\s+peux\s+)?",
        r"^(?:fais|fait|faire|lance[rz]?|effectue[rz]?|trouve[rz]?|cherche[rz]?|donne[rz]?|recupere[rz]?|renseigne[\s-]+toi|documente[\s-]+toi|parle[\s-]+moi|explique[\s-]+moi)\s+(?:moi\s+)?",
        r"^(?:une?\s+|des?\s+|de\s+la\s+|le\s+|la\s+|les\s+)?(?:deep\s+(?:search|recherche)|recherch\w*(?:\s+(?:profond\w*|approfond\w*|complet\w*|detail\w*|en\s+profondeur))?|infos?|informations?|articles?|actualites?|nouveautes?|details?|explications?|documentation|docs?|guides?|comparatifs?)\s*",
        r"^(?:quelles?\s+sont\s+(?:les\s+)?(?:nouveautes?|infos?|actualites?|differences?)\s+(?:de|du|sur|entre)|c['’]est\s+quoi|qu['’]est[\s-]+ce\s+que|qu['’]est[\s-]+ce\s+qu['’])\s*",
        r"^(?:sur\s+le\s+web|sur\s+internet|sur\s+google|en\s+ligne|en\s+profondeur|avec\s+les\s+meilleures?\s+sources?)\s*",
        r"^(?:sur|a\s+propos\s+de|a\s+propos\s+du|a\s+propos\s+d['’]|concernant|de\s+la|du|des|de|d['’])\s*",
    ]
    for _ in range(4):
        prev = q
        for pat in patterns:
            q = re.sub(pat, "", q, flags=re.I).strip()
        if q == prev:
            break
    q = re.sub(r"^(?:le|la|les)\s+", "", q, flags=re.I).strip()
    q = re.sub(
        r"\s+(?:sur\s+le\s+web|sur\s+internet|sur\s+google|en\s+ligne|en\s+profondeur|s['’]il\s+te\s+plait|stp)\s*$",
        "",
        q,
        flags=re.I,
    )
    return q.strip(" .,!?;:\"'«»")
# === END V9_INTENT_HELPERS ===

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
        last_url: str | None = None,
    ) -> list[IntegrationTask]:
        raw = (user_text or "").strip()
        if not raw:
            return []
        n = _norm(raw)
        site = _detect_site(raw, n)
        browser = _detect_browser(n) or last_browser or "brave"
        is_fresh_search = any(k in n for k in ("cherche", "trouve", "recherche", "search"))

        # -1. Plainte de suivi : "tu ne l'as pas ouvert sur brave" / "il y a toujours rien"
        complaint_open = (
            last_url
            and any(k in n for k in ("pas ouvert", "toujours rien", "rien ouvert", "non ouvert", "n est pas ouvert", "pas lance"))
            and self._has("browser.open_url")
        )
        if complaint_open:
            return [IntegrationTask(engine="browser", task="open_url", params={"url": last_url, "browser": browser, "new_tab": True}, task_id="p3_br_retry")]

        # -0.5. "ouvre moi le pdf en question" -> ouvre last_url si connu
        if (
            last_url
            and any(k in n for k in ("ouvre le pdf", "ouvre moi le pdf", "ouvre ce pdf", "ouvrir le pdf", "affiche le pdf"))
            and self._has("browser.open_url")
        ):
            return [IntegrationTask(engine="browser", task="open_url", params={"url": last_url, "browser": browser, "new_tab": True}, task_id="p3_br_pdf")]

        # 0. Réouverture explicite du dernier lien connu (jamais sur une nouvelle recherche)
        ref_last = (
            last_url
            and not is_fresh_search
            and (
                any(k in n for k in ("le lien en question", "ce lien", "ouvre le lien", "lance le lien", "cette video", "cet article", "ouvre-le", "ouvre le", "lance-le", "lance le"))
                or re.fullmatch(r"(?:ouvre|lance)[\s-]?(?:le|la|ca|ceci)(?:\s+(?:sur|dans)\s+(?:brave|chrome|chromium|firefox))?", n) is not None
            )
            and self._has("browser.open_url")
        )
        if ref_last:
            return [IntegrationTask(engine="browser", task="open_url", params={"url": last_url, "browser": browser, "new_tab": "nouvel onglet" in n}, task_id="p3_br_last")]

        # 1b. Téléchargement autonome (contenu libre de droit : PDF, arXiv, Wikipédia, GitHub, liens directs ou scrapés)
        _wants_dl = bool(re.search(r"\b(?:telecharge[rs]?|download|recupere[rs]?\s+le\s+pdf|enregistre[rs]?\s+en\s+pdf)\b", n))
        if _wants_dl and self._has("downloader.download_file"):
            m_u = _URL_RE.search(raw)
            m_fmt = re.search(r"\b(pdf|epub|zip|deb|appimage|tar\.gz|mp3|mp4|csv|json|txt)\b", n)
            fmt = m_fmt.group(1) if m_fmt else ("pdf" if "pdf" in n else "")
            open_after = any(k in n for k in ("ouvre", "brave", "affiche", "lis-le", "ouvrir"))
            ref_cur = any(k in n for k in (" ca ", " ca", "cet article", "cette article", "ce lien", "cette page", "ce papier", "ce document", "ce fichier"))
            if m_u:
                return [IntegrationTask("downloader", "download_file", {"url": m_u.group(0), "format": fmt, "open_after": open_after, "browser": browser}, task_id="p3_dl_url")]
            if last_url and (ref_cur or len(n.split()) <= 6) and not any(k in n for k in ("sur le ", "sur la ", "de ")):
                return [IntegrationTask("downloader", "download_file", {"url": last_url, "format": fmt, "open_after": open_after, "browser": browser}, task_id="p3_dl_last")]
            qd = re.sub(r"^.*?(?:telecharge[rs]?|download|recupere[rs]?)(?:[\s-]+moi)?\s+", "", raw, flags=re.I)
            qd = re.sub(r"\s+(?:en|au)\s+format\s+\w+.*$", "", qd, flags=re.I)
            qd = re.sub(r"\s+en\s+(?:pdf|epub|zip|deb|mp3|mp4)\b.*$", "", qd, flags=re.I)
            qd = re.sub(r"\s+et\s+(?:tu\s+)?(?:le\s+)?(?:met|mets|ouvre|ouvre-le).*$", "", qd, flags=re.I)
            _dl_kind = "wallpaper" if any(k in n for k in ("fond d ecran", "fond d'ecran", "wallpaper")) else (
                "image" if any(k in n for k in ("photo", "image", "illustration", "dessin", "avatar")) else (
                "book" if any(k in n for k in ("livre", "ebook", "roman", "bouquin")) else (
                "audio" if any(k in n for k in ("musique", "audio", "podcast", "chanson")) else (
                "video" if any(k in n for k in ("video", "film", "documentaire")) else (
                "software" if any(k in n for k in ("logiciel", "programme", "depot", "repo")) else "auto")))))
            qd = re.sub(r"\b(?:magnifique|magnique|belle|beau|super|joli[e]?|parfait[e]?|incroyable|meilleur[e]?|hd|4k|uhd)\b", " ", qd, flags=re.I)
            qd = re.sub(r"\blibre(?:s)?\s+de\s+droit(?:s)?\b", " ", qd, flags=re.I)
            qd = re.sub(r"\s+pour\s+(?:le|la|les)?\s*(?:mettre|utiliser).*$", "", qd, flags=re.I)
            qd = re.sub(r"\s+", " ", qd).strip()
            qd = re.sub(r"^(?:l['’]|les|le|la|une|un|des|cet(?:te)?|ce|ca|ça)\s*(?:fond\s+d['’][eé]cran|wallpaper|photo|image|illustration|article|paper|papier|document|fichier|rapport|livre|ebook|roman|musique|audio|podcast|vid[eé]o|film|logiciel|programme|d[eé]p[oô]t|repo|repository)\s*", "", qd, flags=re.I)
            qd = re.sub(r"^(?:sur|de|du|d['’])\s+", "", qd, flags=re.I)
            qd = re.sub(r"\s+sur\s+github\b.*$", "", qd, flags=re.I)
            qd = re.sub(r"^(?:les|le|la|du|de|une|un)\s+", "", re.sub(r"\s+", " ", qd).strip(" .,!?"), flags=re.I).strip(" .,!?")
            if qd and qd.lower() not in ("ca", "ça", "cela", "le", "la"):
                return [IntegrationTask("downloader", "download_file", {"query": qd, "kind": _dl_kind, "format": fmt, "open_after": open_after, "browser": browser}, task_id="p3_dl_query")]
            if last_url:
                return [IntegrationTask("downloader", "download_file", {"url": last_url, "format": fmt, "open_after": open_after, "browser": browser}, task_id="p3_dl_last")]

        # 1. WhatsApp
        if "whatsapp" in n or "wa.me" in n:
            m_quote = re.search(r'[«"]([^»"]+)[»"]', raw)
            msg = m_quote.group(1).strip() if m_quote else re.sub(r".*?(?:message|whatsapp|dis(?:[- ]lui)?|ecris)\s*(?:sur whatsapp)?\s*:?\s*", "", raw, flags=re.I).strip().lstrip(": ")
            m_phone = _PHONE_RE.search(raw)
            phone = m_phone.group(0) if m_phone else ""
            wants_send = any(k in n for k in ("envoie", "envoyer", "envoi")) and "prepare" not in n
            op = "send_message" if (wants_send and self._has("whatsapp.send_message")) else "prepare_message"
            if self._has(f"whatsapp.{op}"):
                return [IntegrationTask(engine="whatsapp", task=op, params={"message": msg or raw, "phone": phone}, task_id="p3_wa_1")]

        # 1c. Inspecter un dépôt GitHub ("de quoi parle ce dépôt ?", "résume ce repo")
        if any(k in n for k in ("de quoi parle", "resume ce depot", "resume le depot", "analyse ce depot", "explique ce depot", "readme")) and self._has("deep_research.inspect_github_repo"):
            m_gh_url = re.search(r"https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", raw)
            m_gh_last = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", last_url or "")
            slug = (m_gh_url or m_gh_last).group(1) if (m_gh_url or m_gh_last) else None
            if slug:
                return [IntegrationTask("deep_research", "inspect_github_repo", {"repo": slug}, task_id="p3_gh_inspect")]

        # 1d. Recherche profonde explicite (tolère "recherche profond", "fait une recherche", etc.)
        if _v9_is_explicit_deep(n) and self._has("deep_research.search"):
            qdr = _v9_clean_deep_query(raw)
            if qdr and len(qdr) >= 2:
                return [IntegrationTask("deep_research", "search", {"query": qdr, "max_sources": 6, "read_top": 3, "open_top": _wants_open_top(n), "browser": browser}, task_id="p3_deep_1")]

        # 2. GitHub
        if "github" in n or ("depot" in n and is_fresh_search):
            if "issue" in n:
                m_repo = _REPO_RE.search(raw)
                if m_repo and self._has("github.list_issues"):
                    return [IntegrationTask(engine="github", task="list_issues", params={"repo": m_repo.group(1)}, task_id="p3_gh_1")]
            if is_fresh_search and self._has("github.search_repositories"):
                q = _clean_search_query(raw, platform="github")
                return [IntegrationTask(engine="github", task="search_repositories", params={"query": q or raw}, task_id="p3_gh_1")]

        # 3. Spotify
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
                q = _clean_search_query(raw, platform="spotify")
                return [IntegrationTask(engine="spotify", task="search_tracks", params={"query": q or raw}, task_id="p3_sp_1")]

        # 4. YouTube (auto-upgrade scraping dans real_runner)
        if "youtube" in n and any(k in n for k in ("cherche", "trouve", "recherche", "cours", "video", "tutoriel", "tuto")):
            if self._has("youtube.search_videos"):
                q = _clean_search_query(raw, platform="youtube")
                return [IntegrationTask(engine="youtube", task="search_videos", params={"query": q or raw, "max_results": 5, "open_top": _wants_open_top(n), "browser": browser}, task_id="p3_yt_1")]

        # 5. Browser Engine avancé
        if any(k in n for k in ("liste les onglets", "quels onglets", "onglets ouverts")) and self._has("browser.list_tabs"):
            return [IntegrationTask(engine="browser", task="list_tabs", task_id="p3_br_1")]
        if any(k in n for k in ("reviens sur l onglet", "passe sur l onglet", "va sur l onglet", "active l onglet", "bascule sur l onglet")) and self._has("browser.switch_tab"):
            tgt = _extract_tab_target(n)
            return [IntegrationTask(engine="browser", task="switch_tab", params={"target": tgt} if tgt else {}, task_id="p3_br_1")]
        if any(k in n for k in ("ferme l onglet", "fermer l onglet", "ferme cet onglet")) and self._has("browser.close_tab"):
            tgt = _extract_tab_target(n)
            return [IntegrationTask(engine="browser", task="close_tab", params={"target": tgt} if tgt else {}, task_id="p3_br_1")]
        if any(k in n for k in ("page precedente", "retour arriere")) and self._has("browser.navigate_back"):
            return [IntegrationTask(engine="browser", task="navigate_back", task_id="p3_br_1")]
        if any(k in n for k in ("actualise la page", "recharge la page", "rafraichis")) and self._has("browser.reload"):
            return [IntegrationTask(engine="browser", task="reload", task_id="p3_br_1")]
        if any(k in n for k in ("quel compte est connecte", "verifie mon compte", "verifie quel compte", "etat de session", "suis je connecte")) and self._has("browser.inspect_session"):
            target = site or last_site
            return [IntegrationTask(engine="browser", task="inspect_session", params={"site": target} if target else {}, task_id="p3_br_1")]
        if any(k in n for k in ("inspecte la page", "lis la page", "analyse la page", "que contient la page")) and self._has("browser.inspect_page"):
            return [IntegrationTask(engine="browser", task="inspect_page", params={"url": site} if site else {}, task_id="p3_br_1")]
        if any(k in n for k in ("lis le titre", "premiers paragraphes", "resume la page", "extrait les liens", "extrais les donnees")) and self._has("browser.extract_data"):
            return [IntegrationTask(engine="browser", task="extract_data", params={"url": site} if site else {}, task_id="p3_br_1")]
        if re.search(r"\btelecharge[rs]?\b", n) and _URL_RE.search(raw) and self._has("browser.download"):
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

        # 5b. Recherche d'articles scientifiques / fondateurs (arXiv public, sans clé API)
        is_paper = any(k in n for k in ("article scientifique", "article fondateur", "paper", "papier de recherche", "arxiv", "publication scientifique", "etude scientifique"))
        if is_paper and self._has("research.search_arxiv"):
            qp = re.sub(r"^(?:trouve|cherche|recherche|donne)(?:[\s-]+moi)?\s+", "", raw, flags=re.I)
            qp = re.sub(r"(?:l['’]|un|le)?\s*(?:article|paper|papier|etude|publication)(?:s)?\s*(?:scientifique|fondateur|de recherche)?\s*(?:du|de|sur|d['’])?\s*", " ", qp, flags=re.I)
            qp = re.sub(r",.*$", "", qp)
            qp = re.sub(r"\s+(?:et|puis)\s+(?:ouvre|lance|donne).*$", "", qp, flags=re.I)
            qp = re.sub(r"^(?:le|la|les|du|de|un|une)\s+", "", qp.strip(" .,!?"), flags=re.I).strip()
            if qp:
                return [IntegrationTask(
                    engine="research",
                    task="search_arxiv",
                    params={"query": qp, "max_results": 3, "open_top": _wants_open_top(n), "browser": browser},
                    task_id="p3_res_arxiv",
                )]

        # 6. Recherche autonome multi-étapes (Wikipédia / Web / Articles)
        if "wikipedia" in n and (is_fresh_search or any(k in n for k in ("article", "lis", "resume"))) and self._has("research.search_wikipedia"):
            q = _clean_search_query(raw, platform="wikipedia")
            return [IntegrationTask(
                engine="research",
                task="search_wikipedia",
                params={"query": q or raw, "lang": "fr", "max_results": 3, "open_top": _wants_open_top(n), "browser": browser},
                task_id="p3_res_wiki",
            )]

        # 5c. Recherche universelle de médias/fichiers libres de droit (images, wallpapers, livres, audio, vidéo)
        if is_fresh_search and self._has("downloader.find_media"):
            _mk = (
                "wallpaper" if any(k in n for k in ("fond d ecran", "fond d'ecran", "wallpaper")) else
                "image" if any(k in n for k in ("photo", "image", "illustration", "dessin", "avatar")) else
                "book" if any(k in n for k in ("livre", "ebook", "roman", "bouquin")) else ""
            )
            if _mk and not any(k in n for k in ("youtube", "spotify", "pc", "dossier", "fichier")):
                qm = re.sub(r"^.*?(?:cherche[rs]?|trouve[rs]?|recherche[rs]?|donne)(?:[\s-]+moi)?\s+", "", raw, flags=re.I)
                qm = re.sub(r"\b(?:magnifique|magnique|belle|beau|super|joli[e]?|parfait[e]?|incroyable|meilleur[e]?|hd|4k|uhd)\b", " ", qm, flags=re.I)
                qm = re.sub(r"\blibre(?:s)?\s+de\s+droit(?:s)?\b", " ", qm, flags=re.I)
                qm = re.sub(r"\s+pour\s+(?:le|la|les)?\s*(?:mettre|utiliser).*$", "", qm, flags=re.I)
                qm = re.sub(r"\s+", " ", qm).strip()
                qm = re.sub(r"^(?:une|un|des|les|le|la)\s*(?:fond\s+d['’][eé]cran|wallpaper|photo|image|illustration|dessin|avatar|livre|ebook|roman|bouquin)?\s*(?:de|du|d['’]|sur)?\s*", "", qm, flags=re.I)
                qm = re.sub(r"\s+", " ", qm).strip(" .,!?")
                if qm:
                    return [IntegrationTask("downloader", "find_media", {"query": qm, "kind": _mk, "max_results": 5, "open_top": True, "browser": browser}, task_id="p3_find_media")]

        is_local = any(re.search(rf"\b{w}\b", n) for w in _LOCAL_WORDS)
        is_web_research = (
            not is_local
            and is_fresh_search
            and any(
                k in n
                for k in (
                    "article", "articles", "sur le web", "sur internet", "sur google",
                    "en ligne", "documentation", "doc officielle", "infos sur",
                    "informations sur", "actualites sur", "tutoriel", "tuto", "guide sur",
                    "fais une recherche", "recherche sur",
                )
            )
        )
        if (is_web_research or _v9_is_general_web_research(n)) and not _v9_is_local_system(n) and self._has("deep_research.search"):
            q = _v9_clean_deep_query(raw) or _clean_search_query(raw, platform="google")
            if q and len(q) >= 2:
                return [IntegrationTask("deep_research", "search", {"query": q, "max_sources": 6, "read_top": 3, "open_top": _wants_open_top(n), "browser": browser}, task_id="p3_deep_web")]
        if (is_web_research or _v9_is_general_web_research(n)) and not _v9_is_local_system(n) and self._has("research.find_and_read"):  # V9_ALWAYS_DEEP
            q = _clean_search_query(raw, platform="google")
            if q and len(q) >= 2:
                return [IntegrationTask(
                    engine="research",
                    task="find_and_read",
                    params={"query": q, "source": "web", "lang": "fr", "max_results": 5, "open_top": _wants_open_top(n), "browser": browser},
                    task_id="p3_res_web",
                )]

        # 7. Ouvrir explicitement un site dans un nouvel onglet via BrowserEngine (CDP)
        if "nouvel onglet" in n and site and self._has("browser.open_url"):
            return [IntegrationTask(
                engine="browser",
                task="open_url",
                params={"url": site, "browser": browser, "new_tab": True},
                task_id="p3_br_newtab",
            )]

        return []
