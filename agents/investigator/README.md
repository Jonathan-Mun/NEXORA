# Module Agent : Agent Enquêteur

- **Identifiant** : `investigator`
- **Responsable** : Partenaire
- **Statut** : `implemented`
- **Rôle modèle** : `investigator`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `model_call.schema.json`

## Rôle

Résout une demande de diagnostic ou de recherche en plusieurs étapes (max 6) : propose une commande, passe par le Garde, lit le résultat tronqué et conclut.

## Règle d'isolation

Ce module ne doit **jamais** importer un autre agent directement.
Toute communication passe par les contrats de `protocols/` et le `Model Gateway`.

## Tester ce module seul

```bash
# Tests unitaires isolés
python -m pytest agents/investigator/test_agent.py -q

# Chat interactif dédié à cet agent
tools/dev.sh chat-agent investigator

# Test ponctuel en ligne de commande
python -m pilote.agents.standalone --agent investigator --text "Quel processus consomme le plus de RAM ?" --offline
```
