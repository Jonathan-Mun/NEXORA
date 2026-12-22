# Module Agent : Browser Agent (v2)

- **Identifiant** : `browser`
- **Responsable** : Jonathan
- **Statut** : `implemented`
- **Rôle modèle** : `browser`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `model_call.schema.json`

## Rôle

Automatisation navigateur sécurisée (URL http/https stricte, plans Playwright étape par étape, confirmation humaine forcée sur compte/e-mail/paiement, jamais de mot de passe, needs_info).

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/browser/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent browser

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent browser --text "ouvre youtube.com sur brave" --offline
```
