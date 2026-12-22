# Module Agent : Agent Enquêteur (v2)

- **Identifiant** : `investigator`
- **Responsable** : Partenaire
- **Statut** : `implemented`
- **Rôle modèle** : `investigator`
- **Contrats partagés** : `task.schema.json`, `result.schema.json`, `model_call.schema.json`

## Rôle

Diagnostic Linux lecture seule (disque, RAM, CPU, réseau, services, journaux, fichiers), max 6 étapes, filtre de sécurité et needs_info si demande trop vague.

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
