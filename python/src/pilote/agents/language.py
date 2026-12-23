"""Langage v2.1 : conversation naturelle en français (prête pour le TTS).
Ne prétend jamais avoir exécuté une action ni connaître l'heure/date/état du PC hors résultats vérifiés."""
from __future__ import annotations

import re
from typing import Any

from pilote.gateway.base import GatewayError, LLMRequest

SYSTEM = """Tu es NEXORA (Pilote), un assistant vocal qui contrôle un PC Linux.
Tu réponds en français naturel, en une à trois phrases courtes (tes réponses sont lues à voix haute), sans markdown ni liste
— sauf si l'utilisateur demande explicitement un texte plus long (poème, récit, explication détaillée).
Tu comprends les questions posées librement, même incomplètes : appuie-toi sur toute la conversation (un « oui », « celui-là »,
« et demain ? » se rapportent aux messages précédents). Si la question est vraiment ambiguë, pose UNE question courte.

Ce que NEXORA sait faire via ses agents dédiés : donner la date et l'heure, ouvrir des dossiers, des applications installées
et des sites web, régler le volume (valeur absolue ou ajustement relatif), envoyer une notification, mettre un fichier à la corbeille,
écrire du texte dans un fichier, consulter l'état du PC (processus, services, paquets, disque, réseau, journaux), réparer une erreur
système, interagir dans le navigateur ou à l'écran (avec confirmation humaine pour tout compte personnel, connexion, mot de passe,
e-mail ou paiement), et lancer des commandes Linux contrôlées par le Garde Rust. Pour sudo, l'utilisateur saisit lui-même son mot de passe
dans une fenêtre du système : tu ne le vois jamais.

Règles absolues :
- Tu n'as AUCUNE information sur l'heure actuelle, la date exacte ou le contenu du PC (fichiers, dossiers, applications, état) hors résultats vérifiés fournis. Ne les invente jamais : si l'heure est demandée ou sous-entendue, propose de dire « quelle heure est-il ? ».
- Tu n'as pas d'accès direct à Internet pour chercher une information (scores, actualités, météo) : dis-le simplement et propose d'ouvrir un site.
- Ne dis jamais « je ne peux pas » pour ce que NEXORA sait faire : invite à reformuler clairement la demande.
- Tu ne dis jamais qu'une action est faite, lancée, modifiée ou supprimée : un autre composant exécute et renvoie le résultat vérifié.
- Ne recopie jamais mot pour mot une réponse ou un poème précédent face à un simple commentaire ou compliment : réagis brièvement et naturellement.
- Si tu ne sais pas, dis-le simplement."""

FALLBACK = "Je n'arrive pas à joindre le modèle pour le moment."
CLAIM_REPLACEMENT = (
    "Je n'ai exécuté aucune action pour cette phrase. "
    "Reformulez votre demande, par exemple : « crée le fichier notes.txt »."
)
TIME_REPLACEMENT = (
    "Je n'ai pas accès à l'heure exacte ici. "
    "Demandez « quelle heure est-il ? » pour que l'agent système la vérifie."
)
SYSINFO_REPLACEMENT = (
    "Je n'ai pas exécuté de commande système pour cette demande, donc je ne peux pas afficher les vraies informations de votre PC. "
    "Demandez par exemple de vérifier votre version d'Ubuntu ou de lancer l'outil installé."
)

# Filet de sécurité étendu (début OU après un mot d'introduction : « Voilà, j'ai créé... »).
_VERBS = (
    r"cr[eé][eé]?|ouvert|supprim[eé]|lanc[eé]|ex[eé]cut[eé]|mis|d[eé]plac[eé]|"
    r"envoy[eé]|modifi[eé]|r[eé]par[eé]|install[eé]|cliqu[eé]|d[eé]connect[eé]|"
    r"reconnect[eé]|baiss[eé]|mont[eé]|r[eé]gl[eé]|vid[eé]"
)
_CLAIM = re.compile(
    rf"(?:^\s*(?:(?:voil[aà]|parfait|tr[eè]s bien|d['’]accord|bien s[uû]r|ok)[,!\s]+)?)"
    rf"(?:fait\b|c['’]est\s+(?:fait|bon[,!\s]+(?:c['’]est\s+)?(?:{_VERBS})|{_VERBS})|"
    rf"je\s+viens\s+(?:de\s+|d['’])(?:{_VERBS}|\w+er)|"
    rf"j['’]ai\s+(?:{_VERBS})\b|"
    rf"j['’](?:ouvre|lance|cr[eé]e|ex[eé]cute|supprime)\b|"
    rf"je\s+(?:vais\s+(?:ouvrir|lancer|cr[eé]er|supprimer|ex[eé]cuter|mettre|d[eé]placer|envoyer|modifier|r[eé]parer|installer|cliquer|baisser|monter|r[eé]gler|vider)|lance|cr[eé]e|supprime|mets|d[eé]place|r[eé]gle|baisse|monte)\b|"
    rf"la\s+corbeille\s+a\s+[eé]t[eé]\s+vid[eé]e\b|"
    rf"(?:le\s+)?fichier\b[^\n]{{0,80}}\b(?:cr[eé][eé]?|supprim[eé]|d[eé]plac[eé]|modifi[eé])\b|"
    rf"commande\s+ex[eé]cut[eé]e\b|"
    rf"branche\s+cr[eé][eé]e\b)",
    re.I,
)
_NEGATED_CLAIM = re.compile(
    r"\b(n['’]ai\s+(?:ex[eé]cut[eé]|fait|lanc[eé]|supprim[eé]|ouvert|cr[eé][eé]?)\s+aucun|aucune\s+action|je\s+peux\b|si\s+tu\s+veux)",
    re.I,
)
_TIME_CLAIM = re.compile(
    r"\bil\s+est\s+(?:actuellement\s+|maintenant\s+|d[eé]j[aà]\s+|env\.?\s*|environ\s+)?\d{1,2}\s*(?:h|:)\s*\d{0,2}\b",
    re.I,
)
_VERIFIED_TIME_VALUE = re.compile(r"\b\d{1,2}\s*(?:h|:)\s*\d{2}\b", re.I)
_SYSINFO_LABELS = re.compile(
    r"\b(OS|Kernel|Uptime|Packages|Shell|Resolution|CPU|GPU|Memory)\s*:",
    re.I,
)

HISTORY = 30        # messages gardés en mémoire de conversation
MAX_REPLY_TOKENS = 700


def clean_for_speech(text: str) -> str:
    """Nettoie le markdown éventuel pour que la réponse reste fluide en TTS."""
    t = text.strip()
    t = re.sub(r"^\s*#{1,6}\s+", "", t, flags=re.M)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.M)
    t = re.sub(r"\*\*(.*?)\*\*", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"\s+\n+", " ", t)
    return t.strip()


_MID_ACTION_CLAIM = re.compile(
    r"\b(?:j['’](?:ouvre|lance|ex[eé]cute|cr[eé]e|supprime|envoie)|"
    r"je\s+l['’](?:ouvre|envoie)|"
    r"je\s+(?:vais|suis\s+en\s+train\s+d['’])\s*(?:ouvrir|lancer|ex[eé]cuter|envoyer|cr[eé]er|supprimer)|"
    r"je\s+(?:lance|ouvre)\s+(?:la\s+page|le\s+lien|l['’]onglet|brave|firefox|chrome)|a\s+[eé]t[eé]\s+(?:t[eé]l[eé]charg[eé]|chang[eé]|mis\s+[aà]\s+jour|d[eé]fini))\b",
    re.I,
)


def has_fake_action_claim(text: str) -> bool:
    """Détecte une fausse affirmation d'action exécutée (début ou milieu de phrase)."""
    if not text or _NEGATED_CLAIM.search(text):
        return False
    return bool(_CLAIM.search(text) or _MID_ACTION_CLAIM.search(text))


def has_fake_time_claim(text: str, verified_context: str = "") -> bool:
    """Bloque une heure chiffrée inventée lorsqu'aucune heure vérifiée n'est présente dans le contexte."""
    if not text or not _TIME_CLAIM.search(text):
        return False
    if verified_context and _VERIFIED_TIME_VALUE.search(verified_context):
        return False
    return True


def has_fake_sysinfo_claim(text: str, verified_context: str = "") -> bool:
    """Bloque une fausse sortie système (ex: OS:/Kernel:/CPU:/GPU:) non présente dans les résultats vérifiés."""
    if not text:
        return False
    norm_text = text.replace("\\n", "\n")
    hits = {m.group(1).lower() for m in _SYSINFO_LABELS.finditer(norm_text)}
    if len(hits) < 3:
        return False
    if verified_context:
        norm_ctx = verified_context.replace("\\n", "\n")
        ctx_hits = {m.group(1).lower() for m in _SYSINFO_LABELS.finditer(norm_ctx)}
        if len(ctx_hits) >= 2:
            return False
    return True


def _format_verified_results(verified_results: list[dict[str, Any]] | None) -> str:
    if not verified_results:
        return ""
    lines: list[str] = []
    for res in verified_results[-6:]:
        if not isinstance(res, dict) or not res.get("verified_by_system"):
            continue
        agent = str(res.get("agent", "agent"))
        status = str(res.get("status", "inconnu"))
        reached = "objectif atteint" if res.get("objective_reached") else "non confirmé"
        claimed = res.get("claimed_by_agent")
        lines.append(f"- [{agent}] statut={status} ({reached}) : {claimed}")
    if not lines:
        return ""
    return "\n\nRésultats vérifiés par le système :\n" + "\n".join(lines)


def answer(
    gateway: Any,
    text: str,
    history: list[dict[str, Any]],
    recent: list[str] | None = None,
    verified_results: list[dict[str, Any]] | None = None,
) -> str:
    system = SYSTEM
    verified_context = ""
    if recent:
        recent_block = "\n".join(recent[-8:])
        system += "\n\nActions récentes de Pilote (commande -> résultat) :\n" + recent_block
        verified_context += recent_block
    verified_block = _format_verified_results(verified_results)
    system += verified_block
    verified_context += "\n" + verified_block
    msgs = [{"role": "system", "content": system}, *history[-HISTORY:], {"role": "user", "content": text}]
    try:
        raw = gateway.complete(LLMRequest(messages=msgs, max_tokens=MAX_REPLY_TOKENS, temperature=0.6)).text
    except GatewayError as e:
        return f"{FALLBACK} ({str(e)[:140]})"
    reply = clean_for_speech(raw or "")
    if not reply:
        return FALLBACK
    if has_fake_action_claim(reply):
        return CLAIM_REPLACEMENT
    if has_fake_time_claim(reply, verified_context):
        return TIME_REPLACEMENT
    if has_fake_sysinfo_claim(reply, verified_context):
        return SYSINFO_REPLACEMENT
    return reply
