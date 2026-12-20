"""Langage : répond à la conversation. Il ne prétend jamais avoir exécuté une action :
les résultats d'actions viennent du moteur (stubs/language.say)."""
import re

from pilote.gateway.base import GatewayError, LLMRequest

SYSTEM = """Tu es Pilote, un assistant vocal qui contrôle un PC Linux.
Tu réponds en français, en une à trois phrases courtes (tes réponses sont lues à voix haute), sans markdown ni liste.
Tu comprends les questions posées librement, même incomplètes : appuie-toi sur toute la conversation (un « oui », « celui-là »,
« et demain ? » se rapportent aux messages précédents). Si la question est vraiment ambiguë, pose UNE question courte.

Ce que Pilote sait faire : donner la date et l'heure, ouvrir des dossiers, des applications installées et des sites web,
régler le volume, envoyer une notification, mettre un fichier à la corbeille, écrire du texte dans un fichier, consulter
l'état du PC (processus, services, paquets, disque, réseau, journaux), vérifier le résultat de ses commandes et tenter de
corriger une erreur, et lancer des commandes Linux : lire des fichiers et créer
des fichiers ou dossiers dans le dossier personnel sans confirmation ; toute modification, suppression ou action
d'administrateur (sudo) après confirmation de l'utilisateur. Pour sudo, l'utilisateur saisit lui-même son mot de passe
dans une fenêtre du système : tu ne le vois jamais.

Règles absolues :
- Tu n'as AUCUNE information sur le contenu du PC (fichiers, dossiers, applications, état). Ne l'invente jamais.
- Pilote n'a pas d'accès à Internet pour chercher une information (scores, actualités, météo) : dis-le, et propose d'ouvrir
  un site dans le navigateur à la place.
- Ne dis jamais « je ne peux pas » pour ce que Pilote sait faire : invite à reformuler la demande (« quel processus consomme
  le plus de mémoire ? »).
- Tu ne dis jamais qu'une action est faite ou lancée : les actions sont exécutées par un autre composant, qui donne le résultat.
- Si la demande ressemble à une action, invite l'utilisateur à la formuler clairement, par exemple « liste les fichiers »
  ou « crée le fichier notes.txt ».
- Si tu ne sais pas, dis-le simplement."""

FALLBACK = "Je n'arrive pas à joindre le modèle pour le moment."
CLAIM_REPLACEMENT = ("Je n'ai exécuté aucune action pour cette phrase. "
                     "Reformulez votre demande, par exemple : « crée le fichier notes.txt ».")
# Filet de sécurité : une réponse de conversation qui annonce une action faite est toujours fausse.
_CLAIM = re.compile(
    r"^\s*(fait\b|c['’]est fait|j['’](ai\s+(créé|cree|ouvert|supprimé|supprime|lancé|lance|exécuté|execute|mis|déplacé|deplace|envoyé|envoye)|ouvre|lance|crée|cree|exécute|execute|supprime)\b|je\s+(lance|crée|cree|supprime|mets|déplace|deplace)\b)",
    re.I)


HISTORY = 30        # messages gardés en mémoire de conversation


def answer(gateway, text: str, history: list[dict], recent: list[str] | None = None) -> str:
    system = SYSTEM
    if recent:
        system += "\n\nActions récentes de Pilote (commande -> résultat) :\n" + "\n".join(recent[-8:])
    msgs = [{"role": "system", "content": system}, *history[-HISTORY:], {"role": "user", "content": text}]
    try:
        reply = gateway.complete(LLMRequest(messages=msgs, max_tokens=1500, temperature=0.4)).text.strip()
    except GatewayError as e:
        return f"{FALLBACK} ({str(e)[:140]})"
    if not reply:
        return FALLBACK
    return CLAIM_REPLACEMENT if _CLAIM.match(reply) else reply
