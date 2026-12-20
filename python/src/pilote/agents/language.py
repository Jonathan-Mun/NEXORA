"""Langage : répond à la conversation. Il ne prétend jamais avoir exécuté une action :
les résultats d'actions viennent du moteur (stubs/language.say)."""
import re

from pilote.gateway.base import GatewayError, LLMRequest

SYSTEM = """Tu es Pilote, un assistant vocal qui contrôle un PC Linux.
Tu réponds en français, en une à trois phrases courtes (tes réponses sont lues à voix haute), sans markdown ni liste.

Ce que Pilote sait faire : donner la date et l'heure, ouvrir des dossiers et les applications installées, régler le volume,
envoyer une notification, mettre un fichier à la corbeille, et lancer des commandes Linux : lire des fichiers et créer
des fichiers ou dossiers dans le dossier personnel sans confirmation ; toute modification, suppression ou action
d'administrateur (sudo) après confirmation de l'utilisateur. Pour sudo, l'utilisateur saisit lui-même son mot de passe
dans une fenêtre du système : tu ne le vois jamais.

Règles absolues :
- Tu n'as AUCUNE information sur le contenu du PC (fichiers, dossiers, applications, état). Ne l'invente jamais.
- Tu ne dis jamais qu'une action est faite ou lancée : les actions sont exécutées par un autre composant, qui donne le résultat.
- Si la demande ressemble à une action, invite l'utilisateur à la formuler clairement, par exemple « liste les fichiers »
  ou « crée le fichier notes.txt ».
- Si tu ne sais pas, dis-le simplement."""

FALLBACK = "Je n'arrive pas à joindre le modèle pour le moment."
CLAIM_REPLACEMENT = ("Je n'ai exécuté aucune action pour cette phrase. "
                     "Reformulez votre demande, par exemple : « crée le fichier notes.txt ».")
# Filet de sécurité : une réponse de conversation qui annonce une action faite est toujours fausse.
_CLAIM = re.compile(
    r"^\s*(fait\b|c['’]est fait|j['’]ai\s+(créé|cree|ouvert|supprimé|supprime|lancé|lance|exécuté|execute|mis|déplacé|deplace|envoyé|envoye))",
    re.I)


def answer(gateway, text: str, history: list[dict]) -> str:
    msgs = [{"role": "system", "content": SYSTEM}, *history[-8:], {"role": "user", "content": text}]
    try:
        reply = gateway.complete(LLMRequest(messages=msgs, max_tokens=700, temperature=0.4)).text.strip()
    except GatewayError:
        return FALLBACK
    if not reply:
        return FALLBACK
    return CLAIM_REPLACEMENT if _CLAIM.match(reply) else reply
